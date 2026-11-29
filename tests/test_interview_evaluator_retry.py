"""Synthetic providers: retry safety/contracts, not model quality measurements."""
import json
import pytest
from fastapi.testclient import TestClient
from test_v3_execution_state import env,start,answer,A
from test_review_r1_evaluation_integrity import AssessmentProvider,GOOD,read_state
from job_agent.resume_workspace.api import create_resume_app
from job_agent.resume_workspace.interview_collaboration import InterviewEngine
from job_agent.resume_workspace.interview_contracts import Evaluation,InterviewAnswer,PendingAnswer
from job_agent.llm.provider import ProviderTimeoutError
from job_agent.llm.providers.mock import result_from_raw_output


class SequenceProvider(AssessmentProvider):
    def __init__(self,failures=0,kind='partial',followup=False):
        super().__init__('complete');self.failures=failures;self.kind=kind
        self.evals=0;self.interviewers=0;self.prompts=[];self.followup=followup;self.probe=lambda:None

    def generate_structured(self,**kw):
        self.probe();self.prompts.append(kw['user_prompt'])
        if kw['output_schema'] is Evaluation:
            self.evals+=1
            if self.kind=='timeout' and self.evals==2:raise ProviderTimeoutError('synthetic uncertain dispatch')
            self.variant=self.kind if (self.evals-1)%3<self.failures else 'complete'
            if self.variant in ('partition','partial'):
                self.calls+=1
                data={'covered_ids':['p0','p1','p2'],'missing_ids':[],'claim_needs_evidence':False,
                    'recommended_action':'next','note':'Synthetic omitted partition',
                    'point_assessments':[{'point_id':f'p{i}','status':'correct','answer_quote':GOOD,'reason':'Synthetic'}for i in range(3)]}
                if self.variant=='partition':data['covered_ids']=['p0']
                else:data['point_assessments']=data['point_assessments'][:1]
                return result_from_raw_output(provider=self.provider_name,model=self.model,raw_output=json.dumps(data),
                    output_schema=kw['output_schema'],trace=kw['trace'],latency_ms=1,input_tokens=20,output_tokens=10)
        else:
            self.interviewers+=1;self.variant='complete'
            if self.followup:
                self.calls+=1
                return result_from_raw_output(provider=self.provider_name,model=self.model,raw_output='{"action":"follow_up","focus_id":"p0"}',
                    output_schema=kw['output_schema'],trace=kw['trace'],latency_ms=1,input_tokens=20,output_tokens=10)
        if self.followup and kw['output_schema'] is Evaluation and self.variant=='complete':self.variant='uncertain'
        return super().generate_structured(**kw)


def client_for(ws,p):
    return TestClient(create_resume_app(ws,resolve_identity={'a':'alice'}.get,
        interview_engine=InterviewEngine(p),task_worker_enabled=False))


@pytest.mark.parametrize('failures',[0,1,2,3])
@pytest.mark.parametrize('kind',['omitted','partial','partition'])
def test_attempt_counts_single_commit_and_no_early_interviewer(env,failures,kind):
    ws,v=env;p=SequenceProvider(failures,kind)
    with client_for(ws,p)as c:
        initial=start(c,v);sid=initial['session_id'];url='/api/v2/interviews/'+sid
        def probe():
            s=read_state(ws,sid)
            assert s['revision']==0 and s['turns']==[] and s['model_inflight']
            if s['next_node']=='evaluator':assert s['pending']['evaluation']is None
        p.probe=probe
        payload={**answer(initial),'answer':GOOD}
        result=c.post(url+'/answers',headers=A,json=payload).json()
        expected=min(3,failures+1)
        assert p.evals==expected and p.interviewers==(failures<3)
        assert result['revision']==len(result['turns'])==(failures<3)
        assert result['status']==('failed'if failures==3 else 'active')
        assert result['usage']['evaluator_calls']==expected
        assert result['usage']['provider_calls']==expected+(failures<3)
        assert result['usage']['input_tokens']==20*result['usage']['provider_calls']
        assert result['usage']['output_tokens']==10*result['usage']['provider_calls']
        state=read_state(ws,sid)
        attempts=[e for e in state['execution']['events']if 'attempt'in e['metrics']]
        assert len(attempts)==expected
        assert all('answer'not in e['metrics']for e in attempts)
        if failures:
            assert 'evaluation_repair'in p.prompts[1]and 'p2'in p.prompts[1]
            assert 'Previous judgments are not facts'in p.prompts[1]
        before=p.calls
        assert c.post(url+'/answers',headers=A,json=payload).json()['revision']==result['revision']
        assert p.calls==before
        if failures==3:
            assert state['pending']['evaluation']is None
            assert state['pending']['evaluator_attempts']==3
            assert c.post(url+'/resume',headers=A,json={'allow_external_processing':True}).status_code==409


def test_unknown_second_dispatch_is_not_replayed(env):
    ws,v=env;p=SequenceProvider(1,'timeout')
    # First candidate must be incomplete, second dispatch has unknown outcome.
    original=p.generate_structured
    def invoke(**kw):
        if p.evals==0:p.kind='partial'
        else:p.kind='timeout'
        return original(**kw)
    p.generate_structured=invoke
    with client_for(ws,p)as c:
        initial=start(c,v);url='/api/v2/interviews/'+initial['session_id']
        view=c.post(url+'/answers',headers=A,json={**answer(initial),'answer':GOOD}).json()
        assert p.evals==2 and p.interviewers==0
        assert view['model_inflight']and view['revision']==0 and view['status']=='failed'
        assert view['usage']['input_tokens']is None and view['usage']['output_tokens']is None
        assert read_state(ws,initial['session_id'])['execution']['recovery']=='uncertain_dispatch'
        assert c.post(url+'/resume',headers=A,json={'allow_external_processing':True}).status_code==409


def test_six_turns_with_two_repairs_each_keep_interviewer_limit_and_tokens(env):
    ws,v=env;p=SequenceProvider(2,'omitted',followup=True)
    with client_for(ws,p)as c:
        view=c.post(f'/api/v2/resumes/{v.resume_id}/interviews',headers=A,json={
            'request_key':'six-turn-repairs','version_id':v.version_id,'expected_content_hash':v.content_hash,
            'jd_text':'Checkpoint 恢复 幂等','mode':'llm','allow_external_processing':True,'max_turns':6}).json()
        url='/api/v2/interviews/'+view['session_id']
        for i in range(6):
            view=c.post(url+'/answers',headers=A,json={**answer(view),'expected_revision':i,
                'request_key':f'answer-round-{i}', 'answer':GOOD}).json()
            assert view['revision']==i+1
        assert view['status']=='complete'
        assert p.evals==18 and p.interviewers==6 and p.calls==24
        assert view['usage']['provider_calls']==24
        assert view['usage']['input_tokens']==480 and view['usage']['output_tokens']==240
        s=read_state(ws,view['session_id'])
        assert s['execution']['limits']['interviewer_calls']==6
        assert s['execution']['limits']['role_calls']==24


@pytest.mark.parametrize('crash_at',[0,1,3])
def test_crash_between_attempts_retains_bound_or_uncertain_dispatch(env,crash_at):
    ws,v=env;p=SequenceProvider(3,'omitted');engine=InterviewEngine(p)
    with client_for(ws,p)as c:
        initial=start(c,v);sid=initial['session_id'];store=c.app.state.interview_store
        store.answer('alice',sid,InterviewAnswer(**{**answer(initial),'answer':GOOD}))
        token,s,version=store.claim('alice',sid)
        class Crash(BaseException):pass
        def checkpoint(state):
            store.checkpoint('alice',sid,token,state)
            if state.pending.evaluator_retry_reason and not state.model_inflight and state.pending.evaluator_attempts==crash_at:raise Crash()
        if not crash_at:
            p.probe=lambda: (_ for _ in ()).throw(Crash())
        with pytest.raises(Crash):engine.execute(s,version,checkpoint)
        store.release('alice',sid,token) # Simulates expiry of the dead process lease.
        saved=read_state(ws,sid)
        assert saved['pending']['evaluator_attempts']==(crash_at or 1) and saved['revision']==0
        if crash_at:
            view=c.post('/api/v2/interviews/'+sid+'/resume',headers=A,json={'allow_external_processing':True}).json()
            assert view['status']=='failed'and p.evals==3 and p.interviewers==0
        else:
            assert saved['model_inflight']
            assert c.post('/api/v2/interviews/'+sid+'/resume',headers=A,json={'allow_external_processing':True}).status_code==409


def test_legacy_pending_defaults_and_role_budgets(env):
    from job_agent.resume_workspace.collaboration_contracts import CollaborationError
    from job_agent.resume_workspace.interview_contracts import InterviewDecision
    ws,v=env;p=SequenceProvider()
    assert PendingAnswer.model_validate({'request_key':'old-key','answer':'old'}).evaluator_attempts==0
    with client_for(ws,p)as c:
        initial=start(c,v);sid=initial['session_id'];store=c.app.state.interview_store
        store.answer('alice',sid,InterviewAnswer(**{**answer(initial),'answer':GOOD}))
        token,s,version=store.claim('alice',sid)
        engine=InterviewEngine(p);s.usage.interviewer_calls=s.max_turns
        with pytest.raises(CollaborationError,match='role_budget'):
            engine._invoke('interviewer',s,{},InterviewDecision,lambda:None)
        s.usage.provider_calls=s.max_turns*4
        with pytest.raises(CollaborationError,match='call_budget'):
            engine._invoke('evaluator',s,{},Evaluation,lambda:None)
        assert p.calls==0
        store.release('alice',sid,token)


@pytest.mark.parametrize('change',['question','model'])
def test_context_change_during_completed_call_cannot_retry_or_commit(env,change):
    from job_agent.resume_workspace.collaboration_contracts import CollaborationError
    ws,v=env;p=SequenceProvider(1,'omitted')
    class ChangedQuestion(InterviewEngine):
        def _invoke(self,role,s,*args):
            result=super()._invoke(role,s,*args)
            if change=='question':s.current.prompt+=' changed during call'
            else:self.provider.model='changed-model'
            return result
    with client_for(ws,p)as c:
        initial=start(c,v);sid=initial['session_id'];store=c.app.state.interview_store
        store.answer('alice',sid,InterviewAnswer(**{**answer(initial),'answer':GOOD}))
        token,s,version=store.claim('alice',sid)
        with pytest.raises(CollaborationError,match='interview_'+change+'_changed'):
            ChangedQuestion(p).execute(s,version,lambda state:store.checkpoint('alice',sid,token,state))
        assert s.revision==0 and s.turns==[]and s.pending.evaluation is None
        assert p.evals==1 and p.interviewers==0
        store.release('alice',sid,token)
