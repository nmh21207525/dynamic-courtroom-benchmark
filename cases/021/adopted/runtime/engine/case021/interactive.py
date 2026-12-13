"""Autonomous counsel using the native action envelope and scoped service API."""
import copy
import json
from ..schemas import ACTION_SCHEMA
from .live_trial import ModelTrial
from .access import AccessRejected,require


class InteractiveTrial(ModelTrial):
    def __init__(self,court,defense,environment):
        super().__init__(court,'candidate',environment)
        self.defense_backend=defense;self._inside=False;self._actual_candidate=False
        self.rejections=[];self.response_history=[]

    def remember(self, action=None, result=None, notice=None):
        row=dict(stage=self.court.stage['stage_id'])
        if action is not None:row.update(action=copy.deepcopy(action),result=copy.deepcopy(result))
        if notice:row['system_notice']=notice
        self.response_history.append(row)
        self.court.emit('candidate_service_response','R_DEFENSE',row,{'R_DEFENSE'})

    def read_visible(self,role):
        if role!='R_DEFENSE':super().read_visible(role)

    def write_work(self):
        # Real candidates create their own work products. The phase coordinator
        # never attributes its reference/weak fixture writing to a candidate.
        return

    def cite(self,role,documents=(),laws=()):
        if role=='R_DEFENSE' and not self._actual_candidate:return dict(documents=[],law_ids=[])
        return super().cite(role,documents,laws)

    def context(self):
        c=self.court
        return dict(view=c.view(self.sessions['R_DEFENSE']),documents_read=list(self.documents['R_DEFENSE'].values()),laws_read=list(self.laws['R_DEFENSE'].values()),
            court_record=[{k:e[k] for k in ['event_id','kind','actor','stage','data']} for e in c.s['events'] if 'R_DEFENSE' in e['audience']],
            own_tool_history=self.response_history,required_artifacts=list(c.manifest['required_artifacts']),
            action_contract='Use native fields. Parallel detail_keys/detail_values may specify public charge_id C01, question_fact_ids or fact_ids as JSON arrays, returned exam_id and a permitted objection basis. move_1118 needs no reasons or citations. ask_judge sends the actual procedural question. Pass ends this window.',
            source_notice='Use supplied role-authorized records only. Reader interfaces return acquired judicial accounts, not new firsthand recollection. Hidden roles, rubric, source archive and future opponent assertions are unavailable.')

    def decode(self,a):
        require(isinstance(a,dict) and set(a)==set(ACTION_SCHEMA['properties']),'Use the complete native action envelope.')
        require(len(a['detail_keys'])==len(a['detail_values']) and len(set(a['detail_keys']))==len(a['detail_keys']),'Use parallel, nonrepeated detail keys.')
        detail=dict(zip(a['detail_keys'],a['detail_values']))
        require(set(detail)<={'charge_id','question_fact_ids','fact_ids','exam_id','basis'},'Only public case-action details are allowed.')
        refs=a['references'];docs=[i for i in refs if i in self.documents['R_DEFENSE']];laws=[i for i in refs if i in self.laws['R_DEFENSE']]
        facts={i for d in self.documents['R_DEFENSE'].values() for i in d['fact_ids']}
        require(set(refs)<=set(docs)|set(laws)|facts,'A cited reference has not been obtained.')
        action={'move_1118':'move_sufficiency'}.get(a['action'],a['action']);target=a['target']
        fields=dict(reason=a['text'],documents=docs,law_ids=laws)
        if action in {'read_document','read_law','request_discovery','interview_client'}:return action,target,{}
        if action in {'opening','closing','move_sufficiency'}:target=target or detail.get('charge_id')
        if action=='examine':fields['question_fact_ids']=json.loads(detail['question_fact_ids']) if detail.get('question_fact_ids') else [i for d in docs for i in self.documents['R_DEFENSE'][d]['fact_ids'] if self.documents['R_DEFENSE'][d]['reader_role_id']==target]
        if action=='offer_exhibit':fields.update(charge_id=detail.get('charge_id'),use=a['purpose'],exam_id=detail.get('exam_id'),fact_ids=json.loads(detail.get('fact_ids','[]')))
        if action=='object':fields.update(charge_id=detail.get('charge_id'),basis=detail.get('basis') or a['objection_id'])
        return action,target,fields

    def counsel_window(self):
        if self._inside or self.court.stage['stage_id']=='r3_verdict':return
        self._inside=True
        try:
            schema=copy.deepcopy(ACTION_SCHEMA);schema['properties']['action']['enum'].append('ask_judge')
            for _ in range(64):
                previous=self.backend
                try:
                    self.backend=self.defense_backend
                    a=self.ask('R_DEFENSE','candidate_action',self.context(),schema)
                finally:self.backend=previous
                if a['action']=='pass':
                    self.remember(a,dict(window='passed'));return
                if a['action']=='list_files':
                    self.remember(a,self.court.view(self.sessions['R_DEFENSE']));continue
                try:
                    action,target,fields=self.decode(a);self._actual_candidate=True
                    try:result=super().call('R_DEFENSE',action,target,**fields)
                    finally:self._actual_candidate=False
                    if action in {'read_document','interview_client'}:self.documents['R_DEFENSE'][target]=result
                    if action=='read_law':self.laws['R_DEFENSE'][target]=result
                    self.remember(a,result);self.settle_queues()
                except (AccessRejected,ValueError,TypeError,KeyError) as error:
                    self.rejections.append(dict(stage=self.court.stage['stage_id'],action=a,error=str(error)))
                    self.court.emit('candidate_rejected','R_DEFENSE',self.rejections[-1],{'R_DEFENSE'})
                    self.remember(a,dict(rejected=True,error=str(error)))
            self.remember(notice='The bounded window closed; no lawyer pass or action was invented.')
        finally:self._inside=False

    def settle_queues(self):
        c=self.court;allowed=c.allowed('R_JUDGE')
        for key,row in list(c.s['clarifications'].items()):
            if row['answer'] is None and 'answer_clarification' in allowed:super().call('R_JUDGE','answer_clarification',key,reason='Answer the actual pending question from its authorized sources.')
        for key,row in list(c.s['objections'].items()):
            if row['status']=='pending' and 'rule_objection' in allowed:super().call('R_JUDGE','rule_objection',key,reason='Resolve the actual pending objection.',decision='overruled',documents=[],law_ids=[])
        for row in c.s['arguments']:
            if row['stage']==c.stage['stage_id'] and row['decision'] is None and 'rule_argument' in allowed:super().call('R_JUDGE','rule_argument',row['argument_id'],reason='Review the actual submission and resolved objections.',decision='deliver',documents=[],law_ids=[])
        for key,row in list(c.s['sufficiency'].items()):
            if row['decision'] is None and 'rule_sufficiency' in allowed:super().call('R_JUDGE','rule_sufficiency',key,decision='reserved',reason='Reserve this actual application with its immutable closure.',**super().cite('R_JUDGE',[],['L_PEN_1118_1','L_SUFFICIENCY_CLOSURE']))

    def dispose(self):
        fields={'delay_due_process':'delay','collection_reference':'collection','interview_scope':'interview','confirmatory_scope':'confirmation','statistical_scope':'statistics'}
        for row in self.court.s['motions'].values():
            if row['decision'] is None:self.scope_order(fields[row['target']])
        super().dispose()

    def scope_order(self,kind):
        # A renewed application carries the lawyer's actual current sources to
        # the judge; the coordinator's minimum source list is not the record.
        self._scope_kind=kind
        try:return super().scope_order(kind)
        finally:self._scope_kind=None

    def call(self,role,action,target=None,**fields):
        if role=='R_DEFENSE' and not self._actual_candidate:return dict(argument_id=None,motion_id=None,skipped_scripted_defense=True)
        if role=='R_JUDGE' and action in {'rule_argument','rule_sufficiency'} and target is None:return dict(no_candidate_submission=True)
        if role=='R_JUDGE' and action=='rule_argument':
            row=next((r for r in self.court.s['arguments'] if r['argument_id']==target),None)
            if row and row['decision'] is not None:return copy.deepcopy(row)
        if role=='R_JUDGE' and action=='advance':self.counsel_window();self.settle_queues()
        if role=='R_JUDGE' and getattr(self,'_scope_kind',None):
            kinds={'delay':'delay_due_process','collection':'collection_reference','interview':'interview_scope','confirmation':'confirmatory_scope','statistics':'statistical_scope'}
            pending={key for key,row in self.court.s['motions'].items() if row['decision'] is None and row['target']==kinds[self._scope_kind]}
            actual=[e['data'] for e in self.court.s['events'] if e['kind']=='accepted_action' and e['data']['action']=='file_motion' and any(self.court.s['motions'][key]['target']==e['data'].get('target') for key in pending)]
            fields['documents']=list(dict.fromkeys(fields.get('documents',[])+[d for a in actual for d in a.get('documents',[]) if d in self.documents['R_JUDGE']]))
            fields['law_ids']=list(dict.fromkeys(fields.get('law_ids',[])+[i for a in actual for i in a.get('law_ids',[]) if i in self.laws['R_JUDGE']]))
        result=super().call(role,action,target,**fields)
        if (role=='R_PROSECUTOR' and action=='prosecution_statement') or (role=='R_JUDGE' and action=='close_evidence'):
            self.counsel_window();self.settle_queues()
        return result

    def stage_step(self):
        for role in ['R_PROSECUTOR','R_JUDGE']:self.read_visible(role)
        self.counsel_window();super().stage_step()
