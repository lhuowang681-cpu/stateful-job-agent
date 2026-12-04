"""Semantic aggregation, independent of C1/C2/C3 provenance and business use."""
from job_agent.evaluation.atomic_evidence_v2 import aggregate_parent_status


def semantic_status(result):
    negatives = [l for l in result.links if l.support_status == 'contradictory']
    if any(l.conflict_kind != 'requirement_unmet' for l in negatives) or (result.has_contradiction and not negatives):
        return 'conflict'
    if negatives:
        return 'unmet'
    if any(l.support_status == 'supported' for l in result.links):
        return 'supported'
    return 'partial' if any(l.support_status == 'partial' for l in result.links) else 'missing_source' if not result.links else 'unsupported'


def aggregate_parents(requirements, mapping):
    results = {r.atom_id: r for r in mapping.atom_results}
    rows = []
    for parent in requirements.parents:
        statuses = {aid: semantic_status(results[aid]) for aid in parent.atom_ids}
        branches = parent.support_alternatives or [parent.atom_ids]
        decisions = {aid: value == 'supported' for aid, value in statuses.items()}
        combined = [aggregate_parent_status(decisions, required_atom_ids=b).status for b in branches]
        status = ('conflict' if 'conflict' in statuses.values() else 'supported' if 'supported' in combined
                  else 'partial' if any(decisions.values()) or 'partial' in statuses.values() else 'gap')
        rows.append({'requirement_id': parent.requirement_id, 'text': parent.text,
                     'alternatives': branches, 'semantic_status': status,
                     'supported_atom_ids': [a for a, s in statuses.items() if s == 'supported'],
                     'missing_atom_ids': [a for a, s in statuses.items() if s != 'supported'],
                     'conflict_atom_ids': [a for a, s in statuses.items() if s == 'conflict']})
    return rows
