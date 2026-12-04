"""Source-checked business projection. No model calls and no partial extraction."""
from typing import Literal
import json
from pydantic import Field
from job_agent.schemas import StrictModel
from job_agent.evidence.aggregation import aggregate_parents, semantic_status
from job_agent.resume_workspace.contracts import SourceSpan
from job_agent.resume_workspace.matching import matching_facts, digest, VersionSourceStore
from job_agent.resume_workspace.repository import WorkspaceConflict
from job_agent.text_identity import normalize_text


class AllowedFact(StrictModel):
    path: str
    fact_id: str
    text: str
    source: SourceSpan
    source_kind: str
    atom_ids: list[str] = Field(default_factory=list)
    semantic_support: Literal['supported', 'not_assessed']
    evidence_level: Literal['C1'] = 'C1'
    verification_pending: bool = True
    needs_confirmation: bool = True
    usage_policy: Literal['self_attested_allowed'] = 'self_attested_allowed'
    independent_truth: Literal['not_verified'] = 'not_verified'


class GenerationContext(StrictModel):
    policy_version: Literal['generation-context-1'] = 'generation-context-1'
    optimization_mode: Literal['legacy', 'general', 'targeted']
    identity: dict[str, str]
    goal: str
    allowed_facts: list[AllowedFact]
    gaps: list[dict] = Field(default_factory=list)
    restrictions: list[dict] = Field(default_factory=list)
    parents: list[dict] = Field(default_factory=list)
    source_path: str | None = None
    context_hash: str = ''

    def sealed(self):
        self.context_hash = digest(json.dumps(self.model_dump(mode='json',exclude={'context_hash'}),ensure_ascii=False,sort_keys=True,separators=(',',':')))
        return self

    def materials(self):
        data = self.model_dump(mode='json')
        data['identity'].pop('owner_id', None)
        data['usage_rule'] = 'Allowed facts are an upper bound, not mandatory content. JD/gaps are never personal evidence. Preserve C1 scope; no independent-verification claim.'
        return data


def build_context(workspace, db, owner, version, jd='', *, optimization_mode='general', match_id=None,
                  source_path=None, require_current=False):
    jd = normalize_text(jd).strip()
    workspace._resume(db, owner, version.resume_id)
    workspace._validate_document(db, owner, version.document)
    facts = matching_facts(version)
    payload = None
    if optimization_mode == 'targeted':
        if not jd:
            raise WorkspaceConflict('generation_jd_required')
        if require_current and workspace._resume(db, owner, version.resume_id)['head_version_id'] != version.version_id:
            raise WorkspaceConflict('generation_version_stale')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rw_matches'").fetchone():
            raise WorkspaceConflict('generation_semantic_match_required')
        from job_agent.resume_workspace.match_repository import MatchRepository
        repo = MatchRepository(workspace, initialize_schema=False)
        if match_id is None:
            rows = db.execute("SELECT match_id FROM rw_matches WHERE owner_id=? AND resume_id=? AND version_id=? AND status='complete' ORDER BY created_at DESC,match_id DESC",
                              (owner, version.resume_id, version.version_id)).fetchall()
            for row in rows:
                _, candidate, _ = repo._load(db, owner, row['match_id'])
                if candidate.mode == 'llm' and candidate.jd_text == jd:
                    payload = candidate
                    break
        else:
            _, payload, _ = repo._load(db, owner, match_id)
        if payload is None or payload.mode != 'llm':
            raise WorkspaceConflict('generation_semantic_match_required')
        if payload.resume_id != version.resume_id or payload.version_id != version.version_id or payload.version_hash != version.content_hash or payload.jd_text != jd:
            raise WorkspaceConflict('generation_match_identity_mismatch')
    identity = {'owner_id': owner, 'resume_id': version.resume_id, 'version_id': version.version_id,
                'version_hash': version.content_hash, 'jd_hash': digest(jd),
                'match_id': payload.match_id if payload else '', 'match_hash': digest(payload.model_dump_json()) if payload else ''}
    allowed, gaps, restrictions, parents = {}, [], [], []
    blocked = set()
    if payload:
        store = VersionSourceStore(version, jd)
        parents = aggregate_parents(payload.bundle.requirements, payload.bundle.mapping)
        by_atom = {a.atom_id: a for a in payload.bundle.requirements.atoms}
        by_parent = {p.requirement_id: p for p in payload.bundle.requirements.parents}
        for result in payload.bundle.mapping.atom_results:
            atom = by_atom[result.atom_id]
            parent = by_parent[atom.parent_requirement_id]
            status = semantic_status(result)
            if status != 'supported':
                gaps.append({'atom_id': atom.atom_id, 'text': atom.text, 'scope': atom.scope, 'status': status,
                    'hint': '可补充带原文来源的材料并保存新版后重新匹配，也可跳过；不代表没有该能力。' if not result.links else '保持原始事实及限定范围；此条件未获得完整支持。'})
            for link in result.links:
                path, fact = store.origins[link.source_span.source_id]
                if status == 'conflict' or link.usage_policy in ('blocked', 'requires_confirmation'):
                    blocked.add(path)
                    restrictions.append({'path': path, 'atom_id': atom.atom_id, 'reason': status if status == 'conflict' else link.usage_policy})
                if status != 'supported' or link.support_status != 'supported' or link.usage_policy in ('blocked', 'requires_confirmation'):
                    continue
                if len(parent.atom_ids) > 1 and not parent.decomposition_reliable:
                    continue
                # Full-fact copying remains authoritative for summary and selected-bullet
                # rewriting. Never silently add the rest of a partially cited fact.
                if link.source_span.exact_quote != fact.text:
                    restrictions.append({'path': path, 'atom_id': atom.atom_id, 'reason': 'whole_fact_evidence_required'})
                    continue
                allowed.setdefault(path, []).append(atom.atom_id)
    else:
        allowed = {path: [] for path in facts}
        # Ordinary optimization never requires a JD or a new judgment. Existing
        # material disputes / explicit use bans still apply independently of a JD.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rw_matches'").fetchone():
            from job_agent.resume_workspace.match_repository import MatchRepository
            repo = MatchRepository(workspace, initialize_schema=False)
            store = VersionSourceStore(version, '')
            rows = db.execute("SELECT match_id FROM rw_matches WHERE owner_id=? AND resume_id=? AND version_id=? AND status='complete' ORDER BY match_id",
                              (owner,version.resume_id,version.version_id)).fetchall()
            for row in rows:
                _,known,_=repo._load(db,owner,row['match_id'])
                if known.mode!='llm':continue
                for result in known.bundle.mapping.atom_results:
                    for link in result.links:
                        disputed=link.support_status=='contradictory' and link.conflict_kind!='requirement_unmet'
                        if disputed or link.usage_policy in ('blocked','requires_confirmation'):
                            path,_=store.origins[link.source_span.source_id]
                            blocked.add(path)
                            restrictions.append({'path':path,'match_id':known.match_id,
                                'reason':'material_conflict' if disputed else link.usage_policy})
    output = []
    for path, atom_ids in allowed.items():
        if path in blocked or (source_path is not None and path != source_path):
            continue
        fact = facts[path]
        source = workspace._source(db, owner, fact.source.source_id)
        if source.kind not in ('original_resume', 'user_statement'):
            continue
        output.append(AllowedFact(path=path, fact_id=fact.fact_id, text=fact.text, source=fact.source,
                                  source_kind=source.kind, atom_ids=sorted(set(atom_ids)),
                                  semantic_support='supported' if payload else 'not_assessed'))
    if source_path is not None and not output:
        raise WorkspaceConflict('generation_source_restricted' if source_path in blocked else 'generation_source_not_allowed')
    return GenerationContext(optimization_mode=optimization_mode, identity=identity,
        goal='' if optimization_mode == 'general' else jd, allowed_facts=output, gaps=gaps,
        restrictions=restrictions, parents=parents, source_path=source_path).sealed()


def validate_context(workspace, db, owner, version, value):
    context = GenerationContext.model_validate(value)
    if context.context_hash != context.model_copy().sealed().context_hash:
        raise WorkspaceConflict('generation_context_changed')
    # goal is deliberately empty in general mode; original jd hash is retained for legacy requests.
    rebuilt = build_context(workspace, db, owner, version, context.goal, optimization_mode=context.optimization_mode,
                            match_id=context.identity['match_id'] or None, source_path=context.source_path)
    if context.optimization_mode == 'general':
        rebuilt.identity['jd_hash'] = context.identity['jd_hash']
        rebuilt.sealed()
    if rebuilt != context:
        raise WorkspaceConflict('generation_context_changed')
    return context


def allowed_paths(context):
    return {f.path: f.text for f in GenerationContext.model_validate(context).allowed_facts}
