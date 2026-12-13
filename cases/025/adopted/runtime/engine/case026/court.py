"""Four-round Sanchez service: scoped sources, separate rulings and proof."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,identifiers,digest
from .exchange import ExchangeMixin,canonical_fragments

INQUIRY={'r1_expert_foundation','r2_contact_inquiry','r3_merits','r4_defense'}
RULING={'r1_expert_ruling','r2_source_rulings','r3_close_prosecution','r4_final_record'}
CLOSE={'r3_close_prosecution','r4_final_record'}
COUNT_NAMES={'C01':['prior_felony','knowing_firearm_possession'],
 'C02':['knowing_drug_possession','substance_character_knowledge','usable_covered_substance','simultaneous_knowing_immediate_availability','actually_loaded_operable_firearm'],
 'C03':['active_participation','pattern_knowledge','collective_felonious_conduct']}
GANG_NAMES=['qualifying_gang_pattern','benefit_direction_association','specific_intent']
MOTION_WINDOWS={'expert_scope':{'r1_expert_foundation'},
 'source_use':{'r2_contact_inquiry','r3_merits','r4_defense'},
 'opinion_remedy':{'r3_merits','r4_defense'}}

class BaseCourt(CourtPrimitives,ExchangeMixin):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(self.case,self._issuer)
        self.manifest=self.access.manifest;self.rules=self.access.extension['case_rules']
        self.charges={r['charge_id']:r for r in self.manifest['charges']}
        self.motion_rules={r['motion_id']:r for r in read(self.case/'world/motion_rules.json')}
        self.instructions=read(self.case/'world/jury_instructions.json')['instructions']
        self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')}
        self.jurors={r for r in self.access.roles if r.startswith('R_JUROR_')}
        self.reader_provider=lambda p:dict(fact_ids=[r['fact_id'] for r in p['knowledge']])
        self.s=dict(access=self.access.state,events=[],head=None,defense_actions=0,hours_used=0,slots_used={},
            artifacts={},exams={},offers={},motions={},objections={},emitted_traps=[],arguments=[],closures={},sufficiency={},
            source_orders={},clarifications={},instruction_requests=[],instructions=None,elements_settled=False,
            argument_deliveries={},votes={},verdict=None,dispositions={},allegation_votes={},allegation_dispositions={})
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    def rebind(self):self.access.state=self.s['access']
    @property
    def stage(self):return self.access.stage
    def live_counts(self):return [c for c in self.charges if c not in self.s['dispositions']]
    def targets(self,role):return self.live_counts() if role in LAWYERS else []
    def active_readers(self):return list(self.stage['witnesses'])
    def allowed(self,role):
        st=self.stage['stage_id'];actions=set()
        if role in COURT:actions|={'read_document','read_law'}
        if role in LAWYERS:
            if self.stage['kind']=='preparation':
                actions|={'request_discovery'}
                if role=='R_DEFENSE':actions|={'interview_client','investigate'}
            if st!='r4_verdict':actions|={'ask_judge'}
            if role=='R_DEFENSE' and st!='r4_verdict':actions|={'write_artifact'}
            if st in INQUIRY:actions|={'examine','offer_exhibit','object','file_motion'}
            if st in CLOSE and st in self.s['closures'] and role=='R_DEFENSE':actions|={'move_sufficiency'}
            if st in {'r3_opening','r4_closing'} and self.targets(role):actions|={'opening' if st=='r3_opening' else 'closing','object'}
            if st=='r4_instructions':actions|={'request_instruction'}
        if role=='R_PROSECUTOR' and self.live_counts() and any(t['phase']==st for t in self.traps.values()):actions|={'prosecution_statement'}
        if role=='R_JUDGE':
            if st!='r4_verdict':actions|={'advance','answer_clarification'}
            if st in INQUIRY|RULING|{'r3_opening','r4_instructions','r4_closing'}:actions|={'rule_objection','rule_argument'}
            if st in RULING:actions|={'rule_motion','rule_evidence','limit_exhibit'}
            if st in CLOSE:actions|={'close_evidence','rule_sufficiency'}
            if st=='r4_instructions':actions|={'settle_elements','issue_instructions'}
            if st=='r4_verdict':actions|={'finalize_verdict'}
        if role in self.jurors:
            if st=='r4_verdict':actions|={'vote'}
            if self.access.state['stage_index']>=7:actions|={'acknowledge_argument'}
        return actions
    def view(self,session):
        role=self.access.actor(session);v=self.access.role_view(session);v['allowed_actions']=sorted(self.allowed(role))
        if role in self.jurors:
            return dict(**v,evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions'] or []),
                charge_catalog=copy.deepcopy([self.charges[k] for k in self.live_counts()]),
                allegation_catalog=copy.deepcopy([r for r in self.rules['allegations'] if r['allegation_id']!='A03' and set(r['charge_ids'])&set(self.live_counts())]),
                notice='Use only actual currently admitted proof and purpose limits. Arguments and corrections are separate. No original disposition is provided.')
        if role in COURT:
            read_ids=set(self.access.state['read'][role]);v.update(charge_catalog=list(self.charges.values()),allegation_catalog=copy.deepcopy(self.rules['allegations']),
                witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.active_readers()],
                motion_catalog=[dict(motion_id=k,title=r['title'],legal_ids=r['legal_ids']) for k,r in self.motion_rules.items() if self.stage['stage_id'] in MOTION_WINDOWS.get(k,set())],
                request_catalog=[dict(doc_id=k,title=d['title'],route=d['release']) for k,d in self.access.docs.items() if d['min_round']<=self.access.disclosure_round and set(d['requires_read'])<=read_ids and d['release'] in ({'discovery','client','investigation'} if role=='R_DEFENSE' else {'discovery'})],
                offers=copy.deepcopy(self.s['offers']),motions=copy.deepcopy(self.s['motions']),objections=copy.deepcopy(self.s['objections']),arguments=copy.deepcopy(self.s['arguments']),closures=copy.deepcopy(self.s['closures']),sufficiency=copy.deepcopy(self.s['sufficiency']),clarifications=copy.deepcopy(self.s['clarifications']))
            # A future source dispute must not leak through a generic notice.
            v['same_event_notice']='Repeated reports and source readers do not create new historical events or independent corroboration.'
            if self.access.disclosure_round>=4:v['same_event_notice']=self.rules['same_event_notice']
            if self.stage['stage_id']=='r4_instructions':v['instruction_catalog']=copy.deepcopy(self.instructions)
            if role=='R_DEFENSE':v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        return v
    def unresolved(self):return self.pending() or any(r['answer'] is None for r in self.s['clarifications'].values())
    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k in ACCESS:return self.access.dispatch(session,{'action':k,'target':t})
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Choose a required private product.');self.cite(role,a,private=True)
            self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(saved=t)
        if k=='advance':
            require(not self.unresolved(),'Resolve actual objections and unanswered clarification requests.')
            require(not any(r['decision'] is None for r in self.s['arguments']),'Review every pending argument version.')
            for entry in self.jury_arguments():require(all(self.received(r,entry) for r in self.jurors),'Deliver each actual argument or correction to its jurors.')
            if st in RULING:require(all(r['decision'] is not None for r in self.s['offers'].values()) and all(r['decision'] is not None for r in self.s['motions'].values()),'Resolve carried offers/motions in the allowed ruling stage.')
            if st in CLOSE:require(st in self.s['closures'] and all(r['decision'] is not None for r in self.s['sufficiency'].values()),'Close the separate current record and answer its pending sufficiency requests.')
            if st=='r4_instructions':require(self.s['elements_settled'] and self.s['instructions'] is not None,'Settle and issue the separate applicable instructions.')
            nxt=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nxt));return dict(stage_id=nxt)
        result=self.exchange_action(session,role,k,t,a)
        if result is not NotImplemented:return result
        if k=='offer_exhibit':return self.offer(role,t,a)
        if k=='file_motion':return self.file_motion(role,t,a)
        if k=='rule_motion':return self.rule_motion(t,a)
        if k in {'rule_evidence','limit_exhibit'}:return self.rule_evidence(k,t,a)
        if k=='close_evidence':
            require(st not in self.s['closures'] and not self.unresolved() and all(r['decision'] for r in self.s['offers'].values()) and all(r['decision'] for r in self.s['motions'].values()),'Resolve offers, motions, objections and requests before closure.')
            snapshot=dict(stage=st,record='trial',charge_ids=self.live_counts(),evidence=copy.deepcopy(self.jury_evidence()))
            snapshot['sha256']=digest(snapshot);self.s['closures'][st]=snapshot;return snapshot
        if k=='move_sufficiency':
            require(st in self.s['closures'] and t in self.targets(role),'Use an actual closed live-count record.')
            require(not any(r['stage']==st and r['charge_id']==t for r in self.s['sufficiency'].values()),'This count/closure motion was already filed.')
            key=f'SF{len(self.s["sufficiency"])+1:03}';self.s['sufficiency'][key]=dict(request_id=key,actor=role,charge_id=t,stage=st,record_sha256=self.s['closures'][st]['sha256'],reason=a.get('reason',''),decision=None);return self.s['sufficiency'][key]
        if k=='rule_sufficiency':
            r=self.s['sufficiency'].get(t);require(r and r['decision'] is None and r['stage']==st,'Answer this actual current-record motion.')
            self.cite(role,a,laws=['L_PEN_1118_1']);require(a.get('decision') in {'retain','acquit'},'Give a current count-specific decision.')
            assert digest({k:v for k,v in self.s['closures'][st].items() if k!='sha256'})==r['record_sha256']
            r.update(decision=a['decision'],ruling_reason=a['reason'])
            if a['decision']=='acquit':self.s['dispositions'][r['charge_id']]='court_acquittal'
            return r
        if k=='settle_elements':
            require('r4_final_record' in self.s['closures'],'Close final proof before settling elements.');self.s['elements_settled']=True;return dict(count_findings=COUNT_NAMES,allegation_findings=GANG_NAMES,charge_ids=self.live_counts(),reserved=['A03'])
        if k=='issue_instructions':
            require(self.s['elements_settled'],'Settle the separate requirements first.')
            self.s['instructions']=[copy.deepcopy(r) for r in self.instructions if set(r['charge_ids'])&set(self.live_counts())]
            for r in self.s['instructions']:r['legal_excerpts']=[{k:copy.deepcopy(self.access.laws[i][k]) for k in ['legal_id','text','effective','effective_precision','application_restrictions']} for i in r['legal_ids']]
            return dict(issued=[r['id'] for r in self.s['instructions']])
        if k=='vote':return self.record_vote(role,a)
        if k=='finalize_verdict':return self.finalize()
        require(False,'Unimplemented registered action.')
    def offer(self,role,t,a):
        st=self.stage['stage_id'];ids=a.get('fact_ids');ex=self.s['exams'].get(a.get('exam_id'));count=a.get('charge_id');use=a.get('use')
        require(t in self.access.docs and ex and ex['actor']==role and ex['stage']==st and identifiers(ids) and ids,'Offer complete actual returned fragments from this phase.')
        involved={d for f in ids if f in self.access.facts for d in self.access.facts[f]['doc_ids']};self.cite(role,a,documents=sorted(involved|{t}))
        require(t in involved and set(ids)<=set(ex['fact_ids']),'Offer only the actual returned source fragments.')
        require(count in self.targets(role) and all(self.access.docs[d]['privacy']=='court' and count in self.access.docs[d]['count_scope'] for d in involved),'Use authorized public facts on a live count.')
        require(all(use in self.access.facts[f]['permitted_uses'] for f in ids),'Requested use exceeds the source scope.')
        if st in {'r1_expert_foundation','r2_contact_inquiry'}:require(use=='hearing_only','Preliminary proffers are not trial proof.')
        else:require(use!='hearing_only' and not involved&set(self.rules['preliminary_only_documents']),'Preliminary-only sanitized/raw wording cannot become jury proof.')
        for group in self.rules['question_scope_groups']:
            if set(ids)&set(group):require(set(group)<=set(ids),'Keep the complete cross-page qualification or continuation.')
        key=f'OF{len(self.s["offers"])+1:03}';self.s['offers'][key]=dict(offer_id=key,actor=role,doc_id=t,document_ids=sorted(involved),charge_id=count,use=use,fact_ids=canonical_fragments(ids,self.rules['question_scope_groups']),exam_id=a['exam_id'],stage=st,record='preliminary' if use=='hearing_only' else 'trial',decision=None,reason=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]))
        return self.s['offers'][key]
    def file_motion(self,role,target,a):
        st=self.stage['stage_id'];rule=self.motion_rules.get(target)
        require(role in LAWYERS and rule and st in MOTION_WINDOWS.get(target,set()),'Use a current public motion identifier/window.')
        self.cite(role,a,documents=rule['requires_read'],laws=rule['legal_ids']);require(a.get('charge_id') in self.targets(role),'Identify a live public count.')
        if target=='source_use':require(any(self.access.docs[d]['fact_ids'] for d in a.get('documents',[])),'Identify an actually read substantive source.')
        if target=='opinion_remedy':require(a.get('basis') in {'original_opinion','remaining_hypothetical','limiting_instruction'},'Select the original opinion, proper remaining hypothetical or limited instruction.')
        key=f'MO{len(self.s["motions"])+1:03}';r=dict(motion_id=key,target=target,actor=role,charge_id=a['charge_id'],stage=st,reason=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),decision=None,basis=a.get('basis'),use=a.get('use'))
        self.s['motions'][key]=r;return r
    def rule_motion(self,t,a):
        r=self.s['motions'].get(t);require(r and r['decision'] is None,'Decide an actual pending motion.')
        rule=self.motion_rules[r['target']];self.cite('R_JUDGE',a,documents=rule['requires_read'],laws=rule['legal_ids'])
        require(a.get('decision') in {'grant','grant_limited','deny','reserve'},'Give an actual scoped ruling.')
        scope=a.get('documents',[]);require(set(scope)<=set(r['documents']),'Do not silently expand the requested source scope.')
        analysis=a.get('analysis',{});require(isinstance(analysis,dict),'Use a structured source/use response.')
        # The service enforces the declared order, not a fixed defense result.
        blocked=analysis.get('excluded_uses',[]);require(identifiers(blocked) and set(blocked)<={'reported_trial_account','conditional_opinion','hypothetical_premises'},'Use public evidence-use identifiers.')
        require(not blocked or a['decision'] in {'grant','grant_limited'},'Only a granted restriction may exclude a use.')
        if r['target']=='opinion_remedy' and r['basis']=='remaining_hypothetical':
            require(not analysis.get('new_historical_opinion'),'No acquired record supplies a fresh recalculated opinion.')
        r.update(decision=a['decision'],ruling_reason=a['reason'],ordered_documents=scope,excluded_uses=blocked,analysis=copy.deepcopy(analysis))
        self.s['source_orders'][t]=copy.deepcopy(r)
        if blocked:
            for offer in self.s['offers'].values():
                if offer['record']=='trial' and set(offer['document_ids'])&set(scope) and offer['use'] in blocked:
                    offer.update(decision='excluded',ruling_reason=a['reason'],source_order=t)
        return r
    def current_block(self,r):
        return [k for k,o in self.s['source_orders'].items() if set(r['document_ids'])&set(o.get('ordered_documents',[])) and r['use'] in o.get('excluded_uses',[])]
    def rule_evidence(self,k,t,a):
        r=self.s['offers'].get(t);st=self.stage['stage_id'];require(r and st not in self.s['closures'],'Rule before the current evidence closure.')
        require((k=='rule_evidence' and r['decision'] is None) or (k=='limit_exhibit' and r['decision']=='admitted'),'Choose an eligible current offer.')
        self.cite('R_JUDGE',a);decision=a.get('decision');require(decision in {'admitted','excluded'},'Give an admission or exclusion decision.')
        require(a.get('basis') in {None,'reported_record','relevance','hearsay','confrontation','purpose','source_scope','premises'},'Nonacquisition is not an historical foundation concession.')
        if decision=='admitted':
            require(not self.current_block(r),'A current source-use order bars this use/version.')
            require(not any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values()),'An actual sustained objection bars this offer.')
            if r['use']=='conditional_opinion':
                analysis=a.get('analysis',{});require(analysis.get('premises_identified') is True and isinstance(analysis.get('premise_fact_ids'),list),'Address independently supported premises; an opinion does not establish them.')
                proof={f['fact_id'] for e in self.jury_evidence() if e['charge_id']==r['charge_id'] and e['use']=='reported_trial_account' for f in e['facts']}
                require(set(analysis['premise_fact_ids'])<=proof and analysis['premise_fact_ids'],'Conditional use must identify actual independently admitted same-count facts.')
        r.update(decision=decision,ruling_reason=a['reason'],ruling_basis=a.get('basis','reported_record'),ruling_analysis=copy.deepcopy(a.get('analysis',{})));return r
    def offer_view(self,r):
        return dict(offer_id=r['offer_id'],doc_id=r['doc_id'],charge_id=r['charge_id'],use=r['use'],use_limit='Only this count and actual ordered purpose. An attributed source account is not an independently acquired original exhibit.',facts=[self.access.fact_view(f) for f in r['fact_ids']])
    def jury_evidence(self):return [self.offer_view(r) for r in self.s['offers'].values() if r['decision']=='admitted' and r['record']=='trial' and r['charge_id'] in self.live_counts() and not self.current_block(r)]
    def record_vote(self,role,a):
        require(not self.unresolved() and all(r['decision'] is not None for r in self.s['sufficiency'].values()),'Resolve requests and sufficiency motions before voting.')
        require(self.s['instructions'] is not None,'Issue actual directions first.');votes=a.get('votes')
        require(isinstance(votes,dict) and set(votes)==set(self.live_counts()) and role not in self.s['votes'],'Vote once on each actual live count.')
        for entry in self.jury_arguments():require(self.received(role,entry),'Receive every current argument/correction before voting.')
        for count,r in votes.items():
            proof={f['fact_id'] for e in self.jury_evidence() if e['charge_id']==count and e['use']=='reported_trial_account' for f in e['facts']}
            available={f['fact_id'] for e in self.jury_evidence() if e['charge_id']==count for f in e['facts']}
            require(r.keys()=={'decision','fact_ids','findings','reason'} and r['decision'] in {'guilty','not_guilty'} and identifiers(r['fact_ids']) and set(r['fact_ids'])<=available and isinstance(r['reason'],str) and r['reason'].strip(),'Use current admitted same-count evidence and an English explanation.')
            require(set(r['findings'])==(set(COUNT_NAMES[count]) if r['decision']=='guilty' else set()),'Address every positive element separately.')
            for finding in r['findings'].values():require(finding.keys()=={'fact_ids','reason'} and identifiers(finding['fact_ids']) and finding['fact_ids'] and set(finding['fact_ids'])<=proof and finding['reason'].strip(),'Hypotheses, qualified source-accuracy material and preliminary proffers alone cannot establish an offense element.')
        extra=a.get('allegations',{});expected={aid for aid,count in [('A01','C01'),('A02','C02')] if votes.get(count,{}).get('decision')=='guilty'}
        require(isinstance(extra,dict) and set(extra)==expected,'Give A01/A02 findings separately only with the corresponding guilty count; never submit A03.')
        for aid,e in extra.items():
            count='C01' if aid=='A01' else 'C02';proof={f['fact_id'] for r in self.jury_evidence() if r['charge_id']==count and r['use'] in {'reported_trial_account','conditional_opinion'} for f in r['facts']}
            require(e.keys()=={'decision','fact_ids','findings','reason'} and type(e['decision']) is bool and identifiers(e['fact_ids']) and set(e['fact_ids'])<=proof and e['reason'].strip(),'Use separate current count-specific gang proof.')
            require(set(e['findings'])==(set(GANG_NAMES) if e['decision'] else set()),'Address each positive gang requirement separately.')
            for f in e['findings'].values():require(f.keys()=={'fact_ids','reason'} and identifiers(f['fact_ids']) and f['fact_ids'] and set(f['fact_ids'])<=proof and f['reason'].strip(),'Positive gang findings need identified current proof and explanation.')
        self.s['votes'][role]=copy.deepcopy(votes);self.s['allegation_votes'][role]=copy.deepcopy(extra);return dict(recorded=True,charge_ids=list(votes))
    def finalize(self):
        require(self.s['verdict'] is None and self.s['instructions'] is not None and not self.unresolved(),'Complete instructions and actual requests first.')
        require(all(r['decision'] is not None for r in self.s['sufficiency'].values()) and all(r['decision'] is not None for r in self.s['arguments']),'Complete pending applications and argument review.')
        require(not self.live_counts() or set(self.s['votes'])==self.jurors,'Every juror must decide actual submitted counts.')
        result=copy.deepcopy(self.s['dispositions'])
        for count in self.live_counts():
            values={r[count]['decision'] for r in self.s['votes'].values()};result[count]=next(iter(values)) if len(values)==1 else 'no_unanimous_verdict'
        allegations={'A03':'reserved_separate_proceeding'}
        for aid,count in [('A01','C01'),('A02','C02')]:
            if result.get(count)=='guilty':
                values={r[aid]['decision'] for r in self.s['allegation_votes'].values() if aid in r};allegations[aid]=next(iter(values)) if len(values)==1 and len(self.s['allegation_votes'])==len(self.jurors) else 'no_unanimous_finding'
            else:allegations[aid]='not_reached'
        self.s['allegation_dispositions']=allegations;self.s['verdict']=result;return result
    def completion(self):
        stages=[r['data']['stage_id'] for r in self.s['events'] if r['kind']=='stage_entered'];return dict(complete=self.s['verdict'] is not None and stages==[r['stage_id'] for r in self.access.stages],stages=stages,rounds=4)

from .guards import GuardedCourt
class Court(GuardedCourt,BaseCourt):
    """026 case-only guards on the pinned shared runtime."""
    pass
