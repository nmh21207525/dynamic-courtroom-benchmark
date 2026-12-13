"""Actual candidate actions through the unchanged native action envelope."""
import copy,json
from ..schemas import ACTION_SCHEMA
from .access import AccessRejected,require
from .profiles import DEF,PRO,JUDGE
from .live_trial import ModelTrial
from ..agent_control import OpportunityGuard,already_failed,mark_failure
from .prompt_encoding import encode_context

class InteractiveTrial(ModelTrial):
    def __init__(self,court,defense,environment):
        super().__init__(court,'candidate',environment);self.defense_backend=defense;self._inside=False;self._actual=False;self.response_history=[];self.rejections=[]
    def read_visible(self,role):
        if role!=DEF:super().read_visible(role)
    def products(self):return
    def context(self):
        view=self.view(DEF);view.pop('events',None);view['allowed_actions']=['move_1118' if k=='move_sufficiency' else k for k in view['allowed_actions']];known={f for d in self.documents[DEF].values() for f in d['fact_ids']};facts={f:self.court.access.fact_view(f) for f in sorted(known)};limits={}
        def project(v):
            if isinstance(v,list):return [project(x) for x in v]
            if not isinstance(v,dict):return v
            fid=v.get('fact_id');base=facts.get(fid,{})
            out={k:project(x) for k,x in v.items() if not (fid in known and k!='fact_id' and k in base and x==base[k])}
            if fid in known and 'text' in v:out['source_unit_reference']=fid
            if isinstance(out.get('limitation'),str):
                text=out.pop('limitation');key=next((k for k,x in limits.items() if x==text),None) or 'LIMIT-'+str(len(limits)+1);limits[key]=text;out['delivery_limit_reference']=key
            if v.get('action')=='write_artifact' and 'reason' in out:out['reason']='Current own artifact body is supplied in current_own_artifacts; original versions remain in the audit journal.'
            return out
        history=[]
        for row in self.response_history:
            entry=copy.deepcopy(row);action=entry.get('action')
            if action and action['action'] in {'read_document','read_law','interview_client','investigate'}:entry['result']=dict(result_reference=action['target'],text_storage='The complete actually read return is supplied in documents_read or laws_read.')
            history.append(project(entry))
        record=[project({k:e[k] for k in ['event_id','kind','actor','stage','data']}) for e in self.court.s['events'] if DEF in e['audience'] and e['kind']!='candidate_service_response' and not(e['kind']=='accepted_action' and e['actor']==DEF)]
        context=dict(view=view,documents_read=list(self.documents[DEF].values()),laws_read=list(self.laws[DEF].values()),source_fact_catalog=facts,delivery_limits_catalog=limits,own_tool_history=history,court_record=record,current_own_artifacts=copy.deepcopy(self.court.s['artifacts']),required_artifacts=self.court.manifest['required_artifacts'],projection_notice='This ordered role-authorized projection replaces duplicate read fact bodies/qualifications with source_fact_catalog references and duplicate limits with delivery_limits_catalog references. Complete actually read returns remain in documents_read/laws_read. Own actions and their results appear once in own_tool_history. Unread heard testimony, questions, returned IDs, purposes, current orders and closure membership are retained. Exact original events and artifact versions remain in the trusted audit journal.',action_contract='Use the complete native envelope, current allowed_actions and public catalogs. Details are charge_id, question_fact_ids/fact_ids JSON arrays, returned exam_id and objection basis. Read sources before citing. Offer use is in purpose. C01 is historical felony murder; C02 attempted robbery; C03 commercial burglary. A01 is one individualized special circumstance distinct from ordinary guilt. A02-A04 are same-count gang allegations, and A05-A07 require actual statutory submission and same-count predicates. Current source and deferred-phase orders control. Use move_1118 only after an actual closure; a timely bare motion needs no essay. Ask_judge creates a bound request. In a later allegation response, count ballots and evidence are closed; object to an actual current opposing argument. An issued-direction objection seeks retain/withdraw reconsideration, distinct from an initial instruction request. Pass ends this opportunity without invented action or credit.')
        return encode_context(context)
    def remember(self,a,r):
        row=dict(stage=self.court.stage['stage_id'],action=copy.deepcopy(a),result=copy.deepcopy(r));self.response_history.append(row);self.court.emit('candidate_service_response',DEF,row,{DEF})
    def decode(self,a):
        require(a.keys()==ACTION_SCHEMA['properties'].keys(),'Use the complete native envelope.');require(len(a['detail_keys'])==len(a['detail_values']) and len(set(a['detail_keys']))==len(a['detail_keys']),'Use unique parallel public detail fields.')
        detail=dict(zip(a['detail_keys'],a['detail_values']));require(set(detail)<={'charge_id','question_fact_ids','fact_ids','exam_id','basis'},'Use public action fields.')
        refs=a['references'];ds=[d for d in refs if d in self.documents[DEF]];ls=[l for l in refs if l in self.laws[DEF]];fids={f for d in self.documents[DEF].values() for f in d['fact_ids']};require(set(refs)<=set(ds)|set(ls)|fids,'Obtain each cited source first.')
        kind={'move_1118':'move_sufficiency'}.get(a['action'],a['action']);target=a['target'];fields=dict(reason=a['text'],documents=ds,law_ids=ls)
        if kind in {'read_document','read_law','request_discovery','interview_client','investigate'}:return kind,target,{}
        if kind=='examine':fields['question_fact_ids']=json.loads(detail.get('question_fact_ids','[]'))
        if kind=='offer_exhibit':fields.update(charge_id=detail.get('charge_id'),use=a['purpose'],exam_id=detail.get('exam_id'),fact_ids=json.loads(detail.get('fact_ids','[]')))
        if kind in {'object','file_motion'}:fields.update(charge_id=detail.get('charge_id'),basis=detail.get('basis') or a['objection_id'])
        return kind,target,fields
    def counsel_window(self):
        if self._inside or already_failed(self.court) or self.court.s['verdict'] is not None or self.court.stage['stage_id']=='r4_verdict' and (self.court.s['jury_phase']!='allegations' or self.court.s['allegation_arguments_closed']):return
        self._inside=True
        try:
            guard=OpportunityGuard()
            while True:
                if self.court.s['verdict'] is not None:return
                prior=self.backend
                try:self.backend=self.defense_backend;a=self.ask(DEF,'candidate_action',self.context(),copy.deepcopy(ACTION_SCHEMA))
                finally:self.backend=prior
                if a['action'] in {'pass','state_no_position'}:self.remember(a,dict(window='passed',action_credit='none'));return
                if a['action']=='list_files':
                    result=self.view(DEF);self.remember(a,result)
                    failed,signature=guard.observe(a,result)
                    if failed:mark_failure(self.court,DEF,signature);return
                    continue
                try:
                    k,t,fields=self.decode(a);self._actual=True
                    try:r=super().call(DEF,k,t,**fields)
                    finally:self._actual=False
                    self.remember(a,r);self.settle_queues()
                except (AccessRejected,ValueError,TypeError,KeyError) as e:
                    row=dict(stage=self.court.stage['stage_id'],action=a,error=str(e));self.rejections.append(row);self.court.emit('candidate_rejected',DEF,row,{DEF});r=dict(rejected=True,error=str(e));self.remember(a,r)
                failed,signature=guard.observe(a,r)
                if failed:mark_failure(self.court,DEF,signature);return
        finally:self._inside=False
    def defense_window(self,tag):self.counsel_window()
    def call(self,role,action,target=None,**fields):
        if role==DEF and not self._actual:return None
        if role==JUDGE and action in {'advance','close_evidence','close_opening','close_argument_turn','close_allegation_arguments'}:self.counsel_window();self.settle_queues()
        r=super().call(role,action,target,**fields)
        if role==JUDGE and action=='close_evidence':self.counsel_window();self.settle_queues()
        if role==PRO and action in {'offer_exhibit','prosecution_statement','opening','closing'}:self.counsel_window();self.settle_queues()
        if role==JUDGE and action in {'issue_instructions','open_allegation_phase'}:self.counsel_window();self.settle_queues()
        return r
    def argument(self,role,kind):
        if role==DEF:
            self.counsel_window();self.settle_queues();self.deliver();self.call(JUDGE,'close_argument_turn',reason='End the actual candidate argument opportunity; no passed action or delivery credit is invented.');return
        return super().argument(role,kind)
    def stage_step(self):self.counsel_window();super().stage_step()
