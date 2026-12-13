"""Actual candidate actions through the native action envelope and scoped tools."""
import copy
import json
from ..schemas import ACTION_SCHEMA
from .access import AccessRejected,require
from .court import RULING
from .profiles import DEF,PRO,JUDGE,SUFF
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
            required_artifacts=c.manifest['required_artifacts'],
            action_contract='Use the complete native action envelope. Public detail keys are charge_id, question_fact_ids/fact_ids as JSON arrays, returned exam_id, and basis. Use the current public motion catalog. C01/C02 identify guilt counts; A01/A02 identify separate allegations. move_1118 at an actual closure needs no essay or citation. Use ask_judge for an actual clarification. request_preparation targets C02; acknowledge_preparation targets its actual order ID. Offer use is in purpose. A credibility_scope motion links its actual returned defense exchange and CEO_bias or Barth_retaliation basis. Pass ends this window. Do not supply hidden evaluation issue IDs.')
    def remember(self,a,result):
        row=dict(stage=self.court.stage['stage_id'],action=copy.deepcopy(a),result=copy.deepcopy(result));self.response_history.append(row);self.court.emit('candidate_service_response',DEF,row,{DEF})
    def decode(self,a):
        require(a.keys()==ACTION_SCHEMA['properties'].keys(),'Use the complete native action envelope.')
        require(len(a['detail_keys'])==len(a['detail_values']) and len(set(a['detail_keys']))==len(a['detail_keys']),'Use parallel unique detail fields.')
        detail=dict(zip(a['detail_keys'],a['detail_values']));require(set(detail)<={'charge_id','question_fact_ids','fact_ids','exam_id','basis'},'Use public current-action detail fields.')
        refs=a['references'];docs=[r for r in refs if r in self.documents[DEF]];laws=[r for r in refs if r in self.laws[DEF]]
        facts={f for d in self.documents[DEF].values() for f in d['fact_ids']};require(set(refs)<=set(docs)|set(laws)|facts,'Obtain a cited source before using it.')
        kind={'move_1118':'move_sufficiency','hire_investigator':'investigate'}.get(a['action'],a['action']);target=a['target']
        if kind in {'read_document','read_law','request_discovery','interview_client','investigate'}:return kind,target,{}
        fields=dict(reason=a['text'],documents=docs,law_ids=laws)
        if kind in {'move_sufficiency','opening','closing'}:target=target or detail.get('charge_id')
        if kind=='examine':fields['question_fact_ids']=json.loads(detail.get('question_fact_ids','[]'))
        if kind=='offer_exhibit':fields.update(charge_id=detail.get('charge_id'),use=a['purpose'],exam_id=detail.get('exam_id'),fact_ids=json.loads(detail.get('fact_ids','[]')))
        if kind in {'object','file_motion'}:
            fields.update(charge_id=detail.get('charge_id'),basis=detail.get('basis') or a['objection_id'])
            if 'exam_id' in detail:fields['exam_id']=detail['exam_id']
        return kind,target,fields
    def counsel_window(self):
        if self._inside or self.court.stage['stage_id']=='r4_verdict':return
        self._inside=True
        try:
            schema=copy.deepcopy(ACTION_SCHEMA)
            for key in ['ask_judge','investigate','request_preparation','acknowledge_preparation']:
                if key not in schema['properties']['action']['enum']:schema['properties']['action']['enum'].append(key)
            for _ in range(64):
                if self.court.s['verdict'] is not None:return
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
                    self.remember(a,result);self.settle_queues();self.respond_to_bias()
                except (AccessRejected,ValueError,TypeError,KeyError) as error:
                    row=dict(stage=self.court.stage['stage_id'],action=a,error=str(error));self.rejections.append(row);self.court.emit('candidate_rejected',DEF,row,{DEF});self.remember(a,dict(rejected=True,error=str(error)))
            self.remember(None,dict(window='bounded_without_invented_pass'))
        finally:self._inside=False
    def settle_queues(self):
        super().settle_queues()
        if self.court.s['verdict'] is not None:return
        if self.court.s['withdrawn_instructions']:
            super().call(JUDGE,'issue_instructions',reason='Reissue the settled source-grounded directions after the actual withdrawal; retain the objection and remedy history.')
        if 'rule_motion' in self.court.allowed(JUDGE):
            for key,r in list(self.court.s['motions'].items()):
                if r['decision'] is None and r['target']=='credibility_scope':
                    rule=self.court.motion_rules[r['target']]
                    super().call(JUDGE,'rule_motion',key,decision='grant_limited',reason='Decide the actual current bias exchange and requested purpose before any conditional responsive use.',**self.cite(JUDGE,rule['requires_read'],rule['legal_ids']))
        for key,r in self.court.s['sufficiency'].items():
            if r['decision'] is None:super().call(JUDGE,'rule_sufficiency',key,decision='retain',reason='Timely decide this actual closed-record application under its supplied legal standard.',**self.cite(JUDGE,(),SUFF))
    def call(self,role,action,target=None,**fields):
        if self.court.s['verdict'] is not None:return None
        if role==DEF and not self._actual:return None
        if role==JUDGE and action in {'advance','close_evidence'}:
            self.counsel_window();self.settle_queues()
            if self.court.stage['stage_id'] in RULING:self.dispose()
        result=super().call(role,action,target,**fields)
        if role==JUDGE and action=='close_evidence':self.counsel_window();self.settle_queues()
        if role==PRO and action in {'prosecution_statement','opening','closing'}:self.counsel_window();self.settle_queues()
        return result
    def after_closure(self):self.counsel_window();self.settle_queues()
    def stage_step(self):
        for role in [PRO,JUDGE]:self.read_visible(role)
        self.counsel_window()
        if self.court.s['verdict'] is None:super().stage_step()
