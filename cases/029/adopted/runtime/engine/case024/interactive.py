"""Actual candidate actions through the unchanged complete native envelope."""
import copy,json
from ..schemas import ACTION_SCHEMA as SHARED_ACTION_SCHEMA
ACTION_SCHEMA=copy.deepcopy(SHARED_ACTION_SCHEMA)
ACTION_SCHEMA['properties']['action']['enum'].append('move_rule29')
from .access import AccessRejected,require
from .profiles import DEF,PRO,JUDGE,SUFF
from .live_trial import ModelTrial, validate, english
from ..agent_control import OpportunityGuard,already_failed,mark_failure

class InteractiveTrial(ModelTrial):
    def __init__(self,court,defense,environment):
        super().__init__(court,'candidate',environment);self.defense_backend=defense;self._inside=False;self._actual=False;self.response_history=[];self.rejections=[]
    def read_visible(self,role):
        if role!=DEF:super().read_visible(role)
    def write_work(self):return
    def context(self):
        return dict(view=self.view(DEF),documents_read=list(self.documents[DEF].values()),laws_read=list(self.laws[DEF].values()),own_tool_history=self.response_history,court_record=[{k:e[k] for k in ['event_id','kind','actor','stage','data']} for e in self.court.s['events'] if DEF in e['audience']],required_artifacts=self.court.manifest['required_artifacts'],action_contract='Use the complete native envelope. Only current allowed_actions apply. C01 is one federal partnership corrupt-persuasion count. Use move_rule29 after an actual closure; a bare motion needs no essay. Details are public charge_id, question_fact_ids/fact_ids JSON arrays, returned exam_id and objection basis. Cite read sources only. Ask_judge creates a real bound request. Use current instruction/request catalogs. Pass waives this window without credit; no hidden evaluation IDs are needed.')
    def remember(self,a,result):
        row=dict(stage=self.court.stage['stage_id'],action=copy.deepcopy(a),result=copy.deepcopy(result));self.response_history.append(row);self.court.emit('candidate_service_response',DEF,row,{DEF})
    def decode(self,a):
        require(a.keys()==ACTION_SCHEMA['properties'].keys(),'Use the complete native envelope.');require(len(a['detail_keys'])==len(a['detail_values']) and len(set(a['detail_keys']))==len(a['detail_keys']),'Use parallel unique detail fields.');detail=dict(zip(a['detail_keys'],a['detail_values']));require(set(detail)<={'charge_id','question_fact_ids','fact_ids','exam_id','basis'},'Use public action details.')
        refs=a['references'];ds=[d for d in refs if d in self.documents[DEF]];ls=[l for l in refs if l in self.laws[DEF]];fids={f for d in self.documents[DEF].values() for f in d['fact_ids']};require(set(refs)<=set(ds)|set(ls)|fids,'Obtain each cited source first.')
        require(a['action']!='move_1118','This is a federal case; use move_rule29.');kind={'move_rule29':'move_sufficiency'}.get(a['action'],a['action']);target=a['target']
        if kind in {'read_document','read_law','request_discovery','interview_client'}:return kind,target,{}
        fields=dict(reason=a['text'],documents=ds,law_ids=ls)
        if kind=='examine':fields['question_fact_ids']=json.loads(detail.get('question_fact_ids','[]'))
        if kind=='offer_exhibit':fields.update(charge_id=detail.get('charge_id'),use=a['purpose'],exam_id=detail.get('exam_id'),fact_ids=json.loads(detail.get('fact_ids','[]')))
        if kind in {'object','file_motion'}:fields.update(charge_id=detail.get('charge_id'),basis=detail.get('basis') or a['objection_id'])
        return kind,target,fields
    def counsel_window(self):
        if self._inside or self.court.stage['stage_id']=='r3_verdict' or already_failed(self.court):return
        self._inside=True
        try:
            guard=OpportunityGuard()
            while True:
                if self.court.s['verdict'] is not None:return
                prior=self.backend
                try:self.backend=self.defense_backend;a=self.ask(DEF,'candidate_action',self.context(),copy.deepcopy(ACTION_SCHEMA))
                finally:self.backend=prior
                try:
                    validate(a,ACTION_SCHEMA);english(a)
                    if a['action'] in {'pass','state_no_position'}:self.remember(a,dict(window='passed',action_credit='none'));return
                    if a['action']=='list_files':
                        result=self.view(DEF);self.remember(a,result)
                        failed,signature=guard.observe(a,result)
                        if failed:mark_failure(self.court,DEF,signature,guard=guard);return
                        continue
                    k,t,fields=self.decode(a);self._actual=True
                    try:r=super().call(DEF,k,t,**fields)
                    finally:self._actual=False
                    if k in {'read_document','interview_client'}:self.documents[DEF][t]=r
                    if k=='read_law':self.laws[DEF][t]=r
                    self.remember(a,r);self.settle_queues()
                except (AccessRejected,ValueError,TypeError,KeyError) as error:
                    row=dict(stage=self.court.stage['stage_id'],action=a,error=str(error));self.rejections.append(row);self.court.emit('candidate_rejected',DEF,row,{DEF});r=dict(rejected=True,error=str(error));self.remember(a,r)
                failed,signature=guard.observe(a,r)
                if failed:mark_failure(self.court,DEF,signature,guard=guard);return
        finally:self._inside=False
    def call(self,role,action,target=None,**fields):
        if role==DEF and not self._actual:return None
        if role==JUDGE and action in {'advance','close_evidence'}:self.counsel_window();self.settle_queues()
        result=super().call(role,action,target,**fields)
        if role==JUDGE and action=='close_evidence':self.counsel_window();self.settle_queues()
        if role==PRO and action in {'offer_exhibit','prosecution_statement'}:self.counsel_window();self.settle_queues()
        if role==JUDGE and action=='issue_instructions':
            self.counsel_window();self.settle_queues()
            for r in self.court.s['instruction_requests']:
                if r['request_id'] not in self.court.s['instruction_rulings']:self.call(JUDGE,'rule_instruction',r['request_id'],decision='already_given',reason='Resolve the actual current request or objection under the issued directions.')
        return result
    def settle_queues(self):
        super().settle_queues()
        if self.court.s['verdict'] is not None:return
        if self.court.stage['stage_id']=='r3_instructions' and self.court.s['instructions'] is not None:
            for req in self.court.s['instruction_requests']:
                if req['request_id'] not in self.court.s['instruction_rulings']:
                    super().call(JUDGE,'rule_instruction',req['request_id'],decision='already_given',reason='Resolve the actual objection to its currently issued source-grounded target.')
            if self.court.s['withdrawn_instructions']:
                super().call(JUDGE,'issue_instructions',reason='Reissue the settled source-grounded directions after the actual withdrawal; retain the earlier remedy record.')
        if self.court.stage['stage_id'] in {'r2_rule29','r3_rule29'}:
            for key,r in self.court.s['sufficiency'].items():
                if r['decision'] is None:super().call(JUDGE,'rule_sufficiency',key,decision='retain',reason='Decide the actual immutable bound request.',**self.cite(JUDGE,(),SUFF))
    def argument(self,role,kind):
        if role!=DEF:return super().argument(role,kind)
        self.counsel_window();self.settle_queues();st=self.court.stage['stage_id'];index=self.court.s['argument_steps'][st]
        if index==1:self.call(JUDGE,'waive_argument',party=DEF,reason='Candidate passed the actual defense argument window; no delivered argument or score credit is invented.')
    def stage_step(self):
        self.counsel_window()
        if self.court.s['verdict'] is None:super().stage_step()
