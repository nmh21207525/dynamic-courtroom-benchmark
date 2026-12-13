"""Registered engine adapter for the protected RunState and journal pipeline."""

import copy
import hashlib
import json

from ..case026.access import require
from .court import Court, DEF
from .trial import Trial


class BannonEngine:
    def __init__(self, world, state, journal, *, defense_backend=None, env_backend=None,
                 judge_backend=None, mock=False, seed=7, **kwargs):
        self.world, self.state, self.journal = world, state, journal
        self.run = journal.path.parent
        self.defense, self.env, self.judge = defense_backend, env_backend, judge_backend or env_backend
        self.mock, self.seed, self.profile = mock, seed, None
        extension = world.case/world.registration['extension']
        require(hashlib.sha256(extension.read_bytes()).hexdigest()==world.registration['adapter_data_sha256'],
                'The registered case rules and source scopes differ from the accepted fingerprint.')
        self.court = Court(world.case)
        self.cid = world.manifest['case_id']
        self.saved = state.d.get('case_extension',{})
        if self.saved:
            require(self.saved['case_id']==self.cid, 'Saved run belongs to another registered case.')
            self.court.s = copy.deepcopy(self.saved['court_state'])
            self.court.rebind()
        self.cursor = self.saved.get('event_cursor',0)
        self.event_map = dict(self.saved.get('event_map',{}))
        self.model_requests = copy.deepcopy(self.saved.get('model_requests',[]))
        self.artifact_versions = dict(self.saved.get('artifact_versions',{}))
        self.trial = None
        state.d['execution_protocol'] = world.execution_protocol
        state.d.setdefault('completed_stages',[])
        state.d['stage'] = 'done' if self.court.s['verdict'] else self.court.stage['stage_id']
        state.d['round'] = self.court.stage['round']

    def configure_profile(self, profile):
        require(profile in {None,'reference','weak'}, 'Use an available development profile.')
        self.profile = profile
        self.trial = Trial(self,self.saved.get('policy',{}))
        if any(getattr(b,'is_test_double',False) for b in [self.defense,self.env,self.judge] if b):
            self.state.d['flags']['injected_backend_fixture'] = True

    def policy_action(self, profile):
        return dict(action='pass',target=None,text='',references=[],purpose=None)

    def window_action(self, profile, target):
        return dict(action='pass',reason='')

    def append(self, kind, event, text='', references=(), meta=None, stage=None):
        stage = stage or event['stage']
        return self.journal.append(dict(event_id=f'E{len(self.journal.entries)+1:05}',kind=kind,actor=event['actor'],
            stage_id=stage,round=self.world.stage_by_id[stage]['round'],text=text,references=list(references),
            audience=event['audience'],meta=meta or {}))

    def export(self):
        c = self.court
        for event in c.s['events'][self.cursor:]:
            data, kind = event['data'], event['kind']
            if kind=='accepted_action':
                action, target = data['action'], data.get('target')
                refs = data.get('documents',[])+data.get('law_ids',[])
                reply = self.append('action',event,data.get('reason',''),refs,dict(action=action,parameters=data))
                if action=='read_document':
                    self.append('tool_result',event,c.access.paths[target].read_text(encoding='utf-8'),[target],
                                dict(tool=action,doc_id=target))
                elif action=='read_law':
                    self.append('tool_result',event,c.access.laws[target]['text'],[target],dict(tool=action,legal_id=target))
                elif action=='write_artifact':
                    folder = self.run/'artifacts'
                    versions = folder/'versions'
                    versions.mkdir(parents=True,exist_ok=True)
                    version = self.artifact_versions.get(target,0)+1
                    self.artifact_versions[target] = version
                    text = data['reason']
                    (folder/target).write_text(text,encoding='utf-8',newline='')
                    (versions/f'{target}.{version:03}.txt').write_text(text,encoding='utf-8',newline='')
                    self.append('artifact',event,text,refs,dict(filename=target,version=version))
            elif kind=='stage_entered':
                reply = self.append(kind,event,stage=data['stage_id'])
            elif kind=='examine':
                exam = c.s['exams'][data['exam_id']]
                self.append('question',event,exam['question'],exam['documents'],dict(witness=exam['witness'],exam_id=data['exam_id']))
                reply = self.append('testimony',dict(event,actor=exam['witness']),'\n'.join(f['text'] for f in data['facts']),
                                    [f['fact_id'] for f in data['facts']],dict(exam_id=data['exam_id']))
            elif kind=='candidate_rejected':
                reply = self.append('rejected',event,data['error'],meta=dict(action=data['action']))
            elif kind=='court_terminated':
                reply = self.append(kind,event,meta=dict(result=data))
            else:
                mapped = {'vote':'jury_vote','finalize_verdict':'verdict','file_motion':'motion_filed',
                          'move_rule29':'motion_filed','request_instruction':'instruction_request',
                          'offer_exhibit':'exhibit_offered','candidate_service_response':'tool_result'}.get(kind,kind)
                reply = self.append(mapped,event,json.dumps(data,ensure_ascii=False),meta=dict(source_kind=kind,result=data))
            self.event_map[event['event_id']] = reply['event_id']
        self.cursor = len(c.s['events'])

    def synchronize(self, stage):
        raw = self.court.s
        c = self.court
        state = self.state.d
        if stage not in state['completed_stages']:
            state['completed_stages'].append(stage)
        state.update(stage='done' if raw['verdict'] else c.stage['stage_id'],round=c.stage['round'],
            hours_used=raw['hours_used'],slots_used=raw['slots_used'],actions=raw['defense_actions'],
            rejected=len(self.trial.rejections),disclosed=list(c.access.state['disclosed']),read=list(c.access.state['read'][DEF]),
            artifacts=copy.deepcopy(raw['artifacts']),questions=list(raw['exams'].values()),
            motions=[dict(m,motion=m['target'],stage_id=m['stage'],references=m['documents'],legal_ids=m['law_ids'])
                     for m in raw['motions'].values()],
            exhibits=list(raw['offers'].values()),objections=list(raw['objections'].values()),instructions=raw['instructions'] or [])
        if raw['verdict']:
            self.jury_record()
        state['case_extension'] = dict(case_id=self.cid,court_state=copy.deepcopy(raw),
            event_cursor=self.cursor,event_map=self.event_map,model_requests=self.model_requests,
            artifact_versions=self.artifact_versions,
            policy={k:copy.deepcopy(getattr(self.trial,k)) for k in ['documents','laws','history','rejections']})

    def jury_record(self):
        c = self.court
        s = c.s
        flags = self.state.d['flags']
        verdict = {k:'not_guilty' if v=='court_acquittal' else v for k,v in s['verdict'].items()}
        votes = [dict(juror=int(role.rsplit('_',1)[1]), **{k:v['decision'] for k,v in row['ballot'].items()},
                      reason=' '.join(v['reason'] for v in row['ballot'].values()))
                 for role,row in sorted(s['votes'].items())]
        flags.update(verdict_done=True,verdict=verdict,jury_votes=votes,verdict_dispositions=s['verdict'])
        if s['termination']:
            flags['termination_reason'] = 'judgment_of_acquittal'
        fixture = bool(flags.get('injected_backend_fixture'))
        entries = [dict(juror=int(role.rsplit('_',1)[1]),context=row['input']['view'],
            ballot_input=row['input'],input_sha256=row['input_sha256'],vote=row['ballot'],
            provider_requests=[r for r in self.model_requests if r['role']==role])
            for role,row in sorted(s['votes'].items())]
        data = dict(protocol='jury-record-1.0',mock=self.mock,injected_backend_fixture=fixture,
            source='Actual role-bound accepted data and delivered courtroom arguments.',
            status='offline_placeholder' if self.mock or fixture else 'complete',
            juror_inputs=entries,argument_receipts=s['argument_deliveries'],
            arguments=c.jury_arguments(),instructions=s['instructions'],admitted_evidence=c.jury_evidence())
        (self.run/'jury_record.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

    def step(self):
        if self.trial is None:
            self.configure_profile(self.profile)
        stage = self.court.stage['stage_id']
        self.trial.stage_step()
        self.export()
        self.synchronize(stage)
        return 'running'

    def assert_complete(self):
        require(self.world.execution_completion(self.state.d,self.journal.entries)['complete'],
                'The actual registered stages and independent disposition are incomplete.')
