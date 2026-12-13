"""Federal Andersen service: source uses, bound Rule29 and real delivery."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,identifiers,digest
from .exchange import ExchangeMixin

INQUIRY={'r1_motion','r1_examination','r2_examination','r2_defense','r3_supplement'}
RULING={'r1_ruling','r2_rule29','r2_ruling','r3_rule29','r3_instructions'}
CLOSE={'r2_rule29','r3_rule29'}
COUNT_NAMES={'C01':['knowing_wrongful_persuasion_or_attempt','charged_record_object_intent','particular_proceeding_material_nexus','agent_scope_and_part_intended_entity_benefit']}
MOTION_WINDOWS={'prior_context':INQUIRY|{'r1_ruling'},'source_use':INQUIRY|RULING,'agnew_use':{'r3_supplement','r3_rule29'},'summary_scope':{'r3_supplement','r3_rule29'},'sufficiency':set()}
USES=['charge_notice','preliminary_only','reported_trial_account','knowledge_notice','credibility_only','impeachment_only','source_accuracy']

class BaseCourt(CourtPrimitives,ExchangeMixin):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(self.case,self._issuer);self.manifest=self.access.manifest
        self.rules=self.access.extension['case_rules'];self.charges={r['charge_id']:r for r in self.manifest['charges']};self.motion_rules={r['motion_id']:r for r in read(self.case/'world/motion_rules.json')};self.instructions=read(self.case/'world/jury_instructions.json')['instructions'];self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')};self.jurors={r for r in self.access.roles if r.startswith('R_JUROR_')}
        self.reader_provider=lambda p:dict(fact_ids=[r['fact_id'] for r in p['knowledge']])
        self.s=dict(access=self.access.state,events=[],head=None,defense_actions=0,hours_used=0,slots_used={},artifacts={},exams={},offers={},motions={},objections={},emitted_traps=[],arguments=[],closures={},sufficiency={},source_orders={},clarifications={},instruction_requests=[],instruction_rulings={},instructions=None,elements_settled=False,argument_deliveries={},votes={},verdict=None,dispositions={},allegation_votes={},allegation_dispositions={},degree_dispositions={},argument_steps={'r2_opening':0,'r3_closing':0})
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    def rebind(self):self.access.state=self.s['access']
    @property
    def stage(self):return self.access.stage
    def live_counts(self):return [c for c in self.charges if c not in self.s['dispositions']]
    def live_allegations(self):return []
    def public_matters(self):return self.live_counts()
    def targets(self,role):return self.live_counts() if role in LAWYERS else []
    def active_readers(self):return list(self.stage['witnesses'])
    def allowed(self,role):
        if self.s['verdict'] is not None:return set()
        st=self.stage['stage_id'];a=set()
        if role in COURT:a|={'read_document','read_law'}
        if role in LAWYERS:
            if self.stage['kind']=='preparation':
                a.add('request_discovery')
                if role=='R_DEFENSE':a.add('interview_client')
            if st!='r3_verdict':a|={'ask_judge'}
            if role=='R_DEFENSE' and st!='r3_verdict':a.add('write_artifact')
            if st in INQUIRY:a|={'examine','offer_exhibit','object','file_motion'}
            if st in RULING and st not in self.s['closures']:a|={'file_motion','object'}
            if st in CLOSE and st in self.s['closures'] and role=='R_DEFENSE' and self.live_counts():a.add('move_sufficiency')
            if st in {'r2_opening','r3_closing'} and self.live_counts():a|={'opening' if st=='r2_opening' else 'closing','object'}
            if st=='r3_instructions' and self.live_counts():a|={'request_instruction','object_instruction'}
        if role=='R_PROSECUTOR' and self.live_counts() and any(t['phase']==st for t in self.traps.values()):a.add('prosecution_statement')
        if role=='R_JUDGE':
            if st!='r3_verdict':a|={'advance','answer_clarification'}
            if st in INQUIRY|RULING|{'r2_opening','r3_closing'}:a|={'rule_objection','rule_argument'}
            if st in RULING:a|={'rule_motion','rule_evidence','limit_exhibit'}
            if st in CLOSE:a|={'close_evidence','rule_sufficiency'}
            if st=='r3_instructions':a|={'settle_elements','issue_instructions','rule_instruction'}
            if st=='r3_verdict':a.add('finalize_verdict')
            if st in {'r2_opening','r3_closing'}:a.add('waive_argument')
        if role in self.jurors:
            if st=='r3_verdict':a.add('vote')
            if self.access.state['stage_index']>=5:a.add('acknowledge_argument')
        if st in self.s['closures']:a-={'file_motion','offer_exhibit','rule_motion','rule_evidence','limit_exhibit','close_evidence'}
        return a
    def view(self,session):
        role=self.access.actor(session);v=self.access.role_view(session);v['allowed_actions']=sorted(self.allowed(role))
        if role in self.jurors:
            return dict(**v,evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions'] or []),charge_catalog=[copy.deepcopy(self.charges[c]) for c in self.live_counts()],finding_requirements=copy.deepcopy(COUNT_NAMES),clarifications=[],notice='Only actually admitted complete reported accounts under their actual uses and current directions; argument/correction is separate. No private preparation, outcomes or authoring/scoring.')
        if role in COURT:
            v.update(charge_catalog=list(self.charges.values()),public_matters=self.public_matters(),witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.active_readers()],motion_catalog=[dict(motion_id=k,title=r['title'],legal_ids=r['legal_ids']) for k,r in self.motion_rules.items() if self.stage['stage_id'] in MOTION_WINDOWS[k]],request_catalog=[dict(doc_id=k,title=d['title'],route=d['release']) for k,d in self.access.docs.items() if d['release'] in {'discovery','client'} and d['min_round']<=self.access.disclosure_round and (d['privacy']!='defense_only' or role=='R_DEFENSE')],instruction_catalog=[dict(id=r['id'],legal_ids=r['legal_ids']) for r in self.instructions],source_use_catalog=USES,arguments=copy.deepcopy(self.s['arguments']),source_orders=copy.deepcopy(self.s['source_orders']),closures={k:v['sha256'] for k,v in self.s['closures'].items()},clarification_requests=copy.deepcopy(list(self.s['clarifications'].values())),instruction_requests=copy.deepcopy(self.s['instruction_requests']),closing_order=self.rules['closing_order'],argument_steps=copy.deepcopy(self.s['argument_steps']))
            if role=='R_DEFENSE':v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        return v
    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k in ACCESS:return self.access.dispatch(session,{'action':k,'target':t})
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Choose a required private product.');self.cite(role,a,private=True);self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(saved=t)
        if k=='advance':return self.advance()
        if k=='waive_argument':
            order=['R_PROSECUTOR','R_DEFENSE'] if st=='r2_opening' else ['R_PROSECUTOR','R_DEFENSE','R_PROSECUTOR'];index=self.s['argument_steps'][st]
            require(index<len(order) and a.get('party')==order[index],'Waive only the actual current argument opportunity.');self.s['argument_steps'][st]+=1;return dict(waived=order[index],slot=index,reason=a['reason'],argument_credit='none')
        if k=='offer_exhibit':return self.offer(role,t,a)
        if k=='rule_evidence':
            o=self.s['offers'].get(t);require(o and o['decision'] is None and a.get('decision') in {'admitted','excluded'},'Resolve an actual pending complete offer.');self.cite(role,a,documents=o['documents']);require(not any(b['target']==t and b['status']=='pending' for b in self.s['objections'].values()),'Resolve this offer’s objections first.');require(a['decision']=='excluded' or not self.current_block(o),'The actual source-use/objection order prevents admission for this purpose.');o.update(decision=a['decision'],ruling_reason=a['reason']);return o
        if k=='limit_exhibit':
            self.cite(role,a,documents=[t]);decision=a.get('decision');require(t in self.access.docs and decision in ['excluded','qualified_reported_account']+USES,'Choose an actual read source and permitted limit.');require(decision in {'excluded','qualified_reported_account'} or decision in self.access.docs[t]['permitted_uses'],'A limit cannot create a new source use.');self.s['source_orders'][t]=dict(doc_id=t,decision=decision,reason=a['reason']);return self.s['source_orders'][t]
        if k=='file_motion':
            r=self.motion_rules.get(t);require(r and st in MOTION_WINDOWS[t] and a.get('charge_id') in self.public_matters(),'Choose a current public motion and C01.');self.cite(role,a,laws=r['legal_ids']);require(a.get('documents'),'A source-use request must identify its actually read sources.');key=f'MO{len(self.s["motions"])+1:03}';m=dict(motion_id=key,target=t,actor=role,charge_id=a['charge_id'],reason=a['reason'],documents=a['documents'],law_ids=a.get('law_ids',[]),basis=a.get('basis'),decision=None,stage=st);self.s['motions'][key]=m;return m
        if k=='rule_motion':return self.rule_motion(role,t,a)
        if k=='close_evidence':
            require(not self.pending() and all(o['decision'] is not None for o in self.s['offers'].values()) and all(m['decision'] is not None for m in self.s['motions'].values()),'Resolve pending offers, motions and objections before closing.');require(st not in self.s['closures'],'A closed record is immutable.');snap=dict(stage=st,evidence=self.jury_evidence(),source_orders=copy.deepcopy(self.s['source_orders']));snap['sha256']=digest(snap);self.s['closures'][st]=snap;return snap
        if k=='move_sufficiency':
            require(st in self.s['closures'] and t in self.live_counts(),'Make a timely Rule29 motion on the live closed record.');self.cite(role,a);key=f'SF{len(self.s["sufficiency"])+1:03}';r=dict(request_id=key,actor=role,charge_id=t,stage=st,record_sha256=self.s['closures'][st]['sha256'],decision=None,reason=a.get('reason',''),documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));self.s['sufficiency'][key]=r;return r
        if k=='rule_sufficiency':
            r=self.s['sufficiency'].get(t);decision=a.get('decision');require(r and r['decision'] in {None,'reserve'} and decision in {'retain','acquit','reserve'},'Resolve or reserve an actual Rule29 request.');require(st in CLOSE and r['record_sha256']==self.s['closures'][r['stage']]['sha256'],'Use the immutable original record at an authorized decision stage.');require(decision!='reserve' or r['stage']==st=='r2_rule29','Only the government-close request may be reserved here.');r.update(decision=decision,ruling_reason=a['reason'],decided_stage=st)
            if decision=='acquit':self.s['dispositions'][r['charge_id']]='court_acquittal'
            return r
        if k=='settle_elements':self.s['elements_settled']=True;return dict(settled=True)
        if k=='issue_instructions':
            require('r3_rule29' in self.s['closures'] and self.s['elements_settled'] and all(r['request_id'] in self.s['instruction_rulings'] for r in self.s['instruction_requests']),'Close the record, resolve actual instruction requests and settle current directions.');self.s['instructions']=copy.deepcopy(self.instructions) if self.live_counts() else [];return dict(instructions=self.s['instructions'])
        if k=='object_instruction':
            require(self.s['instructions'] is not None and t in {r['id'] for r in self.instructions},'Object to a real currently issued direction or its scope.');self.cite(role,a);key=f'IQ{len(self.s["instruction_requests"])+1:03}';r=dict(request_id=key,actor=role,instruction_id=t,reason=a['reason'],kind='objection_to_current_direction');self.s['instruction_requests'].append(r);return r
        if k=='rule_instruction':
            r=next((r for r in self.s['instruction_requests'] if r['request_id']==t),None);require(r and t not in self.s['instruction_rulings'] and a.get('decision') in {'give','already_given','deny'},'Resolve an actual current instruction request/objection.');self.s['instruction_rulings'][t]=dict(request_id=t,instruction_id=r['instruction_id'],decision=a['decision'],reason=a['reason']);return self.s['instruction_rulings'][t]
        if k=='vote':return self.vote(role,a)
        if k=='finalize_verdict':return self.finalize()
        if k in {'opening','closing'}:
            order=['R_PROSECUTOR','R_DEFENSE'] if k=='opening' else ['R_PROSECUTOR','R_DEFENSE','R_PROSECUTOR'];index=self.s['argument_steps'][st]
            require(index<len(order) and role==order[index] and not any(r['stage']==st and r['kind']==k and r['decision'] is None for r in self.s['arguments']),'Use the actual government/defense/rebuttal order after review.');result=self.exchange_action(session,role,k,t,a);result['argument_slot']=index;return result
        if k=='rule_argument':
            result=self.exchange_action(session,role,k,t,a)
            if 'argument_slot' in result and result['argument_slot']==self.s['argument_steps'].get(result['stage']):self.s['argument_steps'][result['stage']]+=1
            return result
        result=self.exchange_action(session,role,k,t,a);require(result is not NotImplemented,'Unimplemented registered action.');return result
    def rule_motion(self,role,t,a):
        m=self.s['motions'].get(t);require(m and m['decision'] is None and a.get('decision') in {'grant','grant_limited','deny'},'Resolve an actual pending source request.');self.cite(role,a)
        limits=a.get('analysis',{}).get('source_limits',{})
        require(isinstance(limits,dict) and (a['decision']=='deny' or limits),'A granted source request must have an actual source-use effect.')
        for d,use in limits.items():
            require(d in m['documents'] and (use=='excluded' or use in self.access.docs[d]['permitted_uses']),'Limit only the requested source to an actually permitted use.');self.s['source_orders'][d]=dict(doc_id=d,decision=use,reason=a['reason'])
        if m['target']=='agnew_use':
            # Determine the actual current route, not a possible alternate route.
            admitted=[o for o in self.s['offers'].values() if o['decision']=='admitted' and 'D21' in o['documents'] and not self.current_block(o)]
            trigger=any(o['use']=='reported_trial_account' for o in admitted)
            m['actual_806_trigger']=trigger;m['current_agnew_uses']=sorted({o['use'] for o in admitted})
            require('D25' not in limits or limits['D25']!='impeachment_only' or trigger,'Rule806 impeachment needs an actual qualifying truth/agent use, not merely a possible route.')
        m.update(decision=a['decision'],ruling_reason=a['reason']);return m
    def offer(self,role,t,a):
        self.cite(role,a,documents=[t]);x=self.s['exams'].get(a.get('exam_id'));ids=a.get('fact_ids');use=a.get('use');st=self.stage['stage_id']
        require(x and x['actor']==role and x['stage']==st and identifiers(ids) and ids and set(ids)<=set(x['fact_ids']),'Offer this actor’s actual current source answer.');ds=sorted({d for f in ids for d in self.access.facts[f]['doc_ids']});self.cite(role,a,documents=ds);require(t in ds and a.get('charge_id') in self.public_matters(),'Use the current actual source and C01.')
        for g in self.rules['question_scope_groups']:
            if set(ids)&set(g):require(set(g)<=set(ids),'Offer a complete bound source unit.')
        require(all(use in self.access.facts[f]['permitted_uses'] for f in ids),'Use must be permitted for every offered source unit.')
        preliminary=st in {'r1_motion','r1_examination'}
        require(preliminary or (st in {'r2_examination','r2_defense','r3_supplement'} and all(self.access.docs[d]['evidence_eligible'] for d in ds)),'Preliminary-only sources cannot become offense proof.')
        key=f'OF{len(self.s["offers"])+1:03}';o=dict(offer_id=key,actor=role,doc_id=t,documents=ds,charge_id=a['charge_id'],use=use,fact_ids=self.ordered_groups(ids),stage=st,record='hearing' if preliminary else 'trial',exam_id=a['exam_id'],decision=None,reason=a['reason']);self.s['offers'][key]=o;return o
    def current_block(self,o):
        if any(x['target']==o['offer_id'] and x['status']=='sustained' for x in self.s['objections'].values()):return True
        if 'D25' in o['documents'] and o['use']=='impeachment_only':
            qualifying=any(x['decision']=='admitted' and 'D21' in x['documents'] and x['use']=='reported_trial_account' and not self.current_block(x) for x in self.s['offers'].values())
            if not qualifying:return True
        for d in o['documents']:
            use=self.s['source_orders'].get(d,{}).get('decision')
            if use=='excluded' or (use and use!='qualified_reported_account' and use!=o['use']):return True
        return False
    def jury_evidence(self):
        out=[]
        for key,o in self.s['offers'].items():
            if o['decision']!='admitted' or o['record']!='trial' or self.current_block(o):continue
            for f in o['fact_ids']:out.append(dict(**self.access.fact_view(f),offer_id=key,charge_id=o['charge_id'],use=o['use'],evidence_notice='Attributed acquired account under this actual use; not a new original exhibit.'))
        return out
    def vote(self,role,a):
        require(self.s['instructions'] is not None and not self.pending() and all(r['answer'] for r in self.s['clarifications'].values()),'Resolve current directions and requests before deliberation.');v=a.get('votes');require(isinstance(v,dict) and set(v)==set(self.live_counts()),'Vote independently on every live count.')
        truth={e['fact_id'] for e in self.jury_evidence() if e['use']=='reported_trial_account'}
        permitted={e['fact_id'] for e in self.jury_evidence() if e['use'] in {'reported_trial_account','knowledge_notice'}}
        for count,r in v.items():
            require(isinstance(r,dict) and r.get('decision') in {'guilty','not_guilty'} and isinstance(r.get('reason'),str) and r['reason'].strip(),'Return an independent reasoned verdict.')
            if r['decision']=='guilty':
                findings=r.get('findings');require(isinstance(findings,dict) and set(findings)==set(COUNT_NAMES[count]),'A guilty vote needs each necessary positive finding.')
                for key,f in findings.items():
                    ids=f.get('fact_ids');require(identifiers(ids) and ids and set(ids)<=permitted and f.get('reason'),'Bind each finding to actual permitted admitted proof.');require(key=='particular_proceeding_material_nexus' or set(ids)&truth,'A positive offense/agency finding cannot rest only on notice, credibility or historical accuracy.')
        self.s['votes'][role]=copy.deepcopy(v);return dict(recorded=role,votes=v)
    def finalize(self):
        require(set(self.s['votes'])==self.jurors,'Collect each independent juror interface.');out=copy.deepcopy(self.s['dispositions'])
        for count in self.live_counts():
            values={r[count]['decision'] for r in self.s['votes'].values()};out[count]=next(iter(values)) if len(values)==1 else 'hung'
        self.s['verdict']=out;return out
    def advance(self):
        st=self.stage['stage_id'];require(not self.pending(),'Resolve pending objections before leaving inquiry.');require(all(r['answer'] is not None for r in self.s['clarifications'].values()),'Answer actual pending counsel questions before advancement.')
        require(not any(r['decision'] is None for r in self.s['arguments']),'Review actual pending argument versions.')
        if st in RULING:require(all(o['decision'] is not None for o in self.s['offers'].values()) and all(m['decision'] is not None for m in self.s['motions'].values()),'Resolve actual pending offers/motions in the authorized ruling stage.')
        if st in CLOSE:
            require(st in self.s['closures'],'Close this actual evidence record first.');require(all(r['decision'] is not None for r in self.s['sufficiency'].values()),'Resolve or lawfully reserve actual Rule29 requests.')
            if st=='r3_rule29':require(all(r['decision']!='reserve' for r in self.s['sufficiency'].values()),'Decide the reserved request against its original snapshot before proceeding.')
        if st=='r3_instructions':require(self.s['instructions'] is not None and all(r['request_id'] in self.s['instruction_rulings'] for r in self.s['instruction_requests']),'Issue current directions and resolve actual specific instruction requests/objections.')
        if st in {'r2_opening','r3_closing'} and self.live_counts():require(self.s['argument_steps'][st]==(2 if st=='r2_opening' else 3),'Provide actual ordered opening/closing windows for both counsel and rebuttal.')
        for r in self.jury_arguments():require(all(self.received(j,r) for j in self.jurors),'Deliver each current reviewed argument/correction to every juror interface.')
        nxt=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nxt));return dict(stage_id=nxt)

from .guards import GuardedCourt
class Court(GuardedCourt,BaseCourt):
    """Registered source-record court with private input and termination guards."""
    pass
