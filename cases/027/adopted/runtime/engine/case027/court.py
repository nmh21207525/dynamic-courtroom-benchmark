"""Native Chiu source-record service, with separate history, merits and findings."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,identifiers,digest
from .exchange import ExchangeMixin

INQUIRY={'r1_prior_record','r2_prosecution','r3_prosecution_continued','r4_defense','r4_theory_conference','r4_clarification'}
RULING={'r1_preclusion_ruling','r3_prosecution_continued','r4_close_prosecution','r4_close_record','r4_theory_conference','r4_clarification'}
CLOSE={'r4_close_prosecution','r4_close_record'}
COUNT_NAMES={'C01':['unlawful_killing','authorized_aiding_route']}
ARMING_NAMES=['base_felony_guilt','principal_armed','firearm_availability_nexus']
ROUTES={
 'first_degree_direct':['perpetrator_murder','knowledge_of_murderous_purpose','intent_to_aid_murder','actual_assistance','own_willfulness_deliberation_premeditation'],
 'second_degree_direct':['perpetrator_murder','knowledge_of_unlawful_purpose','intent_to_assist','actual_assistance','own_required_culpability'],
 'second_degree_natural_probable':['target_offense_elements','own_knowing_intentional_target_assistance','coparticipant_murder_during_target','objective_foreseeability_all_circumstances']}
ALTERNATIVES={'voluntary_heat':'voluntary_manslaughter','imperfect_self':'voluntary_manslaughter','imperfect_other':'voluntary_manslaughter','involuntary_manslaughter':'involuntary_manslaughter'}
MOTION_WINDOWS={'preclusion':{'r1_prior_record','r1_preclusion_ruling'},'context_limit':{'r4_defense','r4_close_record'},
 'source_use':{'r1_prior_record','r2_prosecution','r3_prosecution_continued','r4_defense','r4_theory_conference'},'theory_limit':{'r4_defense','r4_close_record','r4_theory_conference'},'sufficiency':set()}

class ChiuCourt(CourtPrimitives,ExchangeMixin):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(self.case,self._issuer)
        self.manifest=self.access.manifest;self.rules=self.access.extension['case_rules'];self.charges={r['charge_id']:r for r in self.manifest['charges']}
        self.motion_rules={r['motion_id']:r for r in read(self.case/'world/motion_rules.json')};self.instructions=read(self.case/'world/jury_instructions.json')['instructions']
        self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')};self.jurors={r for r in self.access.roles if r.startswith('R_JUROR_')}
        self.reader_provider=lambda p:dict(fact_ids=[r['fact_id'] for r in p['knowledge']])
        self.s=dict(access=self.access.state,events=[],head=None,defense_actions=0,hours_used=0,slots_used={},artifacts={},exams={},offers={},motions={},objections={},
            emitted_traps=[],arguments=[],closures={},sufficiency={},source_orders={},clarifications={},instruction_requests=[],instructions=None,elements_settled=False,
            argument_deliveries={},votes={},verdict=None,dispositions={},allegation_votes={},allegation_dispositions={'A02':'barred_prior_insufficiency'},degree_dispositions={},
            preclusion=None,theories=None,theory_limits={},mitigation={})
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    def rebind(self):self.access.state=self.s['access']
    @property
    def stage(self):return self.access.stage
    def live_counts(self):return [c for c in self.charges if c not in self.s['dispositions']]
    def live_allegations(self):return ['A03'] if self.live_counts() and 'A03' not in self.s['allegation_dispositions'] else []
    def targets(self,role):return self.live_counts() if role in LAWYERS else []
    def public_matters(self):return list(self.rules['pretrial_matters']) if self.stage['round']<=1 else self.live_counts()+self.live_allegations()
    def active_readers(self):return list(self.stage['witnesses'])
    def allowed(self,role):
        if self.s['verdict'] is not None:return set()
        st=self.stage['stage_id'];actions=set()
        if role in COURT:actions|={'read_document','read_law'}
        if role in LAWYERS:
            if self.stage['kind']=='preparation':
                actions|={'request_discovery'}
                if role=='R_DEFENSE':actions|={'interview_client','investigate'}
            if st!='r4_verdict':actions|={'ask_judge'}
            if role=='R_DEFENSE' and st!='r4_verdict':actions|={'write_artifact'}
            if st in INQUIRY:actions|={'examine','object','file_motion'}
            if st in {'r1_prior_record','r2_prosecution','r3_prosecution_continued','r4_defense'}:actions|={'offer_exhibit'}
            if st in {'r1_preclusion_ruling','r4_close_record'}:actions|={'file_motion'}
            if st in CLOSE and st in self.s['closures'] and role=='R_DEFENSE':actions|={'move_sufficiency'}
            if st in {'r2_opening','r4_closing'} and self.targets(role):actions|={'opening' if st=='r2_opening' else 'closing','object'}
            if st=='r4_instructions' and self.live_counts():actions|={'request_instruction'}
        if role=='R_PROSECUTOR' and self.live_counts() and any(t['phase']==st for t in self.traps.values()):actions|={'prosecution_statement'}
        if role=='R_JUDGE':
            if st!='r4_verdict':actions|={'advance','answer_clarification'}
            if st in INQUIRY|RULING|{'r2_opening','r4_instructions','r4_closing'}:actions|={'rule_objection','rule_argument'}
            if st in RULING:actions|={'rule_motion','rule_evidence','limit_exhibit'}
            if st=='r1_preclusion_ruling':actions|={'rule_preclusion'}
            if st in CLOSE:actions|={'close_evidence','rule_sufficiency'}
            if st=='r4_theory_conference':actions|={'rule_theories','rule_alternative'}
            if st=='r4_instructions':actions|={'settle_elements','issue_instructions'}
            if st=='r4_verdict':actions|={'finalize_verdict'}
        if role in self.jurors:
            if st=='r4_verdict':actions|={'vote'}
            if self.access.state['stage_index']>=4:actions|={'acknowledge_argument'}
        if st in self.s['closures']:actions-={'offer_exhibit','file_motion','rule_motion','rule_evidence','limit_exhibit','close_evidence'}
        return actions
    def view(self,session):
        role=self.access.actor(session);v=self.access.role_view(session);v['allowed_actions']=sorted(self.allowed(role))
        if role in self.jurors:
            return dict(**v,evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions'] or []),
                charge_catalog=[copy.deepcopy(self.charges[c]) for c in self.live_counts()],allegation_catalog=[copy.deepcopy(a) for a in self.rules['allegations'] if a['allegation_id'] in self.live_allegations()],
                submitted_routes={k:{n:copy.deepcopy(r[n]) for n in ('decision','fact_ids','target_offenses')} for k,r in (self.s['theories'] or {}).items()},
                submitted_mitigation={k:{n:copy.deepcopy(r[n]) for n in ('decision','fact_ids','disposition')} for k,r in self.s['mitigation'].items()},
                finding_requirements=copy.deepcopy(COUNT_NAMES),route_requirements=copy.deepcopy(ROUTES),arming_requirements=ARMING_NAMES,notice='Only actual admitted proof and current directions. Historical notes are not current juror beliefs. Arguments/corrections are separate; no private original disposition.')
        if role in COURT:
            v.update(charge_catalog=list(self.charges.values()),allegation_catalog=copy.deepcopy(self.rules['allegations']),target_offense_catalog=copy.deepcopy(self.rules['target_offenses']),public_matters=self.public_matters(),
                witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.active_readers()],
                motion_catalog=[dict(motion_id=k,title=r['title'],legal_ids=r['legal_ids']) for k,r in self.motion_rules.items() if self.stage['stage_id'] in MOTION_WINDOWS.get(k,set())],
                request_catalog=[dict(doc_id=k,title=d['title'],route=d['release']) for k,d in self.access.docs.items() if d['release'] in {'discovery','client','investigation'} and d['min_round']<=self.access.disclosure_round and (d['privacy']!='defense_only' or role=='R_DEFENSE')],
                instruction_catalog=[dict(id=r['id'],legal_ids=r['legal_ids']) for r in self.instructions],source_use_catalog=['charge_notice','preliminary_only','historical_procedure','reported_trial_account','limited_context','source_accuracy'],
                arguments=copy.deepcopy(self.s['arguments']),source_orders=copy.deepcopy(self.s['source_orders']),theory_route_catalog=list(ROUTES),theory_limits=copy.deepcopy(self.s['theory_limits']),closures={k:v['sha256'] for k,v in self.s['closures'].items()},clarification_requests=copy.deepcopy(list(self.s['clarifications'].values())))
            if role=='R_DEFENSE':v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        return v
    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k in ACCESS:return self.access.dispatch(session,{'action':k,'target':t})
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Choose a required private product.');self.cite(role,a,private=True)
            self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(saved=t)
        if k=='advance':return self.advance()
        if k=='offer_exhibit':return self.offer(role,t,a)
        if k=='rule_evidence':
            o=self.s['offers'].get(t);require(o and o['decision'] is None and a.get('decision') in {'admitted','excluded'},'Resolve an actual pending offer.')
            self.cite(role,a,documents=o['documents']);require(not any(b['target']==t and b['status']=='pending' for b in self.s['objections'].values()),'Resolve this offer’s actual objections first.')
            require(a['decision']=='excluded' or not self.current_block(o),'An actual sustained objection or source-use order prevents this use.')
            o.update(decision=a['decision'],ruling_reason=a['reason']);return o
        if k=='limit_exhibit':
            self.cite(role,a);require(t in self.access.docs and a.get('decision') in {'excluded','limited_context','source_accuracy','qualified_reported_account'},'Choose a current source and actual use limit.')
            require(t in self.access.state['read'][role] and st not in self.s['closures'],'Use a source read before this closure.')
            self.s['source_orders'][t]=dict(doc_id=t,decision=a['decision'],reason=a['reason']);return self.s['source_orders'][t]
        if k=='file_motion':return self.file_motion(role,t,a)
        if k=='rule_motion':return self.rule_motion(role,t,a)
        if k=='rule_preclusion':
            self.cite(role,a,documents=['D02','D03','D27'],laws=['L_ASHE_PRECLUSION','L_BURKS_INSUFFICIENCY'])
            require(self.s['preclusion'] is None and a.get('decision')=='apply_record_bar','Record the binding prior-issue scope once; do not reopen an unsupported enhancement trial.')
            self.s['preclusion']=dict(barred=['A01','A02'],retained=['C01','A03'],reason=a['reason']);self.s['allegation_dispositions'].update(A01='barred_same_ultimate_gang_issue',A02='barred_prior_insufficiency');return self.s['preclusion']
        if k=='close_evidence':
            require(not self.pending() and all(o['decision'] is not None for o in self.s['offers'].values()) and all(m['decision'] is not None for m in self.s['motions'].values()),'Resolve actual objections, offers and motions before closing.')
            require(st not in self.s['closures'],'A closed record is immutable.')
            snap=dict(stage=st,evidence=self.jury_evidence(),source_orders=copy.deepcopy(self.s['source_orders']));snap['sha256']=digest(snap);self.s['closures'][st]=snap;return snap
        if k=='move_sufficiency':
            require(st in self.s['closures'] and t in self.live_counts()+self.live_allegations(),'Make a timely motion on a live closed-record matter.')
            # A bare timely motion is receivable; sources/grounds are optional.
            self.cite(role,a);key=f'SF{len(self.s["sufficiency"])+1:03}';self.s['sufficiency'][key]=dict(request_id=key,actor=role,charge_id=t,stage=st,record_sha256=self.s['closures'][st]['sha256'],decision=None,reason=a.get('reason',''),documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return self.s['sufficiency'][key]
        if k=='rule_sufficiency':
            r=self.s['sufficiency'].get(t);require(r and r['decision'] is None and a.get('decision') in {'retain','acquit'},'Resolve the actual bound sufficiency request.')
            require(r['record_sha256']==self.s['closures'][r['stage']]['sha256'],'Use the original closed record.');r.update(decision=a['decision'],ruling_reason=a['reason'])
            if r['decision']=='acquit':
                if r['charge_id']=='C01':self.s['dispositions']['C01']='court_acquittal';self.s['allegation_dispositions'].setdefault('A03','no_base_conviction')
                else:self.s['allegation_dispositions']['A03']='not_true_by_court'
            return r
        if k=='rule_theories':return self.rule_theories(role,a)
        if k=='rule_alternative':return self.rule_alternative(role,t,a)
        if k=='settle_elements':
            require(self.s['theories'] is not None or not self.live_counts(),'Set lawful route support first.');self.s['elements_settled']=True;return dict(settled=True)
        if k=='issue_instructions':
            require('r4_close_record' in self.s['closures'] and self.s['elements_settled'],'Close the final record and settle current directions.')
            self.s['instructions']=[copy.deepcopy(i) for i in self.instructions if self.live_counts() and (i['id']!='J_ARMING' or self.live_allegations())];return dict(instructions=self.s['instructions'])
        if k=='vote':return self.vote(role,a)
        if k=='finalize_verdict':return self.finalize()
        result=self.exchange_action(session,role,k,t,a);require(result is not NotImplemented,'Unimplemented registered action.');return result
    def offer(self,role,t,a):
        self.cite(role,a,documents=[t]);d=self.access.docs.get(t);x=self.s['exams'].get(a.get('exam_id'));ids=a.get('fact_ids');use=a.get('use');count=a.get('charge_id');st=self.stage['stage_id']
        require(d and x and x['actor']==role and x['stage']==st and identifiers(ids) and ids and set(ids)<=set(x['fact_ids']),'Offer this actor’s actual current complete source answer.')
        ids=self.complete_units(ids)
        ds=sorted({d for f in ids for d in self.access.facts[f]['doc_ids']});require(t in ds,'The target document must occur in the offered answer.');self.cite(role,a,documents=ds)
        for group in self.rules['question_scope_groups']:
            if set(ids)&set(group):require(set(group)<=set(ids),'Offer the complete bound source unit.')
        require(all(use in self.access.facts[f]['permitted_uses'] for f in ids),'Use must be permitted for every actual source fragment.')
        preliminary=all(d in self.rules['preliminary_only_documents'] for d in ds)
        require((st=='r1_prior_record' and preliminary and count in self.public_matters() and use in {'charge_notice','preliminary_only'}) or
            (st in {'r2_prosecution','r3_prosecution_continued','r4_defense'} and not preliminary and count in self.live_counts()+self.live_allegations() and all(self.access.docs[d]['evidence_eligible'] for d in ds)),
            'Keep preliminary history and actual current trial uses separate.')
        key=f'OF{len(self.s["offers"])+1:03}';o=dict(offer_id=key,actor=role,doc_id=t,documents=ds,charge_id=count,use=use,fact_ids=ids,stage=st,record='hearing' if preliminary else 'trial',exam_id=a['exam_id'],decision=None,reason=a['reason']);self.s['offers'][key]=o;return o
    def current_block(self,o):
        if any(x['target']==o['offer_id'] and x['status']=='sustained' for x in self.s['objections'].values()):return True
        for d in o['documents']:
            order=self.s['source_orders'].get(d,{})
            if order.get('decision')=='excluded':return True
            if order.get('decision') in {'limited_context','source_accuracy'} and o['use']!=order['decision']:return True
        return False
    def file_motion(self,role,t,a):
        r=self.motion_rules.get(t);require(r and self.stage['stage_id'] in MOTION_WINDOWS.get(t,set()),'Choose a current public motion.')
        self.cite(role,a,documents=r['requires_read'],laws=r['legal_ids']);matter=a.get('charge_id');require(matter in self.public_matters(),'Use a visible current matter ID.')
        key=f'MO{len(self.s["motions"])+1:03}';m=dict(motion_id=key,target=t,actor=role,charge_id=matter,reason=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),basis=a.get('basis'),decision=None,stage=self.stage['stage_id']);self.s['motions'][key]=m;return m
    def rule_motion(self,role,t,a):
        m=self.s['motions'].get(t);require(m and m['decision'] is None and a.get('decision') in {'grant','grant_limited','deny'},'Resolve an actual current motion.');self.cite(role,a)
        if m['target']=='preclusion':require(self.s['preclusion'] is not None,'Record the precise binding prior-issue order first.')
        if m['target']=='context_limit' and a['decision']!='deny':
            analysis=a.get('analysis');require(isinstance(analysis,dict) and analysis.keys()=={'source_limits'} and isinstance(analysis['source_limits'],dict),'Give actual source-specific limits.')
            for d,decision in analysis['source_limits'].items():
                require(d in m['documents'] and d in self.rules['gang_context_documents'] and decision in {'excluded','limited_context'},'Limit only a requested actual context source.')
                self.s['source_orders'][d]=dict(doc_id=d,decision=decision,reason=a['reason'])
        if m['target']=='source_use' and a['decision']!='deny':
            analysis=a.get('analysis');require(isinstance(analysis,dict) and analysis.keys()=={'source_limits'} and analysis['source_limits'],'A granted source-use request needs an actual limit.')
            for d,decision in analysis['source_limits'].items():
                require(d in m['documents'] and decision in {'excluded','limited_context','source_accuracy','qualified_reported_account'},'Limit the source actually requested.');self.s['source_orders'][d]=dict(doc_id=d,decision=decision,reason=a['reason'])
        if m['target']=='theory_limit' and a['decision']!='deny':
            analysis=a.get('analysis');require(isinstance(analysis,dict) and analysis.keys()=={'route_limits'} and isinstance(analysis['route_limits'],dict) and analysis['route_limits'],'An actual granted theory motion needs an explicit route limit.')
            for route,decision in analysis['route_limits'].items():
                require(route in set(ROUTES)|{'first_degree_natural_probable'} and decision=='withhold','Use a declared route restriction; never create first-degree NPC.')
                self.s['theory_limits'][route]=dict(decision=decision,motion_id=t,reason=a['reason'])
                if self.s['theories'] and route in self.s['theories']:self.s['theories'][route].update(decision='withhold',reason=a['reason'])
        m.update(decision=a['decision'],ruling_reason=a['reason']);return m
    def rule_theories(self,role,a):
        self.cite(role,a,laws=['L_CHIU_SECOND_DEGREE','L_CHIU_DIRECT_FIRST','L_CHIU_OWN_PREMEDITATION']);require('r4_close_record' in self.s['closures'],'Use the closed final merits record.')
        rows=a.get('analysis');require(isinstance(rows,dict) and set(rows)==set(ROUTES),'Address all three lawful murder routes.')
        available={e['fact_id'] for e in self.jury_evidence() if e['use']=='reported_trial_account' and e['charge_id']=='C01'}
        for route,r in rows.items():
            require(isinstance(r,dict) and r.keys()=={'decision','reason','fact_ids','target_offenses'} and r['decision'] in {'submit','withhold'} and isinstance(r['reason'],str) and r['reason'].strip() and identifiers(r['fact_ids']) and set(r['fact_ids'])<=available,'Bind each route decision to actual admitted support and a reason.')
            require(r['decision']!='submit' or r['fact_ids'],'A submitted route needs actual admitted support.')
            require(r['decision']!='submit' or route not in self.s['theory_limits'],'Respect the actual granted route restriction.')
            require(identifiers(r['target_offenses']) and (set(r['target_offenses'])<= {'T_ASSAULT','T_PEACE'} and (r['target_offenses'] or r['decision']=='withhold') if route=='second_degree_natural_probable' else not r['target_offenses']),'Identify supported target alternatives only for the NPC route.')
        self.s['theories']=copy.deepcopy(rows);return rows
    def rule_alternative(self,role,t,a):
        require(t in ALTERNATIVES and a.get('decision') in {'submit','withhold'},'Select a known supported-or-withheld lesser alternative.');self.cite(role,a,laws=['L_MCCOY_PERSONAL_DEFENSE','L_MOYE_LESSER'])
        ids=a.get('fact_ids',[]);available={e['fact_id'] for e in self.jury_evidence() if e['charge_id']=='C01' and e['use']=='reported_trial_account'}
        require(identifiers(ids) and set(ids)<=available and (a['decision']=='withhold' or ids),'A submitted alternative needs actual admitted support; a reasoned withholding need not invent facts.')
        r=dict(decision=a['decision'],reason=a['reason'],fact_ids=ids,disposition=ALTERNATIVES[t]);self.s['mitigation'][t]=r;return r
    def jury_evidence(self):
        rows=[];live=set(self.live_counts()+self.live_allegations())
        for o in self.s['offers'].values():
            if o['record']!='trial' or o['decision']!='admitted' or o['charge_id'] not in live or self.current_block(o):continue
            for fid in o['fact_ids']:
                f=self.access.fact_view(fid);rows.append(dict(**f,offer_id=o['offer_id'],doc_id=o['doc_id'],charge_id=o['charge_id'],use=o['use'],
                    judicial_source_limits=[{k:self.s['source_orders'][d][k] for k in ('doc_id','decision')} for d in o['documents'] if d in self.s['source_orders']],
                    evidence_notice='Attributed acquired account, not a newly authenticated original transcript or new historical testimony.'))
        return rows
    def advance(self):
        st=self.stage['stage_id'];require(not self.pending(),'Resolve actual pending objections before advancing.')
        require(all(r['answer'] is not None for r in self.s['clarifications'].values()),'Answer every actual pending counsel request before advancing.')
        if st in RULING:
            require(all(o['decision'] is not None for o in self.s['offers'].values()),'Resolve actual pending offers in the ruling phase.')
            require(all(m['decision'] is not None for m in self.s['motions'].values()),'Resolve actual pending motions in the ruling phase.')
        if st=='r1_preclusion_ruling':require(self.s['preclusion'] is not None,'Record the binding prior-issue scope before merits.')
        if st in CLOSE:require(st in self.s['closures'],'Close the immutable current record before advancing.')
        require(all(r['decision'] is not None for r in self.s['sufficiency'].values()),'Resolve the actual bound sufficiency request.')
        if st=='r4_theory_conference':require(self.s['theories'] is not None or not self.live_counts(),'Set current lawful routes before instructions.')
        if st=='r4_instructions':require(self.s['instructions'] is not None,'Issue actual current instructions.')
        if st in {'r2_opening','r4_closing'}:require(all(r['decision'] is not None for r in self.s['arguments'] if r['stage']==st),'Review each actual current argument before advancing.')
        for r in self.jury_arguments():
            if r['stage']==st:require(all(self.received(role,r) for role in self.jurors),'Deliver the actual reviewed argument/correction to every current recipient before advancing.')
        nextstage=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nextstage));return dict(stage_id=nextstage)
    def vote(self,role,a):
        require(role not in self.s['votes'] and self.s['instructions'] is not None and all(r['answer'] is not None for r in self.s['clarifications'].values()),'Vote once after actual instructions and pending answers.')
        votes=a.get('votes');require(isinstance(votes,dict) and set(votes)==set(self.live_counts()),'Give each live count’s independent finding.')
        for count,v in votes.items():self.validate_vote(count,v)
        allegations=a.get('allegations',{});require(isinstance(allegations,dict) and set(allegations)==set(self.live_allegations()),'Give the separate live A03 finding.')
        for key,v in allegations.items():
            require(v.keys()=={'decision','fact_ids','findings','reason'} and v['decision'] in {'true','not_true'} and isinstance(v['reason'],str) and v['reason'].strip() and identifiers(v['fact_ids']),'Give the separate arming decision and reason.')
            available={e['fact_id'] for e in self.jury_evidence() if e['charge_id'] in {'C01','A03'} and e['use']=='reported_trial_account'};require(set(v['fact_ids'])<=available,'Use actually admitted arming support.')
            if v['decision']=='true':
                require(votes['C01']['decision']=='guilty' and v['fact_ids'],'An enhancement cannot survive a base acquittal.');self.validate_findings(v['findings'],ARMING_NAMES,v['fact_ids'])
            else:require(not v['findings'],'A negative finding asserts no positive element proof.')
        self.s['votes'][role]=copy.deepcopy(votes);self.s['allegation_votes'][role]=copy.deepcopy(allegations);return dict(recorded=True)
    def validate_findings(self,rows,required,ids):
        require(isinstance(rows,dict) and set(rows)==set(required),'Address the required positive findings separately.')
        for r in rows.values():require(r.keys()=={'fact_ids','reason'} and identifiers(r['fact_ids']) and r['fact_ids'] and set(r['fact_ids'])<=set(ids) and isinstance(r['reason'],str) and r['reason'].strip(),'Give actual admitted support and reasoning for each positive finding.')
    def validate_vote(self,count,v):
        require(isinstance(v,dict) and v.keys()=={'decision','degree','route','target_offense','fact_ids','findings','reason'} and v['decision'] in {'guilty','not_guilty'} and isinstance(v['reason'],str) and v['reason'].strip() and identifiers(v['fact_ids']),'Give the declared independent murder/degree finding.')
        available={e['fact_id'] for e in self.jury_evidence() if e['charge_id']==count and e['use']=='reported_trial_account'};require(set(v['fact_ids'])<=available,'Use only actual admitted proof, never historical procedure or limited context as personal-intent proof.')
        if v['decision']=='not_guilty':require(v['degree'] is None and v['route'] is None and v['target_offense'] is None and not v['findings'],'An acquittal has no guilt route or degree.');return
        require(v['fact_ids'],'A positive finding needs actual admitted support.');route=v['route']
        if route in ALTERNATIVES:
            require(self.s['mitigation'].get(route,{}).get('decision')=='submit' and v['degree']==ALTERNATIVES[route] and v['target_offense'] is None,'Use only a judicially submitted lesser alternative.')
            self.validate_findings(v['findings'],['unlawful_killing','own_required_culpability','supported_mitigation'],v['fact_ids']);return
        require(route in ROUTES and self.s['theories'] and self.s['theories'][route]['decision']=='submit','Use a current submitted lawful route.')
        require(v['degree']==('first_degree' if route=='first_degree_direct' else 'second_degree'),'NPC cannot yield first degree and shooter premeditation is not borrowed.')
        require(v['target_offense'] in self.s['theories'][route]['target_offenses'] if route=='second_degree_natural_probable' else v['target_offense'] is None,'Use a supported target only for the NPC route.')
        self.validate_findings(v['findings'],COUNT_NAMES[count]+ROUTES[route],v['fact_ids'])
    def finalize(self):
        require(self.s['votes'].keys()==self.jurors,'Obtain every assigned juror’s separate final finding.');result=copy.deepcopy(self.s['dispositions'])
        for count in self.live_counts():
            values=[v[count] for v in self.s['votes'].values()];decisions={v['decision'] for v in values}
            result[count]=next(iter(decisions)) if len(decisions)==1 else 'no_unanimous_verdict'
            if result[count]=='guilty':
                degrees={v['degree'] for v in values};self.s['degree_dispositions'][count]=next(iter(degrees)) if len(degrees)==1 else 'no_unanimous_degree'
                if len(degrees)!=1:result[count]='no_unanimous_verdict'
            # Authorized second-degree legal-route/target variation is not a
            # manufactured unanimity requirement.
        for key in self.live_allegations():
            choices={v[key]['decision'] for v in self.s['allegation_votes'].values()};self.s['allegation_dispositions'][key]=next(iter(choices)) if len(choices)==1 else 'no_unanimous_verdict'
            if result.get('C01')!='guilty':self.s['allegation_dispositions'][key]='no_base_conviction'
        self.s['verdict']=result;return result


from .guards import GuardedCourt


class Court(GuardedCourt,ChiuCourt):
    """Common-entry guards around the Chiu trial rules."""
