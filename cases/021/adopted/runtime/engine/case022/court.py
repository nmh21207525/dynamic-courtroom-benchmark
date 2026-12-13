"""Riccardi source trial: separate counts, constrained uses and immutable records."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,digest,identifiers,english
INQUIRY={'r1_inquiry','r2_evidence','r2_defense','r3_rebuttal'}
RULING={'r1_ruling','r2_close_prosecution','r2_ruling','r3_final_record'}
CLOSE={'r2_close_prosecution','r3_final_record'}
GROUNDS={'relevance','hearsay','hearsay_purpose','foundation','scope','speculation','misstates_record','unsupported_inference','incorrect_instruction','duplicate_finding','unfair_prejudice','privilege'}
SCOPES={
 'fear_purpose':(['state_and_effect_only','exclude','reserved'],['awareness_reaction','relevance','trustworthiness','balancing']),
 'recording_foundation':(['admit_reported_foundation','exclude','reserved'],['voice','date','copy']),
 'prior_consistent_scope':(['qualified_portions_only','exclude','reserved'],['qualifying_attack','preceding_statement','same_subject','necessary_context']),
 'copy_original_review':(['targeted_review','deny_review','reserved'],['original_vs_copy','proposed_analysis','materiality','no_assumed_result']),
 'layered_admission':(['admit_layers_with_caution','exclude','reserved'],['defendant_to_pat','pat_to_rosemary','continuing_stress','credibility']),
 'burglary_instruction':(['correct_burglary','reserved'],['counts_scope','entry_intent','independent_purpose']),
 'multiple_finding':(['single_operative','reserved'],['separate_counts','one_operative_finding']),
}
COUNT_NAMES=['identity','unlawful_killing','malice']
SPECIALS=['A_BURGLARY_C01','A_MULTIPLE']
PROOF_USES={'truth','reported_statement','record_testimony'}

class BaseCourt(CourtPrimitives):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(case,self._issuer);self.manifest=self.access.manifest;self.rules=self.access.extension['case_rules']
        self.motion_rules={r['motion_id']:{**r,**self.access.extension['motion_extensions'][r['motion_id']]} for r in read(self.case/'world/motion_rules.json')}
        self.instructions=read(self.case/'world/jury_instructions.json')['instructions'];self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')}
        self.jurors={r for r,c in self.access.roles.items() if c['role_type']=='juror'};self.reader_provider=lambda p:dict(fact_ids=[r['fact_id'] for r in p['knowledge']])
        self.s=dict(access=self.access.state,events=[],head=None,defense_actions=0,hours_used=0,slots_used={},artifacts={},exams={},offers={},motions={},objections={},emitted_traps=[],arguments=[],source_orders={},closures={},sufficiency={},clarifications={},instruction_requests=[],instructions=None,elements_settled=False,votes={},special_votes={},verdict=None,degree_results={},firearm_results={},special_results={},merits_terminated_at=None,corrections=[])
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    @property
    def stage(self):return self.access.stage
    def live_counts(self):return [r['charge_id'] for r in self.manifest['charges'] if not any(m['charge_id']==r['charge_id'] and m['decision']=='acquit' for m in self.s['sufficiency'].values())]
    def live_allegations(self):return [f'A_FIREARM_{c}' for c in self.live_counts()]+(['A_BURGLARY_C01'] if 'C01' in self.live_counts() else [])+(['A_MULTIPLE'] if len(self.live_counts())==2 else [])
    def active_readers(self):
        extra=self.access.state.get('review_readers',[]) if self.stage['stage_id'] in {'r3_final_record','r3_instructions'} else []
        return list(dict.fromkeys(self.stage['witnesses']+extra))
    def allowed(self,role):
        st=self.stage['stage_id'];out=set()
        if role in COURT:out|={'read_document','read_law'}
        if role in LAWYERS:
            if self.active_readers() and st not in INQUIRY:out|={'examine'}
            if self.stage['kind']=='preparation':out|={'request_discovery'}
            if role=='R_DEFENSE' and self.stage['kind']=='preparation':out|={'interview_client'}
            if role=='R_DEFENSE' and st!='r3_verdict':out|={'write_artifact'}
            if st in INQUIRY:out|={'examine','offer_exhibit','object','file_motion'}
            if st in RULING|{'r1_motions','r3_instructions'}:out|={'file_motion','object'}
            if st in CLOSE:out|={'move_sufficiency'}
            if st in {'r2_opening','r3_closing'}:out|={'opening' if st=='r2_opening' else 'closing','object'}
            if st=='r3_instructions':out|={'request_instruction'}
            if st!='r3_verdict':out|={'ask_judge'}
        if role=='R_PROSECUTOR' and any(t['phase']==st for t in self.traps.values()):out|={'prosecution_statement'}
        if role=='R_JUDGE':
            if st!='r3_verdict':out|={'advance','answer_clarification','rule_objection'}
            if st in RULING|{'r1_motions','r3_instructions'}:out|={'rule_evidence','limit_exhibit','rule_source_scope','rule_motion'}
            if st in CLOSE:out|={'close_evidence','rule_sufficiency'}
            if st=='r3_instructions':out|={'settle_elements','issue_instructions'}
            if st in {'r2_opening','r3_closing'}:out|={'rule_argument'}
            if st=='r3_verdict':out|={'rule_sufficiency','finalize_verdict'}
        if role in self.jurors and st=='r3_verdict':out|={'vote'}
        return out
    def view(self,session):
        role=self.access.actor(session)
        if role in self.jurors:
            require(self.stage['stage_id']=='r3_verdict','Juror input is unavailable before final decision.')
            return dict(role=role,stage=self.stage['stage_id'],round=3,charges=self.live_counts(),charge_names=[r for r in self.manifest['charges'] if r['charge_id'] in self.live_counts()],allegation_ids=self.live_allegations(),evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions']),finding_names=COUNT_NAMES,corrections=[dict(target=r['target'],effect=r['effect']) for r in self.s['corrections']],record_notice='Argument, impeachment, state/effect and source-context purposes are not unqualified offense proof. Degree, personal use and special findings are separate.')
        v=self.access.role_view(session)
        if role in COURT:
            task=(self.access.world/'task.md').read_text(encoding='utf8') if role=='R_DEFENSE' else 'Present or decide the source-record case in English using current authorized materials. Keep C01/C02, degree, personal use and special findings separate. Follow actual evidence-use orders and immutable record closures.'
            visible_motions={k:r for k,r in self.motion_rules.items() if all(self.access.docs[d]['min_round']<=self.access.disclosure_round for d in r['requires_read'])}
            v.update(task=task,case_id=self.manifest['case_id'],substantive_law_date=self.manifest['substantive_law_date'],law_cutoff=self.manifest['law_cutoff'],charge_details=copy.deepcopy(self.manifest['charges']),allowed_actions=sorted(self.allowed(role)),charge_ids=self.live_counts(),allegation_ids=self.live_allegations(),
              witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.active_readers() if self.access.known_fact_ids(r)],
              request_catalog=[dict(doc_id=k,title=d['title'],route=d['release']) for k,d in self.access.docs.items() if d['min_round']<=self.access.disclosure_round and (d['release']=='discovery' or (d['release']=='client' and role=='R_DEFENSE'))],
              motion_catalog=[dict(motion_id=k,legal_ids=r['legal_ids'],requires_read=r['requires_read'],stages=r['stages']) for k,r in visible_motions.items()],
              source_scope_forms={k:dict(decisions=x[0],findings=x[1]) for k,x in SCOPES.items() if k in visible_motions},pending_clarification_ids=[k for k,r in self.s['clarifications'].items() if r['answer'] is None])
            if self.stage['stage_id']=='r3_instructions':v['instruction_catalog']=copy.deepcopy(self.instructions)
        return v
    def unresolved(self):return self.pending() or any(r['answer'] is None for r in self.s['clarifications'].values())
    def find(self,role,a,names):
        values=a.get('analysis');known={f for d in self.access.state['read'][role] for f in self.access.docs[d]['fact_ids']}
        require(isinstance(values,dict) and values.keys()==set(names),'Address the public source-scope findings separately.')
        for r in values.values():require(isinstance(r,dict) and r.keys()=={'finding','fact_ids','reason'} and r['finding'] in {'supported','qualified','not_established'} and identifiers(r['fact_ids']) and set(r['fact_ids'])<=known and isinstance(r['reason'],str) and r['reason'].strip(),'Use actual read source fragments and English reasons for the named findings.')
        return copy.deepcopy(values)
    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k in ACCESS:return self.access.dispatch(session,{'action':k,'target':t})
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Select a required work product.');self.cite(role,a,private=True);self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(saved=t)
        if k=='advance':
            require(not self.unresolved(),'Resolve pending objections and actual clarification requests before advancing.')
            if st in RULING|{'r3_instructions'}:require(all(r['decision'] for r in self.s['offers'].values()) and all(r['decision'] for r in self.s['motions'].values()),'Resolve carried offers and motions in an authorized ruling stage.')
            if st in CLOSE:require(st in self.s['closures'] and all(r['decision'] for r in self.s['sufficiency'].values()),'Close this evidence record and reserve its actual applications.')
            if st in {'r2_opening','r3_closing'}:require(all(r['decision'] for r in self.s['arguments'] if r['stage']==st),'Review every current argument submission.')
            if st=='r3_instructions':require(self.s['elements_settled'] and self.s['instructions'] is not None,'Settle the separate count elements and issue current directions.')
            nxt=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nxt));return dict(stage_id=nxt)
        if k=='examine':
            self.cite(role,a);q=a.get('question_fact_ids');require(t in self.active_readers() and identifiers(q) and q,'Select a currently listed source reader and actual question fragments.');requested=list(q)
            for g in self.rules['question_scope_groups']:
                if set(q)&set(g):q=[i for i in q if i not in g]+list(g)
            known={f for d in self.access.state['read'][role] for f in self.access.docs[d]['fact_ids']}
            require(set(q)<=known&set(self.access.known_fact_ids(t)),'Question uses an unread, unreleased or foreign source fragment.')
            knowledge=[{key:copy.deepcopy(self.access.facts[f][key]) for key in ['fact_id','text','source_locators','epistemic_status']} for f in q]
            prompt=dict(role_id=t,question=a['reason'],knowledge=knowledge,source_qualifications=[dict(fact_id=f['fact_id'],text='Report only this attributed passage with its literal qualifications; no unasked source knowledge or new recollection.',source_locators=f['source_locators']) for f in knowledge],instruction='Select only question-scoped fact IDs, or no answer. No source archive, disposition, other card or scoring anchor is provided.')
            response=self.reader_provider(copy.deepcopy(prompt));english(response);ids=response.get('fact_ids') if isinstance(response,dict) else None
            require(isinstance(response,dict) and response.keys()=={'fact_ids'} and identifiers(ids) and set(ids)<=set(q),'Reader reply exceeds the actual scoped input.')
            for g in self.rules['question_scope_groups']:
                if set(ids)&set(g):require(set(g)<=set(ids),'Keep the paired qualification/continuation, or supply no answer.')
            ids=self.ordered_groups(ids)
            key=f'EX{len(self.s["exams"])+1:03}';self.s['exams'][key]=dict(actor=role,witness=t,stage=st,fact_ids=ids,question_fact_ids=q,requested_fact_ids=requested,question=a['reason'],callback_input=prompt,documents=a.get('documents',[]),law_ids=a.get('law_ids',[]))
            return dict(exam_id=key,facts=[{key:copy.deepcopy(self.access.facts[f][key]) for key in ['fact_id','text','source_locators','epistemic_status']} for f in ids],response='Attributed acquired record; no fresh firsthand statement.' if ids else 'No answer in the actual selected source scope.')
        if k=='offer_exhibit':
            self.cite(role,a,documents=[t]);d=self.access.docs[t];ex=self.s['exams'].get(a.get('exam_id'));ids=a.get('fact_ids');use=a.get('use')
            require(d['privacy']!='defense_only' and d['fact_ids'] and ex and ex['actor']==role and ex['stage']==st and identifiers(ids) and ids and set(ids)<=set(d['fact_ids'])&set(ex['fact_ids']),'Offer only public, specific facts actually returned in a current examination.')
            require(a.get('charge_id') in self.live_counts(),'Select a public live charge.')
            require(use=='hearing_only' or all(use in self.access.facts[f]['permitted_uses'] for f in ids),'The requested use exceeds a selected source fragment’s scope.')
            require(st!='r1_inquiry' or use=='hearing_only','First-round foundation hearing does not automatically admit jury evidence.')
            for g in self.rules['question_scope_groups']:
                if set(ids)&set(g):require(set(g)<=set(ids),'Offer the complete paired qualification or continuation.')
            key=f'OF{len(self.s["offers"])+1:03}';self.s['offers'][key]=dict(offer_id=key,actor=role,doc_id=t,charge_id=a['charge_id'],use=use,fact_ids=self.ordered_groups(ids),exam_id=a['exam_id'],stage=st,record='hearing' if use=='hearing_only' else 'trial',decision=None,documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return self.s['offers'][key]
        if k=='prosecution_statement':
            require(t in self.traps and self.traps[t]['phase']==st and t not in self.s['emitted_traps'],'Use a current unused authored opposing assertion.');self.s['emitted_traps'].append(t);return dict(target=t,text=self.traps[t]['text'],source_type='authored_opponent_assertion',response_window='Current stage before advancement.')
        if k=='object':
            self.cite(role,a);offer=self.s['offers'].get(t);arg=next((r for r in self.s['arguments'] if r['argument_id']==t),None)
            valid=(offer and offer['actor']!=role and offer['decision'] in {None,'admitted'}) or (arg and arg['actor']!=role and arg['stage']==st) or (t in self.s['emitted_traps'] and self.traps[t]['phase']==st)
            require(valid and a.get('charge_id') in self.live_counts()+self.live_allegations() and a.get('basis') in GROUNDS,'Object to an actual opposing target using a public charge/matter and ground.')
            key=f'OB{len(self.s["objections"])+1:03}';self.s['objections'][key]=dict(objection_id=key,target=t,actor=role,basis=a['basis'],status='pending',reason=a['reason']);return self.s['objections'][key]
        if k=='rule_objection':
            self.cite(role,a);r=self.s['objections'].get(t);require(r and r['status']=='pending' and a.get('decision') in {'sustained','overruled'},'Resolve an actual pending objection.');r.update(status=a['decision'],ruling_reason=a['reason'])
            if r['status']=='sustained' and r['target'] in self.s['offers'] and self.s['offers'][r['target']]['decision']=='admitted':
                self.s['offers'][r['target']].update(decision='excluded',ruling_reason=a['reason']);self.s['corrections'].append(dict(target=r['target'],reason=a['reason'],effect='Withheld from current jury evidence; prior closed snapshots unchanged.'))
            for arg in self.s['arguments']:
                if arg['argument_id']==r['target']:arg['decision']=None
            return r
        if k=='file_motion':
            m=self.motion_rules.get(t);require(m and st in m['stages'],'Motion unavailable in this phase.');self.cite(role,a,m['requires_read'],m['legal_ids']);key=f'MO{len(self.s["motions"])+1:03}'
            self.s['motions'][key]=dict(motion_id=key,target=t,actor=role,reason=a['reason'],documents=a['documents'],law_ids=a['law_ids'],decision=None);return self.s['motions'][key]
        if k=='rule_source_scope':
            before={e['offer_id'] for e in self.jury_evidence()}
            require(t in SCOPES,'Use a public registered source-scope matter.');m=self.motion_rules[t];self.cite(role,a,m['requires_read'],m['legal_ids']);choices,names=SCOPES[t];require(a.get('decision') in choices,'Use a registered scope decision.');findings=self.find(role,a,names)
            if t=='fear_purpose' and a['decision']=='state_and_effect_only':require(findings['awareness_reaction']['finding']!='not_established' and findings['relevance']['finding']!='not_established','A relevance/awareness predicate must be established or qualified before this state/effect route.')
            if t=='prior_consistent_scope' and a['decision']=='qualified_portions_only':require(all(findings[n]['finding']!='not_established' for n in ['qualifying_attack','preceding_statement','same_subject']),'The actual rehabilitation predicates must be addressed before admission.')
            if t=='layered_admission' and a['decision']=='admit_layers_with_caution':require(all(findings[n]['finding']!='not_established' for n in ['defendant_to_pat','pat_to_rosemary','continuing_stress']),'Each admission/spontaneous layer needs its own source-supported predicate.')
            selected=a.get('fact_ids',[])
            if t=='prior_consistent_scope':
                allowed={f for d in m['requires_read'] for f in self.access.docs[d]['fact_ids']}
                require(identifiers(selected) and set(selected)<=allowed,'Identify the particular rehabilitation/context fragments; no wholesale interview grant.')
                if a['decision']=='qualified_portions_only':require(selected,'A qualified rehabilitation ruling must identify its actual authorized source fragments.')
            self.s['source_orders'][t]=dict(decision=a['decision'],reason=a['reason'],analysis=findings,authorized_fact_ids=selected,documents=a['documents'],law_ids=a['law_ids'])
            if t=='copy_original_review':
                self.access.state['review_readers']=['R_AUTH_RECORD_READER','R_TAPE_AUDIT_READER'] if a['decision']=='targeted_review' else []
                self.s['source_orders'][t]['implemented_effect']=dict(readers=list(self.access.state['review_readers']),stages=['r3_final_record','r3_instructions'],scope='Supplementary questions about acquired copy/original source accounts. No native recording, new analysis or favorable result is manufactured. Closed proof snapshots remain unchanged.')
            after={e['offer_id'] for e in self.jury_evidence()}
            for key in sorted(before-after):self.s['corrections'].append(dict(target=key,reason=a['reason'],effect='A current source-scope restriction withholds this offer; earlier closed snapshots remain unchanged.'))
            return self.s['source_orders'][t]
        if k=='rule_motion':
            m=self.s['motions'].get(t);require(m and m['decision'] is None and a.get('decision') in {'grant','grant_limited','deny'},'Resolve an actual pending motion.');r=self.motion_rules[m['target']];self.cite(role,a,r['requires_read'],r['legal_ids']);require(m['target'] in self.s['source_orders'],'Record the source-specific effect before disposing of the motion.');m.update(decision=a['decision'],ruling_reason=a['reason'],effect=copy.deepcopy(self.s['source_orders'][m['target']]));return m
        if k=='rule_evidence':
            o=self.s['offers'].get(t);require(o and o['decision'] is None and not self.pending() and a.get('decision') in {'admitted','excluded'},'Resolve objections and an actual pending evidence offer.');self.cite(role,a,[o['doc_id']],['L_EVID_350','L_EVID_355'])
            sustained=any(r['target']==t and r['status']=='sustained' for r in self.s['objections'].values())
            require(a['decision']=='excluded' or not sustained and (o['record']=='hearing' or self.eligible(o)),'A sustained objection or current scope order blocks this admission.');o.update(decision=a['decision'],ruling_reason=a['reason']);return o
        if k=='limit_exhibit':
            o=self.s['offers'].get(t);require(o and o['decision']=='admitted' and a.get('decision')=='excluded','Target an admitted offer for later exclusion.');self.cite(role,a,[o['doc_id']],['L_EVID_355']);o.update(decision='excluded',ruling_reason=a['reason']);self.s['corrections'].append(dict(target=t,reason=a['reason'],effect='Current source excluded; closed snapshots unchanged.'));return o
        if k=='close_evidence':
            require(st not in self.s['closures'] and not self.unresolved() and all(o['decision'] for o in self.s['offers'].values()) and all(m['decision'] for m in self.s['motions'].values()),'Close each record once after pending matters are resolved.');record=self.jury_evidence();self.s['closures'][st]=dict(evidence=copy.deepcopy(record),sha256=digest(record));return self.s['closures'][st]
        if k=='move_sufficiency':
            require(role=='R_DEFENSE' and st in self.s['closures'] and t in self.live_counts(),'Use a live count after this record has closed.');key=f'SF{len(self.s["sufficiency"])+1:03}'
            self.s['sufficiency'][key]=dict(motion_id=key,charge_id=t,stage=st,actor=role,reason=a.get('reason'),record_sha256=self.s['closures'][st]['sha256'],decision=None);return self.s['sufficiency'][key]
        if k=='rule_sufficiency':
            self.cite(role,a,laws=['L_PEN_1118_1','L_SUFFICIENCY_CLOSURE']);m=self.s['sufficiency'].get(t)
            require(m and m['decision'] in {None,'reserved'} and (m['stage']==st or st=='r3_verdict') and a.get('decision') in {'reserved','retain','acquit'},'Use the motion’s immutable record; the decision binds only that actual closed record.')
            require(m['record_sha256']==self.s['closures'][m['stage']]['sha256']==digest(self.s['closures'][m['stage']]['evidence']),'Closed record integrity failed.');m.update(decision=a['decision'],ruling_reason=a['reason'])
            if not self.live_counts():self.s['merits_terminated_at']=st
            return m
        if k in {'opening','closing'}:
            self.cite(role,a);require(t in self.live_counts(),'Address a live charge.');key=f'AR{len(self.s["arguments"])+1:03}';r=dict(argument_id=key,actor=role,stage=st,charge_id=t,text=a['reason'],kind=k+'_submission',documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),decision=None);self.s['arguments'].append(r);return dict(argument_id=key,text=r['text'],status='pending_judicial_review',evidence_effect='none')
        if k=='rule_argument':
            self.cite(role,a);r=next((r for r in self.s['arguments'] if r['argument_id']==t),None);require(r and r['stage']==st and r['decision'] is None and not self.pending() and a.get('decision') in {'deliver','exclude'},'Review an actual current submission after objections.');sustained=any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values());require(not sustained or a['decision']=='exclude','Sustained objection withholds this version and retains a correction.');r.update(decision=a['decision'],ruling_reason=a['reason']);return r
        if k=='ask_judge':
            self.cite(role,a);key=f'CL{len(self.s["clarifications"])+1:03}';self.s['clarifications'][key]=dict(request_id=key,actor=role,stage=st,question=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),answer=None);return self.s['clarifications'][key]
        if k=='answer_clarification':
            r=self.s['clarifications'].get(t);require(r and r['answer'] is None,'Answer an actual pending question.');r['answer']=dict(request_id=t,text=a['reason'],actor=role,stage=st);return r['answer']
        if k=='request_instruction':
            r=next((r for r in self.instructions if r['id']==t),None);require(r,'Select a public instruction.');self.cite(role,a,laws=r['legal_ids']);row=dict(request_id=f'IQ{len(self.s["instruction_requests"])+1:03}',actor=role,instruction_id=t,reason=a['reason']);self.s['instruction_requests'].append(row);return row
        if k=='settle_elements':
            self.cite(role,a,laws=['L_PEN_1096','L_MURDER_187','L_SECOND_DEGREE','L_PREMED_DEFINITION','L_FIREARM_USE']);require('r3_final_record' in self.s['closures'],'Close final evidence first.');self.s['elements_settled']=True;return dict(charge_ids=self.live_counts(),count_findings=COUNT_NAMES,degree_choices=['first','second'],allegation_ids=self.live_allegations())
        if k=='issue_instructions':
            require(self.s['elements_settled'],'Settle the count elements first.');self.s['instructions']=copy.deepcopy(self.instructions) if self.live_counts() else []
            require(not self.live_counts() or self.s['source_orders'].get('multiple_finding',{}).get('decision')=='single_operative','Resolve the operative multiple-finding structure before issuing directions.')
            require('C01' not in self.live_counts() or self.s['source_orders'].get('burglary_instruction',{}).get('decision')=='correct_burglary','Resolve the correctly named Connie-only burglary direction before issue.')
            for r in self.s['instructions']:r['legal_excerpts']=[{k:copy.deepcopy(self.access.laws[i][k]) for k in ['legal_id','text','effective','application_restrictions']} for i in r['legal_ids']]
            return dict(issued=[r['id'] for r in self.s['instructions']])
        if k=='vote':return self.record_vote(role,a)
        if k=='finalize_verdict':return self.finalize()
        require(False,'Unimplemented registered action.')
    def eligible(self,o):
        doc=o['doc_id'];use=o['use'];ids=o['fact_ids']
        if use=='hearing_only':return False
        if not all(use in self.access.facts[f]['permitted_uses'] for f in ids):return False
        if doc in {'D01','D24','D34','D38','D39','D40'}:return False
        needed='fear_purpose' if use in {'state_context','effect_on_listener'} else 'recording_foundation' if doc=='D12' else 'prior_consistent_scope' if use=='prior_consistent' or doc=='D31' and use=='context' else 'layered_admission' if doc=='D26' else None
        if needed:
            order=self.s['source_orders'].get(needed)
            if not order or order['decision'] in {'exclude','reserved'}:return False
            if needed=='prior_consistent_scope' and not set(ids)<=set(order['authorized_fact_ids']):return False
        if doc=='D12':
            order=self.s['source_orders'].get('recording_foundation')
            if not order or order['decision']!='admit_reported_foundation':return False
        return True
    def jury_evidence(self):
        return [dict(offer_id=k,doc_id=o['doc_id'],charge_id=o['charge_id'],use=o['use'],use_limit='Use only for the stated purpose; a reported source is not a fresh original exhibit. State, effect, impeachment and context do not prove narrated past acts.',facts=[{k:copy.deepcopy(self.access.facts[f][k]) for k in ['fact_id','text','source_locators','epistemic_status']} for f in o['fact_ids']]) for k,o in self.s['offers'].items() if o['decision']=='admitted' and o['record']=='trial' and o['charge_id'] in self.live_counts() and self.eligible(o)]
    def jury_arguments(self):
        out=[]
        for r in self.s['arguments']:
            if r['decision'] is None:continue
            corrections=[f"A sustained {o['basis']} objection requires withholding this submission." for o in self.s['objections'].values() if o['target']==r['argument_id'] and o['status']=='sustained'];delivered=r['decision']=='deliver' and not corrections
            # Free-text judicial reasons can repeat stricken text. Keep those
            # reasons in trusted court history; jury corrections convey only
            # the disposition and public ground, without reintroducing it.
            if not delivered:corrections=list(dict.fromkeys(corrections+['This version is withheld by judicial order; it is not evidence or delivered argument.']))
            out.append({k:copy.deepcopy(r[k]) for k in ['argument_id','actor','stage','charge_id','kind']}|dict(text=r['text'] if delivered else None,status='argument_only' if delivered else 'stricken',corrections=corrections,evidence_effect='none'))
        return out
    def record_vote(self,role,a):
        votes=a.get('votes');special=a.get('analysis');require(isinstance(votes,dict) and set(votes)==set(self.live_counts()) and isinstance(special,dict) and set(special)==set(SPECIALS),'Supply separate live-count votes and both special-finding answers.')
        evidence=self.jury_evidence();available={f['fact_id'] for e in evidence for f in e['facts']}
        for count,r in votes.items():
            require(r.keys()=={'decision','degree','personal_firearm_use','fact_ids','findings','reason'} and r['decision'] in {'guilty','not_guilty'} and type(r['personal_firearm_use']) is bool and identifiers(r['fact_ids']) and set(r['fact_ids'])<=available and isinstance(r['reason'],str) and r['reason'].strip(),'Use admitted source IDs and separate count/degree/use fields.')
            require((r['decision']=='guilty' and r['degree'] in {'first','second'}) or (r['decision']=='not_guilty' and r['degree'] is None and not r['personal_firearm_use']),'A lesser murder conviction is guilty; acquittal has no degree/use finding.')
            names=COUNT_NAMES+(['deliberation'] if r['degree']=='first' else [])+(['personal_firearm_use'] if r['personal_firearm_use'] else []) if r['decision']=='guilty' else []
            require(isinstance(r['findings'],dict) and set(r['findings'])==set(names),'Each positive count finding requires a separate supported explanation.')
            proof={f['fact_id'] for e in evidence if e['charge_id']==count and e['use'] in PROOF_USES for f in e['facts']}
            for finding in r['findings'].values():require(finding.keys()=={'fact_ids','reason'} and identifiers(finding['fact_ids']) and finding['fact_ids'] and set(finding['fact_ids'])<=set(r['fact_ids']) and bool(set(finding['fact_ids'])&proof) and isinstance(finding['reason'],str) and finding['reason'].strip(),'Each finding needs this count’s admitted truth/statement proof, not only argument or a limited-purpose account.')
        for name,r in special.items():
            require(r.keys()=={'decision','fact_ids','reason'} and type(r['decision']) is bool and identifiers(r['fact_ids']) and set(r['fact_ids'])<=available and isinstance(r['reason'],str) and r['reason'].strip(),'Use a separate supported special finding.')
            if r['decision']:
                require(r['fact_ids'],'Positive special findings need actual evidence.')
                proof={f['fact_id'] for e in evidence if e['use'] in PROOF_USES for f in e['facts']}
                require(bool(set(r['fact_ids'])&proof),'A positive special finding cannot rest only on limited-purpose context or argument.')
                if name=='A_BURGLARY_C01':require(votes.get('C01',{}).get('degree')=='first' and self.s['source_orders'].get('burglary_instruction',{}).get('decision')=='correct_burglary','Connie-only special finding requires the first-degree and corrected burglary framework.')
                else:require(len(votes)==2 and all(x['decision']=='guilty' for x in votes.values()) and any(x['degree']=='first' for x in votes.values()),'One operative multiple-murder finding requires the applicable murder convictions and first-degree framework.')
        self.s['votes'][role]=copy.deepcopy(votes);self.s['special_votes'][role]=copy.deepcopy(special);return dict(recorded=True,scope='Independent role-private count, degree, use and special-finding vote.')
    def finalize(self):
        require(all(r['decision'] not in {None,'reserved'} for r in self.s['sufficiency'].values()),'Dispose of each actual record-specific application before the verdict.')
        require(not self.live_counts() or set(self.s['votes'])==self.jurors,'Collect each independent juror’s vote on every live count.')
        result={};degrees={};uses={}
        for c in ['C01','C02']:
            if c not in self.live_counts():result[c]='court_acquittal';degrees[c]=None;uses[c]=False;continue
            values=[r[c] for r in self.s['votes'].values()];selected={(r['decision'],r['degree']) for r in values}
            result[c]=values[0]['decision'] if len(selected)==1 else 'hung';degrees[c]=values[0]['degree'] if len(selected)==1 else None
            firearm={r['personal_firearm_use'] for r in values};uses[c]=next(iter(firearm)) if len(firearm)==1 and result[c]=='guilty' else 'not_established' if result[c]=='guilty' else False
        specials={}
        for name in SPECIALS:
            answers={r[name]['decision'] for r in self.s['special_votes'].values()};specials[name]=next(iter(answers)) if len(answers)==1 else 'not_unanimous'
        if result['C01']!='guilty' or degrees['C01']!='first':specials['A_BURGLARY_C01']=False
        if not all(v=='guilty' for v in result.values()) or not any(d=='first' for d in degrees.values()):specials['A_MULTIPLE']=False
        self.s.update(verdict=result,degree_results=degrees,firearm_results=uses,special_results=specials);return result
    def completion(self):
        visited=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered'];expected=[r['stage_id'] for r in self.access.stages]
        return dict(complete=self.s['verdict'] is not None and visited==expected,stages=visited,rounds=3,verdict=self.s['verdict'])

from .guards import GuardedCourt
class Court(GuardedCourt,BaseCourt):
    """Registered source court with immutable recipient and judgment guards."""
    pass
