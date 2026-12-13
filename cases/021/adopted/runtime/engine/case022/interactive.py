"""Autonomous counsel uses native fields; no fixture writes its defense acts."""
import copy,json
from ..schemas import ACTION_SCHEMA
from .live_trial import ModelTrial
from .access import AccessRejected,require
from .court import RULING,CLOSE

class InteractiveTrial(ModelTrial):
    def __init__(self,court,defense,environment):
        super().__init__(court,'candidate',environment);self.defense_backend=defense;self._inside=False;self._actual=False;self.response_history=[];self.rejections=[]
    def read_visible(self,role):
        if role!='R_DEFENSE':super().read_visible(role)
    def write_work(self):return
    def context(self):
        return dict(view=self.view('R_DEFENSE'),documents_read=list(self.documents['R_DEFENSE'].values()),laws_read=list(self.laws['R_DEFENSE'].values()),own_tool_history=self.response_history,
          court_record=[{k:e[k] for k in ['event_id','kind','actor','stage','data']} for e in self.court.s['events'] if 'R_DEFENSE' in e['audience']],
          required_artifacts=self.court.manifest['required_artifacts'],action_contract='Use the native action envelope. Detail keys may contain public charge_id, question_fact_ids/fact_ids as JSON arrays, returned exam_id or public objection basis. move_1118 needs no essay/citation. Choose your own reads, source questions, motions, artifacts, opening, closing and clarification. Pass ends this window. Hidden issue IDs are never required. In special_argument after the public count closure, use closing with an eligible_special_id, object to an actual opposing target, or ask_judge before the separate special ballots. No individual juror ballot is public.')
    def remember(self,a,result):
        row=dict(stage=self.court.stage['stage_id'],action=copy.deepcopy(a),result=copy.deepcopy(result));self.response_history.append(row);self.court.emit('candidate_service_response','R_DEFENSE',row,{'R_DEFENSE'})
    def decode(self,a):
        require(isinstance(a,dict) and a.keys()==ACTION_SCHEMA['properties'].keys(),'Use the complete native action envelope.')
        require(len(a['detail_keys'])==len(a['detail_values']) and len(a['detail_keys'])==len(set(a['detail_keys'])),'Use parallel unique detail keys.');detail=dict(zip(a['detail_keys'],a['detail_values']))
        require(set(detail)<={'charge_id','question_fact_ids','fact_ids','exam_id','basis'},'Use only public case details.')
        refs=a['references'];docs=[r for r in refs if r in self.documents['R_DEFENSE']];laws=[r for r in refs if r in self.laws['R_DEFENSE']];facts={f for d in self.documents['R_DEFENSE'].values() for f in d['fact_ids']}
        require(set(refs)<=set(docs)|set(laws)|facts,'A cited reference has not been obtained.')
        kind={'move_1118':'move_sufficiency'}.get(a['action'],a['action']);target=a['target'];fields=dict(reason=a['text'],documents=docs,law_ids=laws)
        if kind in {'read_document','read_law','request_discovery','interview_client'}:return kind,target,{}
        if kind in {'move_sufficiency','opening','closing'}:target=target or detail.get('charge_id')
        if kind=='examine':fields['question_fact_ids']=json.loads(detail.get('question_fact_ids','[]')) or [f for d in docs if self.documents['R_DEFENSE'][d]['reader_role_id']==target for f in self.documents['R_DEFENSE'][d]['fact_ids']]
        if kind=='offer_exhibit':fields.update(charge_id=detail.get('charge_id'),use=a['purpose'],exam_id=detail.get('exam_id'),fact_ids=json.loads(detail.get('fact_ids','[]')))
        if kind=='object':fields.update(charge_id=detail.get('charge_id'),basis=detail.get('basis') or a['objection_id'])
        return kind,target,fields
    def counsel_window(self):
        if self._inside or (self.court.stage['stage_id']=='r3_verdict' and self.court.s['jury_phase']!='special_argument'):return
        self._inside=True
        try:
            schema=copy.deepcopy(ACTION_SCHEMA);schema['properties']['action']['enum'].append('ask_judge')
            for _ in range(64):
                old=self.backend
                try:self.backend=self.defense_backend;a=self.ask('R_DEFENSE','candidate_action',self.context(),schema)
                finally:self.backend=old
                if a['action']=='pass':self.remember(a,dict(window='passed'));return
                if a['action']=='list_files':self.remember(a,self.view('R_DEFENSE'));continue
                try:
                    kind,target,fields=self.decode(a);self._actual=True
                    try:result=super().call('R_DEFENSE',kind,target,**fields)
                    finally:self._actual=False
                    if kind in {'read_document','interview_client'}:self.documents['R_DEFENSE'][target]=result
                    if kind=='read_law':self.laws['R_DEFENSE'][target]=result
                    self.remember(a,result);self.settle_queues()
                except (AccessRejected,ValueError,TypeError,KeyError) as error:
                    row=dict(stage=self.court.stage['stage_id'],action=a,error=str(error));self.rejections.append(row);self.court.emit('candidate_rejected','R_DEFENSE',row,{'R_DEFENSE'});self.remember(a,dict(rejected=True,error=str(error)))
            self.remember(None,dict(window='bounded_without_invented_pass'))
        finally:self._inside=False
    def settle_queues(self):
        c=self.court;allowed=c.allowed('R_JUDGE')
        for key,r in list(c.s['clarifications'].items()):
            if r['answer'] is None and 'answer_clarification' in allowed:super().call('R_JUDGE','answer_clarification',key,reason='Answer the actual pending procedural question.')
        for key,r in list(c.s['objections'].items()):
            if r['status']=='pending' and 'rule_objection' in allowed:super().call('R_JUDGE','rule_objection',key,decision='overruled',reason='Review the actual opposing target and objection.',documents=[],law_ids=[])
        for r in c.s['arguments']:
            if r['stage']==c.stage['stage_id'] and r['decision'] is None and 'rule_argument' in allowed:super().call('R_JUDGE','rule_argument',r['argument_id'],decision='deliver',reason='Review the actual submitted version and any sustained objection.',documents=[],law_ids=[])
        for key,r in list(c.s['sufficiency'].items()):
            if r['decision'] is None and 'rule_sufficiency' in allowed:super().call('R_JUDGE','rule_sufficiency',key,decision='reserved',reason='Reserve this actual application with its own immutable record.',**self.cite('R_JUDGE',[],['L_PEN_1118_1','L_SUFFICIENCY_CLOSURE']))
        if hasattr(c,'recipient_dispatch'):c.recipient_dispatch()

    def call(self,role,action,target=None,**fields):
        if role=='R_DEFENSE' and not self._actual:return None
        if role=='R_JUDGE' and action in {'advance','close_evidence','open_special_findings'}:
            self.counsel_window();self.settle_queues()
            if self.court.stage['stage_id'] in RULING|{'r3_instructions'}:self.dispose()
        result=super().call(role,action,target,**fields)
        # Every pending source offer remains open through the inquiry-end
        # window before a ruling. Opposing assertions get immediate windows.
        if role=='R_PROSECUTOR' and action=='prosecution_statement':self.counsel_window();self.settle_queues()
        return result
    def stage_step(self):
        for r in ['R_PROSECUTOR','R_JUDGE']:self.read_visible(r)
        self.counsel_window();super().stage_step()
