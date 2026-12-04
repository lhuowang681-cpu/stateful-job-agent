"""Business dataflow and counterexamples. Fakes do not measure semantic accuracy."""
import json
from types import SimpleNamespace

import pytest
from job_agent.agents.base import AgentGuardError
from fastapi.testclient import TestClient
from job_agent.evidence.aggregation import aggregate_parents
from job_agent.evidence.contracts import RequirementAnalysisCandidate
from job_agent.llm.providers.mock import result_from_raw_output
from job_agent.resume_workspace.api import create_resume_app
from job_agent.resume_workspace.contracts import SourceCreate
from job_agent.resume_workspace.parsing import ResumeParser
from job_agent.resume_workspace.parsing_contracts import AcceptDraft, EditVersion, FieldEdit
from job_agent.resume_workspace.repository import SqliteResumeRepository, WorkspaceConflict, WorkspaceNotFound
from job_agent.resume_workspace.match_contracts import AnalyzeRequest
from job_agent.resume_workspace.matching import WorkbenchMatcher, VersionSourceStore
from job_agent.resume_workspace.match_repository import MatchRepository
from job_agent.resume_workspace.generation_context import build_context, validate_context
from job_agent.resume_workspace.collaboration import CollaborationEngine, OnlineRoles, hard_review
from job_agent.resume_workspace.collaboration_contracts import CollaborationRequest, CollaborationDecision, WriterDraft, SummaryProposal
from job_agent.resume_workspace.collaboration_repository import CollaborationRepository
from job_agent.resume_workspace.rewrite import RewriteService, RewriteRoles, RewriteRequest, RewriteDecision, EditDraft, conservative_rewrite

JD='三年以上企业级 Agent 开发经验。'
TEXT='''姓名：合成同学
邮箱：private@example.invalid
项目经历
个人 Agent | 开发 | 2026
- 我使用 Python 开发 Agent 工具调用原型。
- 实现 Agent 状态持久化。
其他项目 | 开发 | 2023
- 使用 Python 开发其他领域接口三年。
- 未进行企业级生产部署。
'''
PATH='projects.0.bullets.0'


@pytest.fixture
def env(tmp_path):
    ws=SqliteResumeRepository(tmp_path/'ws.sqlite')
    source=ws.add_source('alice',SourceCreate(kind='original_resume',label='Synthetic',text=TEXT))
    draft=ws.save_draft('alice',ResumeParser().parse(source))
    version=ws.accept_draft('alice',draft.draft_id,AcceptDraft(title='Synthetic',expected_source_hash=source.content_hash,user_reviewed=True))
    return ws,version


class MatchingFake:
    provider_name='test-only';model='scoped-atoms-v1'
    def __init__(self,version,*,statuses=('supported','missing','missing'),alternatives=None,reliable=True,policy='source_only',conflict='material_conflict',bad_source=False):
        self.version=version;self.statuses=statuses;self.alternatives=alternatives or [[0,1,2]]
        self.reliable=reliable;self.policy=policy;self.conflict=conflict;self.bad_source=bad_source;self.calls=[]

    def generate_structured(self,**kw):
        self.calls.append(kw)
        if kw['output_schema'] is RequirementAnalysisCandidate:
            output={'requirements':[{'text':JD,'importance':'must','exact_quote':JD,
                'decomposition_reliable':self.reliable,'atoms':[
                    {'text':'Agent 开发经验','scope':'Agent 开发'},
                    {'text':'三年以上 Agent 开发经验','scope':'Agent 开发'},
                    {'text':'Agent 企业级应用经验','scope':'Agent 开发'}] if self.reliable else [],
                'alternatives':self.alternatives if self.reliable else []}]}
            if self.reliable and len(self.statuses)>3:
                output['requirements'][0]['atoms'] += [{'text':'Agent 状态持久化','scope':'Agent 开发'},
                                                     {'text':'Agent 独立运维','scope':'Agent 开发'}]
        else:
            store=VersionSourceStore(self.version,JD)
            sid=next(s for s,(p,f) in store.origins.items() if p==PATH)
            quote=store.texts[sid]
            statuses=self.statuses if self.reliable else self.statuses[:1]
            output={'atom_results':[]}
            for index,status in enumerate(statuses):
                active_sid=next(s for s,(p,f) in store.origins.items() if p=='projects.0.bullets.1') if index==3 else sid
                active_quote=store.texts[active_sid]
                aid=f'atom_001_{index+1:02d}' if self.reliable else 'atom_001'
                link={'link_id':f'l{index}','atom_id':aid,
                    'source_locator':{'source_id':'jd' if self.bad_source else active_sid,'exact_quote':JD if self.bad_source else active_quote},
                    'claim':active_quote,'level':'C1','support_status':status,'confidence':0.8,'needs_confirmation':True,
                    'usage_policy':self.policy,'conflict_kind':self.conflict if status=='contradictory' else None}
                output['atom_results'].append({'atom_id':aid,'links':[] if status=='missing' else [link], 'rationale':'Deterministic test judgment, not real semantic evidence.'})
        return result_from_raw_output(provider=self.provider_name,model=self.model,raw_output=json.dumps(output),
            output_schema=kw['output_schema'],trace=kw['trace'],latency_ms=1,input_tokens=20,output_tokens=10)


def match(env, **options):
    ws,v=env;provider=MatchingFake(v,**options);repo=MatchRepository(ws)
    req=AnalyzeRequest(request_key='semantic-match-key',version_id=v.version_id,expected_content_hash=v.content_hash,
                       title='Agent',jd_text=JD,mode='llm',allow_external_processing=True)
    mid,version,_=repo.begin('alice',v.resume_id,req)
    payload=WorkbenchMatcher(provider).analyze(mid,version,req)
    repo.complete('alice',mid,payload)
    return mid,payload,provider


def context(env,mid=None,**kwargs):
    ws,v=env
    with ws._connection() as db:
        return build_context(ws,db,'alice',v,JD,optimization_mode='targeted',match_id=mid,require_current=True,**kwargs)


def test_parent_partial_passes_only_supported_atoms_and_retains_missing_conditions(env):
    mid,payload,provider=match(env)
    ctx=context(env,mid)
    assert len(provider.calls)==2  # One decomposition, one judgment; Gate adds no calls.
    assert ctx.parents[0]['semantic_status']=='partial'
    assert ctx.parents[0]['supported_atom_ids']==['atom_001_01']
    assert [f.path for f in ctx.allowed_facts]==[PATH]
    fact=ctx.allowed_facts[0]
    assert fact.semantic_support=='supported' and fact.evidence_level=='C1' and fact.independent_truth=='not_verified'
    assert fact.needs_confirmation and fact.verification_pending
    assert len(ctx.gaps)==2 and all(g['status']=='missing_source' and g['hint'] for g in ctx.gaps)
    assert '三年' not in fact.text and '企业级' not in fact.text
    assert all(r.match_status=='unverified_lead' for r in payload.bundle.mapping.atom_results if r.links)
    assert context(env).identity['match_id']==mid  # Exact-identity reuse without another provider call.


@pytest.mark.parametrize('statuses,expected',[
    (('supported','supported','supported'),'supported'),
    (('partial','missing','missing'),'partial'),
    (('missing','missing','missing'),'gap'),
])
def test_atomic_partial_never_promoted_or_extracted(env,statuses,expected):
    mid,_,_=match(env,statuses=statuses)
    ctx=context(env,mid)
    assert ctx.parents[0]['semantic_status']==expected
    assert bool(ctx.allowed_facts)==(statuses[0]=='supported')


def test_unsplit_partial_is_conservative(env):
    mid,_,_=match(env,reliable=False,statuses=('partial',))
    ctx=context(env,mid)
    assert ctx.allowed_facts==[] and ctx.gaps[0]['status']=='partial'


def test_or_alternatives_preserved_and_scope_is_not_other_domain_tenure(env):
    mid,_,_=match(env,alternatives=[[0],[1,2]])
    ctx=context(env,mid)
    assert ctx.parents[0]['semantic_status']=='supported'
    assert ctx.parents[0]['alternatives']==[['atom_001_01'],['atom_001_02','atom_001_03']]
    assert all(f.path!= 'projects.1.bullets.0' for f in ctx.allowed_facts)
    assert any('三年以上 Agent' in g['text'] for g in ctx.gaps)


def test_five_and_atoms_do_not_lose_two_supported_children():
    from job_agent.evidence.aggregation import semantic_status
    parent=SimpleNamespace(requirement_id='r',text='five',atom_ids=list('abcde'),support_alternatives=[list('abcde')])
    def result(a,s):
        return SimpleNamespace(atom_id=a,has_contradiction=False,links=[SimpleNamespace(support_status='supported',conflict_kind=None)] if s else [])
    mapping=SimpleNamespace(atom_results=[result(a,a in 'bd') for a in 'abcde'])
    row=aggregate_parents(SimpleNamespace(parents=[parent]),mapping)[0]
    assert row['semantic_status']=='partial' and row['supported_atom_ids']==['b','d'] and row['missing_atom_ids']==['a','c','e']


@pytest.mark.parametrize('policy',['blocked','requires_confirmation'])
def test_explicit_business_use_restrictions_override_c1_support(env,policy):
    mid,_,_=match(env,policy=policy)
    ctx=context(env,mid)
    assert not ctx.allowed_facts and ctx.restrictions[0]['reason']==policy


@pytest.mark.parametrize('kind,allowed,status',[
    ('material_conflict',False,'conflict'),('requirement_unmet',True,'partial')])
def test_material_conflict_isolated_but_unmet_requirement_keeps_real_fact(env,kind,allowed,status):
    mid,_,_=match(env,statuses=('supported','contradictory','missing'),conflict=kind)
    ctx=context(env,mid)
    assert bool(ctx.allowed_facts)==allowed and ctx.parents[0]['semantic_status']==status
    view=MatchRepository(env[0]).get('alice',mid)
    assert view.rows[1].material_hint
    assert view.rows[1].semantic_status==('conflict' if not allowed else 'unmet')


def test_local_precheck_never_reused_as_semantic_match(env):
    ws,v=env;repo=MatchRepository(ws)
    req=AnalyzeRequest(request_key='local-match-key',version_id=v.version_id,expected_content_hash=v.content_hash,title='Agent',jd_text=JD)
    mid,version,_=repo.begin('alice',v.resume_id,req)
    repo.complete('alice',mid,WorkbenchMatcher().analyze(mid,version,req))
    with pytest.raises(WorkspaceConflict,match='semantic_match_required'):context(env,mid)


def test_jd_cannot_be_candidate_evidence(env):
    with pytest.raises(AgentGuardError):match(env,bad_source=True)


def test_five_and_parent_partial_projects_two_supported_facts(env):
    mid,_,provider=match(env,statuses=('missing','supported','missing','supported','missing'),alternatives=[[0,1,2,3,4]])
    ctx=context(env,mid)
    assert ctx.parents[0]['semantic_status']=='partial'
    assert ctx.parents[0]['supported_atom_ids']==['atom_001_02','atom_001_04']
    assert {f.path for f in ctx.allowed_facts}=={PATH,'projects.0.bullets.1'}
    assert len(ctx.gaps)==3 and len(provider.calls)==2


def test_cross_owner_wrong_jd_and_stale_version_are_rejected(env):
    ws,v=env;mid,_,_=match(env)
    with ws._connection() as db:
        with pytest.raises(WorkspaceNotFound):build_context(ws,db,'bob',v,JD,optimization_mode='targeted',match_id=mid)
        with pytest.raises(WorkspaceConflict,match='identity_mismatch'):build_context(ws,db,'alice',v,'other JD',optimization_mode='targeted',match_id=mid)
    newer=ws.edit_version('alice',v.resume_id,v.version_id,EditVersion(edits=[FieldEdit(path=PATH,value=v.document.projects[0].bullets[0].text+' 新增说明。')]))
    with pytest.raises(WorkspaceConflict,match='version_stale'):context(env,mid)
    with pytest.raises(WorkspaceConflict,match='identity_mismatch'):context((ws,newer),mid)
    # Supplementation never mutates the old matching result into supported.
    assert MatchRepository(ws).get('alice',mid).version_id==v.version_id


class WritingFake:
    provider_name='writing-test';model='no-quality-claim'
    def __init__(self,version,*,rewrite=False):self.version=version;self.rewrite=rewrite;self.calls=[]
    def generate_structured(self,**kw):
        self.calls.append(kw)
        text=self.version.document.projects[0].bullets[0].text
        if self.rewrite:
            data={'text':conservative_rewrite(text),'reason':'PRIVATE_WRITER_REASON'} if kw['output_schema'] is EditDraft else {'outcome':'accept','constraint':'Synthetic source-aligned review'}
        else:
            data={'proposals':[{'proposal_id':'p','source_path':PATH,'text':text,'reason':'PRIVATE_WRITER_REASON'}]} if kw['output_schema'] is WriterDraft else {'items':[{'proposal_id':'p','outcome':'accept','issue_code':'none','constraint':'Synthetic source-aligned review'}]}
        return result_from_raw_output(provider=self.provider_name,model=self.model,raw_output=json.dumps(data),output_schema=kw['output_schema'],trace=kw['trace'],latency_ms=1,input_tokens=20,output_tokens=10)


@pytest.mark.parametrize('purpose',['general','targeted'])
def test_actual_summary_writer_reviewer_context_and_approval(env,purpose):
    ws,v=env;mid=match(env)[0] if purpose=='targeted' else None
    provider=WritingFake(v);engine=CollaborationEngine(provider);repo=CollaborationRepository(ws)
    req=CollaborationRequest(request_key='summary-new-flow',version_id=v.version_id,expected_content_hash=v.content_hash,
        jd_text=JD if mid else '',optimization_mode=purpose,match_id=mid,mode='llm',allow_external_processing=True)
    rid,_=repo.begin('alice',v.resume_id,req,engine);token,state,version=repo.claim('alice',rid)
    engine.execute(state,version,lambda s:repo.checkpoint('alice',rid,token,s));repo.release('alice',rid,token)
    assert state.status=='awaiting_approval' and len(provider.calls)==2
    assert all('generation_context' in c['user_prompt'] and 'not_verified' in c['user_prompt'] for c in provider.calls)
    assert 'PRIVATE_WRITER_REASON' not in provider.calls[1]['user_prompt']
    assert all('private@example.invalid' not in c['user_prompt'] for c in provider.calls)
    if mid:assert all('其他领域接口三年' not in c['user_prompt'] for c in provider.calls)
    last=state.drafts[-1]
    out=repo.decide('alice',rid,'p',CollaborationDecision(action='accept',expected_parent_version_id=v.version_id,
                   draft_revision=last.revision,draft_hash=last.draft_hash,user_reviewed=True))
    assert out.version.sequence==v.sequence+1 and out.version.document.projects==v.document.projects


@pytest.mark.parametrize('purpose',['general','targeted'])
def test_actual_rewrite_writer_reviewer_context_and_approval_without_jd_in_general(env,purpose):
    ws,v=env;mid=match(env)[0] if purpose=='targeted' else None
    provider=WritingFake(v,rewrite=True);service=RewriteService(ws,provider)
    req=RewriteRequest(request_key='rewrite-new-flow',version_id=v.version_id,expected_content_hash=v.content_hash,
        source_path=PATH,jd_text=JD if mid else '',optimization_mode=purpose,match_id=mid,mode='llm',allow_external_processing=True)
    state=service.start('alice',v.resume_id,req)
    assert state['status']=='awaiting_approval' and len(provider.calls)==2
    assert all('generation_context' in c['user_prompt'] and '其他领域接口三年' not in c['user_prompt'] for c in provider.calls)
    assert 'PRIVATE_WRITER_REASON' not in provider.calls[1]['user_prompt']
    result=service.decide('alice',state['run_id'],RewriteDecision(action='accept',expected_parent_version_id=v.version_id,
        expected_draft_hash=state['drafts'][-1]['draft_hash'],user_reviewed=True))
    assert result['version']['sequence']==v.sequence+1
    assert service.get('alice',state['run_id'])['independent_truth']=='not_verified'


def test_tampered_context_and_unmatched_original_cannot_be_generated_but_are_not_deleted(env):
    ws,v=env;mid,_,_=match(env);ctx=context(env,mid)
    bad=ctx.model_copy(deep=True);bad.allowed_facts[0].text='伪造三年企业级经历';bad.sealed()
    with ws._connection() as db:
        with pytest.raises(WorkspaceConflict,match='context_changed'):validate_context(ws,db,'alice',v,bad.model_dump())
    draft=WriterDraft(proposals=[SummaryProposal(proposal_id='x',source_path='projects.1.bullets.0',
        text=v.document.projects[1].bullets[0].text,reason='Not matched but remains in resume')])
    assert hard_review(draft,v,ctx.model_dump())
    assert ws.get_version('alice',v.resume_id,v.version_id).document.projects==v.document.projects


@pytest.mark.parametrize('text',['我使用 Python 开发三年以上企业级 Agent。','已通过独立验证的企业级 Agent 开发经历。'])
def test_years_scope_or_verification_inflation_is_deterministically_rejected(text):
    from job_agent.resume_workspace.claim_audit import deterministic_hard_issues
    assert deterministic_hard_issues('个人 Agent 项目原型。',text)


@pytest.mark.parametrize('alternatives',[[[0,3]],[],[[0],[0]]])
def test_invalid_atom_logic_rejected(alternatives):
    with pytest.raises(ValueError):RequirementAnalysisCandidate.model_validate({'requirements':[{
        'text':JD,'importance':'must','exact_quote':JD,'decomposition_reliable':True,
        'atoms':[{'text':'Agent 开发','scope':'Agent'},{'text':'Agent 三年','scope':'Agent'}], 'alternatives':alternatives}]})


def test_normal_entry_without_jd_and_targeted_requires_semantic_match_via_http(env):
    ws,v=env
    with TestClient(create_resume_app(ws,resolve_identity={'a':'alice'}.get,task_worker_enabled=False)) as client:
        headers={'Authorization':'Bearer a'}
        body={'version_id':v.version_id,'expected_content_hash':v.content_hash,'optimization_mode':'general','request_key':'http-general-summary'}
        response=client.post(f'/api/v2/resumes/{v.resume_id}/collaborations',headers=headers,json=body)
        assert response.status_code==201,response.text
        assert response.json()['state']['status']=='awaiting_approval'
        body.update(source_path=PATH,request_key='http-general-rewrite')
        response=client.post(f'/api/v2/resumes/{v.resume_id}/rewrites',headers=headers,json=body)
        assert response.status_code==201 and response.json()['status']=='awaiting_approval'
        body.update(optimization_mode='targeted',jd_text=JD,request_key='http-targeted-no-match')
        response=client.post(f'/api/v2/resumes/{v.resume_id}/rewrites',headers=headers,json=body)
        assert response.status_code==409 and response.json()['detail']=='generation_semantic_match_required'


def test_rehashed_wrong_quote_or_match_result_after_generation_cannot_pass_approval(env):
    ws,v=env;mid,_,_=match(env)
    service=RewriteService(ws)
    req=RewriteRequest(request_key='tamper-match-after',version_id=v.version_id,expected_content_hash=v.content_hash,
        source_path=PATH,optimization_mode='targeted',match_id=mid,jd_text=JD)
    state=service.start('alice',v.resume_id,req)
    from job_agent.resume_workspace.matching import digest
    with ws._connection(write=True) as db:
        row=db.execute('SELECT payload_json FROM rw_matches WHERE match_id=?',(mid,)).fetchone()
        payload=json.loads(row['payload_json'])
        payload['bundle']['mapping']['atom_results'][0]['links'][0]['source_span']['exact_quote']='fabricated quote'
        raw=json.dumps(payload,ensure_ascii=False)
        db.execute('UPDATE rw_matches SET payload_json=?,payload_hash=? WHERE match_id=?',(raw,digest(raw),mid))
    with pytest.raises(ValueError):service.decide('alice',state['run_id'],RewriteDecision(action='accept',
        expected_parent_version_id=v.version_id,expected_draft_hash=state['drafts'][-1]['draft_hash'],user_reviewed=True))
    assert len(ws.list_versions('alice',v.resume_id))==1


def test_old_summary_checkpoint_without_context_remains_readable_and_resumable(env):
    ws,v=env;repo=CollaborationRepository(ws);engine=CollaborationEngine()
    req=CollaborationRequest(request_key='legacy-checkpoint',version_id=v.version_id,expected_content_hash=v.content_hash,jd_text=JD)
    rid,_=repo.begin('alice',v.resume_id,req,engine)
    from job_agent.resume_workspace.matching import digest
    with ws._connection(write=True) as db:
        row=db.execute('SELECT * FROM rw_collaborations WHERE run_id=?',(rid,)).fetchone()
        state=json.loads(row['state_json']);state.pop('generation_context')
        request=json.loads(row['request_json']);request.pop('optimization_mode');request.pop('match_id')
        raw=json.dumps(request,ensure_ascii=False);encoded=json.dumps(state,ensure_ascii=False)
        db.execute('UPDATE rw_collaborations SET request_json=?,request_hash=?,state_json=?,state_hash=? WHERE run_id=?',
                   (raw,digest(v.resume_id+raw),encoded,digest(encoded),rid))
    assert repo.get('alice',rid).state.generation_context is None
    token,state,version=repo.claim('alice',rid)
    engine.execute(state,version,lambda s:repo.checkpoint('alice',rid,token,s));repo.release('alice',rid,token)
    assert repo.get('alice',rid).state.status=='awaiting_approval'


@pytest.mark.parametrize('kind,restricted',[('material_conflict',True),('requirement_unmet',False)])
def test_general_mode_preserves_known_use_restrictions_but_not_job_failures(env,kind,restricted):
    ws,v=env;match(env,statuses=('supported','contradictory','missing'),conflict=kind)
    with ws._connection() as db:
        if restricted:
            with pytest.raises(WorkspaceConflict,match='source_restricted'):
                build_context(ws,db,'alice',v,optimization_mode='general',source_path=PATH)
        else:
            ctx=build_context(ws,db,'alice',v,optimization_mode='general',source_path=PATH)
            assert ctx.allowed_facts[0].path==PATH and ctx.goal==''
