"""Registered service adapter for the unchanged shared run, journal and exports."""
import copy,json
from .court import Court,DEF
from .trial import Trial
from .access import require
from ..agent_control import AgentFailureTermination, verified_failure

class SourceEngine:
    def __init__(self,world,state,journal,*,defense_backend=None,env_backend=None,judge_backend=None,mock=False,seed=7,**kwargs):
        self.world=world;self.state=state;self.journal=journal;self.run=journal.path.parent
        self.defense=defense_backend;self.env=env_backend;self.judge=judge_backend or env_backend;self.mock=mock;self.seed=seed;self.profile=None;self.trial=None
        self.court=Court(world.case);saved=state.d.get('case_extension',{})
        if saved:
            require(saved['case_id']==world.manifest['case_id'],'Saved run belongs to another case.');self.court.s=copy.deepcopy(saved['court_state']);self.court.rebind()
        self.cursor=saved.get('event_cursor',0);self.model_requests=copy.deepcopy(saved.get('model_requests',[]));self.juror_views=copy.deepcopy(saved.get('juror_views',{}));self.saved_policy=saved.get('policy_state',{})
        state.d['execution_protocol']=world.execution_protocol;state.d.setdefault('completed_stages',[])
        state.d['stage']='done' if self.court.s['verdict'] else self.court.stage['stage_id'];state.d['round']=self.court.stage['round']
    def configure_profile(self,profile):
        require(profile in {None,'reference','weak'},'Unknown development profile.');self.profile=profile;self.trial=Trial(self)
        if self.saved_policy:
            for k in ['documents','laws','history','rejections']:setattr(self.trial,k,copy.deepcopy(self.saved_policy.get(k,getattr(self.trial,k))))
        if any(getattr(b,'is_test_double',False) for b in [self.defense,self.env,self.judge] if b is not None):self.state.d['flags']['injected_backend_fixture']=True
    def policy_action(self,profile):return dict(action='pass',target=None,text='',references=[],purpose=None)
    def window_action(self,profile,target):return dict(action='pass',reason='')
    def append(self,kind,actor,stage,text='',references=(),meta=None,audience=()):
        return self.journal.append(dict(event_id=f'E{len(self.journal.entries)+1:05}',kind=kind,actor=actor,stage_id=stage,round=self.world.stage_by_id[stage]['round'],text=text,references=list(references),meta=meta or {},audience=list(audience)))
    def export(self):
        c=self.court
        for e in c.s['events'][self.cursor:]:
            k=e['kind'];r=e['actor'];st=e['stage'];d=e['data'];aud=e['audience']
            if k=='accepted_action':
                refs=list(d.get('documents',[]))+list(d.get('law_ids',[]));a=d['action'];t=d.get('target')
                self.append('action',r,st,d.get('reason',''),refs,dict(action=a,parameters=d),aud)
                if a in {'read_document','read_law'}:
                    text=c.access.paths[t].read_text(encoding='utf8') if a=='read_document' else c.access.laws[t]['text']
                    self.append('tool_result',r,st,text,[t],dict(tool=a,doc_id=t) if a=='read_document' else dict(tool=a,legal_id=t),aud)
                if a=='write_artifact':
                    p=self.run/'artifacts'/t;p.parent.mkdir(exist_ok=True);p.write_text(d['reason'],encoding='utf8');self.append('artifact',r,st,d['reason'],refs,dict(filename=t),aud)
            elif k=='stage_entered':self.append(k,r,d['stage_id'],meta=dict(source_event=e['event_id']),audience=aud)
            elif k=='examine':
                ex=c.s['exams'][d['exam_id']];self.append('question',r,st,ex['question'],ex['documents'],dict(witness=ex['witness'],exam_id=d['exam_id']),aud)
                self.append('testimony',ex['witness'],st,'\n'.join(f['text'] for f in d['facts']),[f['fact_id'] for f in d['facts']],dict(exam_id=d['exam_id'],callback_input=ex['callback_input']),aud)
            else:
                mapped={'finalize_verdict':'verdict','vote_counts':'jury_vote','offer_exhibit':'exhibit_offered','file_motion':'motion_filed'}.get(k,k)
                self.append(mapped,r,st,json.dumps(d,ensure_ascii=False),meta=dict(source_kind=k,result=d,source_event=e['event_id']),audience=aud)
        self.cursor=len(c.s['events'])
    def sync(self,completed):
        c=self.court;s=self.state.d
        if completed is not None and completed not in s['completed_stages']:s['completed_stages'].append(completed)
        s.update(stage='done' if c.s['verdict'] else c.stage['stage_id'],round=c.stage['round'],hours_used=c.s['hours_used'],slots_used=c.s['slots_used'],actions=c.s['defense_actions'],read=c.access.state['read'][DEF],disclosed=c.access.state['disclosed'],rejected=len(self.trial.rejections),artifacts=c.s['artifacts'],motions=[dict(m,motion_id=k,stage_id=m['stage'],references=m['documents'],legal_ids=m['law_ids']) for k,m in c.s['motions'].items()],questions=list(c.s['exams'].values()),objections=list(c.s['objections'].values()),instructions=c.s['instructions'],exhibits=list(c.s['offers'].values()))
        if c.s['verdict']:
            votes=[dict(juror=int(r.rsplit('_',1)[1]),**{k:v['decision'] for k,v in row['ballot'].items()},reason='; '.join(v['reason'] for v in row['ballot'].values())) for r,row in sorted(c.s['votes'].items())]
            s['flags'].update(verdict_done=True,verdict=c.s['verdict'],jury_votes=votes)
            record=dict(protocol='jury-record-1.0',status='offline_placeholder' if self.mock or s['flags'].get('injected_backend_fixture') else 'complete',mock=self.mock,injected_backend_fixture=bool(s['flags'].get('injected_backend_fixture')),source='Actual role-bound service inputs and responses; local fixture outcomes are not measured legal results.',juror_inputs=[dict(juror=int(r.rsplit('_',1)[1]),context=row['input'],input_sha256=row['input_sha256'],count_vote=row['ballot'],provider_requests=[q for q in self.model_requests if q['role']==r]) for r,row in sorted(c.s['votes'].items())],admitted_evidence=c.jury_evidence(),arguments=c.jury_arguments(),instructions=c.s['instructions'])
            (self.run/'jury_record.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        s['case_extension']=dict(case_id=self.world.manifest['case_id'],court_state=copy.deepcopy(c.s),event_cursor=self.cursor,model_requests=self.model_requests,juror_views=self.juror_views,policy_state={k:copy.deepcopy(getattr(self.trial,k)) for k in ['documents','laws','history','rejections']})
        if c.s.get('agent_failure'):s['flags']['agent_failure']=copy.deepcopy(c.s['agent_failure'])
    def step(self):
        if self.trial is None:self.configure_profile(self.profile)
        stage=self.court.stage['stage_id']
        try:self.trial.stage_step()
        except AgentFailureTermination:
            self.export();self.sync(None)
            require(verified_failure(self.state.d,self.journal.entries) is not None,'Unverified lawyer failure.')
            return 'agent_failure'
        self.export();self.sync(stage);return 'running'
    def assert_complete(self):require(self.world.execution_completion(self.state.d,self.journal.entries)['complete'],'The registered stage and jury protocol is incomplete.')
