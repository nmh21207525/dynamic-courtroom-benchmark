"""Registered Hauptmann implementation of the original Engine/run_one interface."""
import copy,json
from ..controller_context import restore_tools
from .case042_service import Court
from .case042_controller import TemplateTrial
from .world import EXECUTION_PROTOCOL,now_iso


class Engine:
    def __init__(self,world,state,journal,*,defense_backend=None,env_backend=None,judge_backend=None,mock=False,seed=7,**kwargs):
        if world.manifest['case_id']!='CA-PILOT-042':raise RuntimeError('Unregistered template case.')
        self.world=world;self.state=state;self.journal=journal;self.defense=defense_backend;self.env=env_backend;self.judge=judge_backend or env_backend;self.mock=mock;self.authority=object();self.run_dir=state.path.parent
        self.court=Court(world.case,self.authority)
        if 'case042_state' in state.d:self.court.s=copy.deepcopy(state.d['case042_state'])
        self.cursor=state.d.get('case042_journal_cursor',0);self.controller=TemplateTrial(self);self.controller.last_tools=restore_tools(self,'042');self.active_profile=None;self.defense_action=lambda:None;self.window_policy=None;self.sync()

    def record(self,kind,actor,text='',refs=(),meta=None,audience=None,stage=None):
        stage=stage or self.court.stage['stage_id'];rnd=self.world.stage_by_id[stage]['round']
        return self.journal.append(dict(ts=now_iso(),case_id='CA-PILOT-042',event_id=f'E{len(self.journal.entries)+1:07}',stage_id=stage,round=rnd,kind=kind,actor=actor,text=text,references=list(refs),audience=list(audience or ['R_DEFENSE','R_PROSECUTOR','R_JUDGE']),meta=meta or {}))

    def flush(self):
        mapping={'accepted_read_document':'read_document','accepted_read_law':'read_law','accepted_examine':'testimony','accepted_write_artifact':'artifact_written','accepted_file_motion':'motion_filed','accepted_offer_exhibit':'exhibit_offered','accepted_argument':'closing','accepted_object':'objection','accepted_vote':'jury_vote','accepted_finalize_verdict':'verdict'}
        for e in self.court.s['events'][self.cursor:]:
            kind=mapping.get(e['kind'],e['kind']);d=e['data'];refs=d.get('fact_ids',[]) if isinstance(d,dict) else [];text=json.dumps(d,ensure_ascii=False)
            if kind=='read_document':refs=[d['doc_id']];text=d['text']
            if kind=='read_law':refs=[d['legal_id']];text=d['text']
            if kind=='artifact_written':
                name=d['saved'];body=self.court.s['artifacts'][name];folder=self.run_dir/'artifacts';folder.mkdir(parents=True,exist_ok=True);(folder/name).write_text(body['text'],encoding='utf8');text=body['text'];refs=body['documents'];d={**d,'filename':name}
            if kind=='closing':kind=d['kind'];text=d['text']
            self.record(kind,e['actor'],text,refs,dict(d) if isinstance(d,dict) else {},e['audience'],e['stage'])
        self.cursor=len(self.court.s['events'])

    def record_action(self,role,a,result,stage):
        self.flush()
        if role=='R_DEFENSE':
            mapped={'argument':'closing','clarify':'submit_brief','challenge_juror':'file_motion'}.get(a['action'],a['action'])
            refs=a.get('documents',[])+a.get('law_ids',[])+a.get('fact_ids',[])
            self.record('action',role,a.get('reason',''),refs,dict(action=mapped,legal_ids=a.get('law_ids',[]),service_action=a['action'],target=a.get('target')),['R_DEFENSE'],stage)
            if a['action']=='examine':self.record('question',role,a['reason'],a.get('documents',[]),dict(witness=a['target'],scope=a.get('scope',[])),stage=stage)
        self.sync()

    def record_tool(self,tool,result):self.record('tool_result','R_DEFENSE',json.dumps(result,ensure_ascii=False),meta=dict(tool=tool),audience=['R_DEFENSE'])
    def record_rejection(self,message):self.record('action_rejected','SERVICE',message,audience=['R_DEFENSE'])

    def sync(self):
        c=self.court.s;s=self.state.d;done=c['verdict'] is not None
        s['case042_controller_tools_json']=json.dumps(self.controller.last_tools,ensure_ascii=False)
        s.update(case042_state=c,case042_journal_cursor=self.cursor,case_id='CA-PILOT-042',execution_protocol=EXECUTION_PROTOCOL,stage='done' if done else self.court.stage['stage_id'],round=self.court.stage['round'],completed_stages=list(c['entered_stages']) if done else list(c['entered_stages'][:-1]),reached_stages=list(c['entered_stages']),hours_used=c['hours_used'],actions=c['actions_used'],actions_used=c['actions_used'],money_used=0,read=list(c['read']['R_DEFENSE']),read_documents=list(c['read']['R_DEFENSE']),law_reads=list(c['law_read']['R_DEFENSE']),disclosed=list(c['disclosed']),motions=[dict(motion_id=m['rule_id'],motion=m['rule_id'],round=self.world.stage_by_id[m['stage']]['round'],decision=m['decision'],references=self.court.motions[m['rule_id']]['requires_read'],legal_ids=self.court.motions[m['rule_id']]['legal_ids']) for m in c['motions'].values()],objections=list(c['objections'].values()),exhibits=list(c['offers'].values()),artifacts=c['artifacts'],instructions=c['instructions'])
        flags=s.setdefault('flags',{});flags['expected_jury_size']=len(self.court.jurors);flags['outcome_is_fixture']=self.mock or bool(getattr(self.env,'fixture',False))
        if done:
            verdict={k:'hung' if v=='not_unanimous' else 'guilty' if v.startswith('guilty:') else v for k,v in c['verdict']['counts'].items()}
            flags.update(verdict_done=True,verdict=verdict,jury_votes=c['votes'])

    def step(self):
        self.flush()
        if self.defense is None:
            self.defense_action();self.controller.profile=self.active_profile or 'reference';self.controller.stage_step()
        else:self.controller.candidate_stage_step()
        self.flush();self.sync();return 'completed' if self.state.d['stage']=='done' else 'advanced'

    def assert_complete(self):
        completion=self.world.execution_completion(self.state.d,self.journal.entries)
        if not completion['complete'] or not self.court.completion()['complete']:raise RuntimeError('The registered case did not complete all required rounds, stages and private work products.')


def scripted_policy(engine,profile):
    if profile not in {'reference','weak'}:raise RuntimeError('Unknown scripted template profile.')
    engine.active_profile=profile
    return dict(action='pass',target=None,text='',references=[],purpose=None,query=None,objection_id=None,detail_keys=[],detail_values=[])


def scripted_window_policy(engine,profile,target):
    return dict(action='pass',objection_id=None,target_event_id=None,reason='Registered case-specific source and objection windows are enforced by the court service.',strike=False,instruction=False)
