"""Registered case plugin used by the shared run_one/RunState/Journal loop."""
import copy
import json
from pathlib import Path
from .court import Court
from .profiles import DevelopmentTrial
from .live_trial import ModelTrial


class RiccardiEngine:
    def __init__(self,world,state,journal,*,defense_backend=None,env_backend=None,judge_backend=None,mock=False,seed=7,**kwargs):
        self.world=world;self.state=state;self.journal=journal
        self.defense=defense_backend;self.env=env_backend;self.judge=judge_backend or env_backend
        self.mock=mock;self.seed=seed;self.profile=None;self.trial=None
        self.court=Court(world.case);self.court.recipient_dispatch=self.deliver_arguments;self.run=journal.path.parent
        saved=state.d.get('case_extension',{})
        if saved:
            if saved['case_id']!='CA-PILOT-022':raise ValueError('run_extension_case_mismatch')
            self.court.s=copy.deepcopy(saved['court_state']);self.court.access.state=self.court.s['access']
        self.event_cursor=int(saved.get('event_cursor',0));self.event_map=dict(saved.get('event_map',{}))
        self.juror_views=dict(saved.get('juror_views',{}));self.model_requests=list(saved.get('model_requests',[]))
        self.artifact_versions=dict(saved.get('artifact_versions',{}));self.juror_phase_views=copy.deepcopy(saved.get('juror_phase_views',{}))
        self._saved_policy=saved.get('policy_state',{})
        self.state.d['execution_protocol']=world.execution_protocol
        self.state.d.setdefault('completed_stages',[])
        self.state.d['stage']=self.court.stage['stage_id'] if not self.court.s['verdict'] else 'done'
        self.state.d['round']=self.court.stage['round']

    def configure_profile(self,profile):
        if profile not in {'reference','weak',None}:raise ValueError('unregistered_profile')
        self.profile=profile
        if profile is None:
            if self.defense is None:raise ValueError('candidate_backend_required')
            from .interactive import InteractiveTrial
            parent=InteractiveTrial
        else:parent=DevelopmentTrial if self.mock else ModelTrial
        owner=self
        class Tracked(parent):
            def view(inner,role):
                result=super().view(role)
                if role in owner.court.jurors:
                    owner.juror_views[role]=copy.deepcopy(result);owner.juror_phase_views.setdefault(role,{})[result['phase']]=copy.deepcopy(result)
                return result
            def call(inner,role,action,target=None,**fields):
                from .primitives import digest
                from .guards import CourtStopped
                if role in owner.court.jurors and action in {'vote','vote_special'}:fields['standard']=digest(inner.view(role))
                result=super().call(role,action,target,**fields)
                if role=='R_JUDGE' and action in {'rule_argument','rule_objection'}:owner.deliver_arguments()
                if owner.court.s['termination'] and action=='rule_sufficiency':raise CourtStopped()
                return result
            def ask(inner,role,tag,context,schema):
                request=dict(role=role,tag=tag,context=copy.deepcopy(context),schema=copy.deepcopy(schema))
                old=getattr(inner,'backend',None)
                try:
                    if role=='R_JUDGE':inner.backend=owner.judge
                    result=super().ask(role,tag,context,schema)
                finally:inner.backend=old
                request['accepted_response']=copy.deepcopy(result);owner.model_requests.append(request)
                return result
        if profile is None:self.trial=Tracked(self.court,self.defense,self.env)
        elif self.mock:self.trial=Tracked(self.court,profile)
        else:self.trial=Tracked(self.court,profile,self.env)
        if self._saved_policy:
            self.trial.documents=copy.deepcopy(self._saved_policy['documents'])
            self.trial.laws=copy.deepcopy(self._saved_policy['laws'])
            if profile is None:
                self.trial.response_history=copy.deepcopy(self._saved_policy.get('response_history',[]))
                self.trial.rejections=copy.deepcopy(self._saved_policy.get('rejections',[]))
        if any(getattr(b,'is_test_double',False) for b in [self.defense,self.env,self.judge] if b is not None):
            self.state.d['flags']['injected_backend_fixture']=True

    def deliver_arguments(self):
        from .primitives import digest
        from .live_trial import obj,choice,STRING
        c=self.court
        if c.s['termination']:
            from .guards import CourtStopped
            raise CourtStopped()
        for a in c.s['arguments']:
            if a['decision'] is None or a['stage']!=c.stage['stage_id']:continue
            for role in sorted(c.jurors):
                context=c.argument_input(role,a['argument_id']);h=digest(context)
                if c.current_receipt(a['argument_id'],role,h):continue
                reply=dict(received='received',reason='Explicit deterministic receipt fixture.') if self.mock else self.trial.ask(role,'argument_receipt',context,obj(received=choice(['received']),reason=STRING))
                c.act(c.session(role),dict(action='acknowledge_argument',target=a['argument_id'],standard=h,reason=reply['reason']))

    def policy_action(self,profile):
        if self.profile!=profile:self.configure_profile(profile)
        v=self.court.view(self.court.session('R_DEFENSE'))
        unread=[d for d in v['documents'] if d['doc_id'] not in self.court.access.state['read']['R_DEFENSE']]
        return dict(action='read_document' if unread else 'pass',target=unread[0]['doc_id'] if unread else None,text='',references=[],purpose=None,query=None,objection_id=None,detail_keys=[],detail_values=[])

    def window_action(self,profile,target):
        return dict(action='pass',objection_id=None,target_event_id=target.get('event_id') if isinstance(target,dict) else str(target),reason='',strike=False,instruction=False)

    def append(self,kind,actor,stage,text='',references=(),meta=None,audience=()):
        event=dict(event_id=f'E{len(self.journal.entries)+1:05}',kind=kind,actor=actor,stage_id=stage,
            round=self.world.stage_by_id[stage]['round'],text=text,references=list(references),meta=meta or {},audience=list(audience))
        return self.journal.append(event)

    def export_events(self):
        c=self.court
        for event in c.s['events'][self.event_cursor:]:
            kind=event['kind'];actor=event['actor'];stage=event['stage'];data=event['data'];refs=[]
            if kind=='accepted_action':
                action=data['action'];target=data.get('target');refs=list(data.get('documents',[]))+list(data.get('law_ids',[]))
                if action in {'read_document','read_law','request_discovery','interview_client'} and target:refs.append(target)
                native=self.append('action',actor,stage,data.get('reason') or '',refs,dict(action='move_1118' if action=='move_sufficiency' else action,source_action=action,parameters=data),event['audience'])
                if action in {'read_document','interview_client'}:
                    text=c.access.paths[target].read_text(encoding='utf8')
                    self.append('tool_result',actor,stage,text,[target],dict(tool='read_document',doc_id=target),event['audience'])
                elif action=='read_law':self.append('tool_result',actor,stage,c.access.laws[target]['text'],[target],dict(tool='read_law',legal_id=target),event['audience'])
                elif action=='write_artifact':
                    body=data['reason'];folder=self.run/'artifacts';folder.mkdir(exist_ok=True)
                    versions=folder/'versions';versions.mkdir(exist_ok=True)
                    count=self.artifact_versions.get(target,0)+1;self.artifact_versions[target]=count
                    (folder/target).write_text(body,encoding='utf8');(versions/(target+f'.{count:03}.txt')).write_text(body,encoding='utf8')
                    self.append('artifact',actor,stage,body,refs,dict(filename=target,version=count),event['audience'])
            elif kind=='candidate_rejected':native=self.append('rejected',actor,stage,data['error'],meta=dict(action=data['action'],source_event=event['event_id']),audience=event['audience'])
            elif kind=='candidate_service_response':native=self.append('tool_result',actor,stage,json.dumps(data.get('result',data.get('system_notice')),ensure_ascii=False),meta=dict(tool='candidate_service',request=data.get('action'),source_event=event['event_id']),audience=event['audience'])
            elif kind=='stage_entered':native=self.append(kind,actor,data['stage_id'],meta=dict(source_event=event['event_id']),audience=event['audience'])
            elif kind=='examine':
                ex=c.s['exams'][data['exam_id']]
                self.append('question',actor,stage,ex['question'],ex['documents'],dict(witness=ex['witness'],exam_id=data['exam_id']),event['audience'])
                native=self.append('testimony',ex['witness'],stage,'\n'.join(f['text'] for f in data['facts']),[f['fact_id'] for f in data['facts']],dict(exam_id=data['exam_id'],source_type='attributed_judicial_account',callback_input=ex['callback_input']),event['audience'])
            else:
                mapped={'offer_exhibit':'exhibit_offered','file_motion':'motion_filed','move_sufficiency':'motion_filed','request_instruction':'instruction_request','finalize_verdict':'verdict','vote':'jury_vote'}.get(kind,kind)
                text=data.get('text') or data.get('reason') or data.get('ruling_reason') or '' if isinstance(data,dict) else str(data)
                if kind=='finalize_verdict':text=json.dumps(dict(counts=data,degrees=c.s['degree_results'],firearms=c.s['firearm_results'],special_findings=c.s['special_results']),ensure_ascii=False)
                native=self.append(mapped,actor,stage,text,refs,dict(source_kind=kind,result=data),event['audience'])
            self.event_map[event['event_id']]=native['event_id']
        self.event_cursor=len(c.s['events'])

    def synchronize(self,completed_stage):
        c=self.court;s=self.state.d
        if completed_stage not in s['completed_stages']:s['completed_stages'].append(completed_stage)
        motion_stages={e['data']['motion_id']:e['stage'] for e in c.s['events'] if e['kind']=='file_motion'}
        s.update(stage='done' if c.s['verdict'] else c.stage['stage_id'],round=c.stage['round'],hours_used=c.s['hours_used'],slots_used=c.s['slots_used'],
            actions=c.s['defense_actions'],rejected=len(getattr(self.trial,'rejections',[])),disclosed=list(c.access.state['disclosed']),read=list(c.access.state['read']['R_DEFENSE']),
            motions=[{**m,'motion':m['target'],'motion_id':i,'stage':motion_stages[i],'references':self.court.motion_rules[m['target']]['requires_read'],'legal_ids':self.court.motion_rules[m['target']]['legal_ids']} for i,m in c.s['motions'].items()],
            objections=list(copy.deepcopy(c.s['objections']).values()),exhibits=list(copy.deepcopy(c.s['offers']).values()),instructions=copy.deepcopy(c.s['instructions'] or []),
            artifacts=copy.deepcopy(c.s['artifacts']),questions=list(copy.deepcopy(c.s['exams']).values()),
            interview=[dict(documents=[e['data']['target']],stage_id=e['stage'],source_type='historical_testimony_preparation_view') for e in c.s['events'] if e['kind']=='accepted_action' and e['data']['action']=='interview_client'])
        if c.s['verdict']:
            verdict={k:('not_guilty' if v in {'court_acquittal','dismissed_for_delay'} else v) for k,v in c.s['verdict'].items()}
            votes=[dict(juror=int(role.rsplit('_',1)[1]),**{count:value['decision'] for count,value in row.items()},reason='; '.join(value['reason'] for value in row.values())) for role,row in sorted(c.s['votes'].items())]
            s['flags'].update(verdict_done=True,verdict=verdict,jury_votes=votes,degree_results=copy.deepcopy(c.s['degree_results']),firearm_results=copy.deepcopy(c.s['firearm_results']),special_results=copy.deepcopy(c.s['special_results']))
            if all(v=='court_acquittal' for v in c.s['verdict'].values()):s['flags']['termination_reason']='judgment_of_acquittal'
            # These are actual captured service views. Provider request objects
            # are retained separately and fixtures are explicitly distinguished.
            inputs=[]
            for role in sorted(set(self.juror_views)|{r for rows in c.s['receipts'].values() for r in rows}):
                view=self.juror_views.get(role)
                inputs.append(dict(juror=int(role.rsplit('_',1)[1]),context=view,
                    received_arguments=[copy.deepcopy(x) for rows in c.s['receipts'].values() for x in rows.get(role,[])],phase_views=copy.deepcopy(self.juror_phase_views.get(role,{})),provider_requests=[r for r in self.model_requests if r['role']==role],vote=copy.deepcopy(c.s['votes'].get(role))))
            record=dict(protocol='jury-record-1.0',status='offline_placeholder' if self.mock else 'complete',mock=self.mock,
                source='Captured actual role-bound service views; provider request objects are included when a backend was used.',juror_inputs=inputs,
                admitted_evidence=c.jury_evidence(),arguments=c.jury_arguments(),instructions=copy.deepcopy(c.s['instructions']),votes=copy.deepcopy(c.s['votes']),special_votes=copy.deepcopy(c.s['special_votes']))
            record['injected_backend_fixture']=bool(s['flags'].get('injected_backend_fixture'))
            if record['injected_backend_fixture']:
                record.update(status='offline_placeholder',source='Captured bounded injected-backend requests; no actual-provider assessment was performed.')
            (self.run/'jury_record.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        s['case_extension']=dict(case_id='CA-PILOT-022',court_state=copy.deepcopy(c.s),event_cursor=self.event_cursor,event_map=self.event_map,
            juror_views=self.juror_views,juror_phase_views=self.juror_phase_views,model_requests=self.model_requests,artifact_versions=self.artifact_versions,
            policy_state=dict(documents=self.trial.documents,laws=self.trial.laws,response_history=getattr(self.trial,'response_history',[]),rejections=getattr(self.trial,'rejections',[])))

    def step(self):
        if self.trial is None:self.configure_profile(self.profile)
        stage=self.court.stage['stage_id']
        from .guards import CourtStopped
        try:self.trial.stage_step()
        except CourtStopped:pass
        self.export_events();self.synchronize(stage)
        return 'running'

    def assert_complete(self):
        result=self.world.execution_completion(self.state.d,self.journal.entries)
        if not result['complete']:raise RuntimeError('native_execution_incomplete:'+json.dumps(result))
