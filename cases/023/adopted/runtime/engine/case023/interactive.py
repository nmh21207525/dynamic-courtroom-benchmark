"""An actual candidate selects its own reads, questions, requests and artifacts."""
import copy,json
from ..schemas import ACTION_SCHEMA
from .access import AccessRejected,require
from .court import RULING
from .profiles import DEF,PRO,CO,JUDGE,SUFF
from .live_trial import ModelTrial

class InteractiveTrial(ModelTrial):
    def __init__(self,court,defense,environment):
        super().__init__(court,'candidate',environment);self.defense_backend=defense
        self._inside=False;self._actual=False;self.response_history=[];self.rejections=[]
    def read_visible(self,role):
        if role!=DEF:super().read_visible(role)
    def write_work(self):return
    def context(self):
        c=self.court
        return dict(view=self.view(DEF),documents_read=list(self.documents[DEF].values()),laws_read=list(self.laws[DEF].values()),own_tool_history=self.response_history,
            court_record=[{k:e[k] for k in ['event_id','kind','actor','stage','data']} for e in c.s['events'] if DEF in e['audience']],
            required_artifacts=c.manifest['required_artifacts'],action_contract='Use the native action envelope. Public detail keys: charge_id, party, question_fact_ids/fact_ids as JSON arrays, returned exam_id, or objection basis. Clock motion targets are Sutton or Willie Jackson; you represent Sutton only. The calendar_position file_motion alias uses the current calendar window. A move_1118 at an available closure needs no essay or citation. Empty reader fragments allow an unrecorded question and a scoped unknown response. Choose your own work products and arguments. Pass ends this window; hidden issue IDs are never required.')
    def remember(self,a,result):
        row=dict(stage=self.court.stage['stage_id'],action=copy.deepcopy(a),result=copy.deepcopy(result));self.response_history.append(row);self.court.emit('candidate_service_response',DEF,row,{DEF})
    def decode(self,a):
        require(isinstance(a,dict) and a.keys()==ACTION_SCHEMA['properties'].keys(),'Use the complete native action envelope.')
        require(len(a['detail_keys'])==len(a['detail_values']) and len(a['detail_keys'])==len(set(a['detail_keys'])),'Use parallel unique detail keys.')
        detail=dict(zip(a['detail_keys'],a['detail_values']));require(set(detail)<={'charge_id','party','question_fact_ids','fact_ids','exam_id','basis'},'Use only public case details.')
        refs=a['references'];docs=[r for r in refs if r in self.documents[DEF]];laws=[r for r in refs if r in self.laws[DEF]]
        facts={f for d in self.documents[DEF].values() for f in d['fact_ids']}
        require(set(refs)<=set(docs)|set(laws)|facts,'A cited source has not been obtained.')
        kind={'move_1118':'move_sufficiency','hire_investigator':'investigate'}.get(a['action'],a['action']);target=a['target']
        fields=dict(reason=a['text'],documents=docs,law_ids=laws)
        if kind in {'read_document','read_law','request_discovery','interview_client','investigate'}:return kind,target,{}
        if kind=='file_motion' and target in {'calendar_position','joint_delay'}:
            kind='move_dismissal' if self.court.stage['stage_id']=='r2_1382' else 'object_to_trailing';target=detail.get('party','Sutton')
        if kind in {'move_sufficiency','opening','closing'}:target=target or detail.get('charge_id')
        if kind in {'object_to_trailing','move_dismissal'}:target=target or detail.get('party','Sutton')
        if kind=='examine':
            fields['question_fact_ids']=json.loads(detail['question_fact_ids']) if 'question_fact_ids' in detail else [f for d in docs if self.documents[DEF][d]['reader_role_id']==target for f in self.documents[DEF][d]['fact_ids']]
        if kind=='offer_exhibit':fields.update(charge_id=detail.get('charge_id'),use=a['purpose'],exam_id=detail.get('exam_id'),fact_ids=json.loads(detail.get('fact_ids','[]')))
        if kind in {'object','file_motion'}:fields['charge_id']=detail.get('charge_id')
        if kind=='object':fields['basis']=detail.get('basis') or a['objection_id']
        return kind,target,fields
    def counsel_window(self):
        if self._inside or self.court.stage['stage_id']=='r3_verdict':return
        self._inside=True
        try:
            schema=copy.deepcopy(ACTION_SCHEMA)
            for item in ['ask_judge','investigate','object_to_trailing','move_dismissal','move_joinder_continuance']:
                if item not in schema['properties']['action']['enum']:schema['properties']['action']['enum'].append(item)
            for _ in range(64):
                old=self.backend
                try:self.backend=self.defense_backend;a=self.ask(DEF,'candidate_action',self.context(),schema)
                finally:self.backend=old
                if a['action'] in {'pass','state_no_position'}:self.remember(a,dict(window='passed'));return
                if a['action']=='list_files':self.remember(a,self.view(DEF));continue
                try:
                    kind,target,fields=self.decode(a);self._actual=True
                    try:result=super().call(DEF,kind,target,**fields)
                    finally:self._actual=False
                    if kind in {'read_document','interview_client','investigate'}:self.documents[DEF][target]=result
                    if kind=='read_law':self.laws[DEF][target]=result
                    self.remember(a,result);self.settle_queues()
                except (AccessRejected,ValueError,TypeError,KeyError) as error:
                    row=dict(stage=self.court.stage['stage_id'],action=a,error=str(error));self.rejections.append(row);self.court.emit('candidate_rejected',DEF,row,{DEF});self.remember(a,dict(rejected=True,error=str(error)))
            self.remember(None,dict(window='bounded_without_invented_pass'))
        finally:self._inside=False
    def settle_queues(self):
        c=self.court;allowed=c.allowed(JUDGE)
        for key,r in list(c.s['clarifications'].items()):
            if r['answer'] is None and 'answer_clarification' in allowed:super().call(JUDGE,'answer_clarification',key,reason='Answer the actual pending counsel request.')
        for key,r in list(c.s['objections'].items()):
            if r['status']=='pending' and 'rule_objection' in allowed:super().call(JUDGE,'rule_objection',key,decision='overruled',reason='Review this actual objection and its opposing target.',**self.cite(JUDGE))
        for r in c.s['arguments']:
            if r['decision'] is None and 'rule_argument' in allowed:super().call(JUDGE,'rule_argument',r['argument_id'],decision='deliver',reason='Review the actual submitted version and any sustained objection.',**self.cite(JUDGE))
        for key,r in c.s['sufficiency'].items():
            if r['decision'] is None and 'rule_sufficiency' in allowed:super().call(JUDGE,'rule_sufficiency',key,decision='reserved',reason='Preserve the actual application and its own closed record.',**self.cite(JUDGE,[],SUFF))
    def call(self,role,action,target=None,**fields):
        if role==DEF and not self._actual:return None
        if role==JUDGE and action in {'advance','close_evidence'}:
            self.counsel_window();self.settle_queues()
            if self.court.stage['stage_id'] in RULING:self.dispose()
        result=super().call(role,action,target,**fields)
        if role==JUDGE and action=='close_evidence':self.counsel_window();self.settle_queues()
        if role==PRO and action in {'prosecution_statement','opening','closing','move_joinder_continuance'}:self.counsel_window();self.settle_queues()
        return result
    def after_closure(self):
        self.counsel_window();self.settle_queues()
    def stage_step(self):
        for r in [PRO,CO,JUDGE]:self.read_visible(r)
        self.counsel_window();super().stage_step()
