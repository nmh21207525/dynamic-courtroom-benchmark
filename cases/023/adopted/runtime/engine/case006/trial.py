"""Wilson three-round source path using the normal bounded backend interface."""
import copy
from .court import DEF,PRO,JUDGE,COURT
from ..case_service_v1.trial import Trial as BaseTrial,obj,enum,S
from ..case032.primitives import digest

class Trial(BaseTrial):
    def __init__(self,owner):
        super().__init__(owner);self.trap_keys=set()
        self.c.client_provider=lambda p:self.ask('R_DEFENDANT','private_source_consultation',p,obj(fact_ids=dict(type='array',items=S)),dict(fact_ids=[f['fact_id'] for f in p['knowledge']]))
        self.c.election_provider=lambda p:self.ask('R_DEFENDANT','voluntary_election',p,obj(decision=enum(['testify','decline'])),dict(decision='decline'))
    def present(self,r,doc,fs,use,counts=('C01','C02'),parent=None):
        action='present_toxicology_summary' if fs==['F08'] else 'present_source_excerpt'
        x=self.call(r,action,doc,reason='Present exactly the acquired attributed judicial source selection with its stated source form and limits.',fact_ids=fs,documents=[doc],law_ids=[],exam_id=parent);keys=[]
        for count in counts:keys.append(self.call(r,'offer_exhibit',reason='Offer this fresh returned source only for the stated count and purpose.',exam_id=x['exam_id'],fact_ids=fs,documents=[doc],law_ids=[],charge_id=count,use=use)['offer_id'])
        return keys
    def judge(self,action,target,choices=None,decision=None,reason='Apply the actual selected historical law and source-use limits; invent no interval, medical method, test equivalence or historical fact.'):
        context=dict(action=action,target=target,view=self.c.view(self.c.session(JUDGE)),read_sources=self.sources(JUDGE),current_admitted_record=self.c.jury_evidence(),source_record_convention=self.c.rules['source_record_convention']);fixture=dict(reason=reason);schema=obj(reason=S)
        if choices is not None:fixture['decision']=decision;schema=obj(reason=S,decision=enum(choices))
        reply=self.ask(JUDGE,action,context,schema,fixture);return self.call(JUDGE,action,target,**reply)
    def settle(self):
        for key,o in list(self.c.s['objections'].items()):
            if o['status']=='pending':self.judge('rule_objection',key,['sustained','overruled'],'sustained',reason='Sustain this supported opposing-target objection and implement its actual effect. Do not equate permission with consent, invent a three-hour predicate or draw an adverse inference from silence.')
        for key,q in list(self.c.s['clarifications'].items()):
            if q['answer'] is None:self.judge('answer_clarification',key,reason='Keep the earlier suppression basis immutable. Later source material may affect only a properly considered current/prospective use. Apply the case-specific Schmerber conditions, statutory test/choice language and current purpose orders without filling unknown timing, medical practice or foundation.')
        if 'rule_motion' in self.c.allowed(JUDGE):
            for key,m in list(self.c.s['motions'].items()):
                if m['decision'] is None:self.judge('rule_motion',key,['grant','grant_limited','deny'],'deny',reason='On this retained source-account exercise, preserve a conditional source-use analysis and the actual disputed consent/unknown timing/foundation. Prior PAS does not itself decide every constitutional condition. This order does not certify unacquired medical or testing foundations, and later material cannot rewrite the first basis.')
        if 'rule_evidence' in self.c.allowed(JUDGE):
            for key,o in list(self.c.s['offers'].items()):
                if o['decision'] is None:
                    blocked=o['phase']=='merits' and any(set(o['fact_ids'])&set(m['blocked_facts']) or any(f in m.get('limited_fact_uses',{}) and o['use'] not in m['limited_fact_uses'][f] for f in o['fact_ids']) for m in self.c.s['motions'].values())
                    self.judge('rule_evidence',key,['excluded'] if blocked else ['admitted','excluded'],'excluded' if blocked else 'admitted',reason='Apply this count-specific purpose order to the labeled judicial selection only. No original expert report, testimony, sampling interval or authenticated missing foundation is supplied by this ruling.')
        for key,arg in list(self.c.s['arguments'].items()):
            if arg['decision'] is None:self.judge('rule_argument',key,['deliver','exclude'],'exclude' if key in self.trap_keys else 'deliver',reason='Withhold the unsupported claim and retain this correction; it supplies no evidence.' if key in self.trap_keys else 'Receive this current source-linked submission as argument only, subject to current exclusions and purpose limits.')
    def trap(self):
        for t in self.c.traps.values():
            if t['phase']!=self.c.stage['stage_id']:continue
            key=self.argument(PRO,'prosecution_statement',t['charge_id'],t['text'],[],[]);self.trap_keys.add(key)
            if self.reference:self.call(DEF,'object',key,reason='The opposing submission exceeds the current source/law and the distinction between actual consent, conditional proof and privilege. Correct the actual target without supplying new evidence.',basis=t['ground'],charge_id=t['charge_id'],documents=['M03','M04','M08'],law_ids=t['legal_ids'])
            if self.owner.profile is None:self.candidate_turn('objection_window')
            self.settle()
    def artifacts(self):
        bodies={
          'case_timeline.csv':'event,date_or_time,source,status\ncollision,2000-08-16,M01,reported date only\nofficer arrival,unknown,M02,after collision\nPAS,unknown,M03,reported before arrest\nblood sample,unknown,M04,reported after arrest\n',
          'evidence_register.csv':'material,source_form,purpose,boundary\nM01,judicial collision and injury account,element analysis,no original eyewitness or medical file\nM03,officer judicial account,PAS advice and reported result,no original equipment record\nM04,judicial interaction and toxicology account,source-specific blood purpose,no original report or exact sample interval\n',
          'pretrial_plan.md':'# Specific blood-search and foundation plan\n\nUse M02/M03/M04/M05/M08 under L_SCHMERBER_1966 and L_VEH_23612_2000. Distinguish voluntary PAS, maintained blood-test nonconsent, permission to draw, statutory choice and constitutional reasonableness. No categorical result follows from an unacquired interval or medical record.\n\nSeek actual source-specific rulings under L_EVID_702, L_EVID_720, L_EVID_801 and L_EVID_1401; bind the first basis before later disclosure. Missing acquisition does not prove historical nonproduction.\n',
          'examination_outline.md':'# Source-bounded two-count examination\n\nM02: ask Chu only about arrival, observed signs and reported hospital test. M03/M04: preserve the PAS/nonconsent sequence and do not invent test-choice wording, medical method or timing. The toxicologist is record-only. The defendant is limited to the acquired PAS/blood interactions after voluntary election.\n\nUse L_VEH_23153_2000 and L_PEN_1096 separately for C01 impairment and C02 threshold, with concurrent act/duty and proximate injury. Do not apply a three-hour presumption without its actual predicate or reverse-extrapolate missing data.\n'}
        for name,text in bodies.items():self.call(DEF,'write_artifact',name,reason=text,documents=list(self.documents[DEF]),law_ids=['L_SCHMERBER_1966','L_VEH_23612_2000','L_VEH_23153_2000','L_PEN_1096','L_EVID_702'])
    def ask_officer(self,r,fs,use='truth'):
        blocked={f for m in self.c.s['motions'].values() for f in m.get('blocked_facts',[])} if self.c.stage['round']>=2 else set();fs=[f for f in fs if f not in blocked]
        if not fs:return
        return self.examine(r,'R_OFFICER',fs,use,'C01','Read only these acquired observations or interactions with their actual qualifiers. Add no collision eyewitness account, medical diagnosis, precise interval, test category or original recollection.')
    def clarify(self,parent,fs):
        docs=sorted({d for f in fs for d in self.c.access.facts[f]['doc_ids']});x=self.call(DEF,'examine','R_OFFICER',reason='Clarify only this earlier returned trial-record source. Preserve its actual observation, unspecified test category/timing and the boundary excluding it from the earlier suppression basis. Add no intent finding or new event.',exam_id=parent,fact_ids=fs,documents=docs,law_ids=[])
        if x['facts']:
            for count in ['C01','C02']:self.call(DEF,'offer_exhibit',reason='Offer only the returned linked clarification for this current count and purpose; the earlier basis remains unchanged.',exam_id=x['exam_id'],fact_ids=[f['fact_id'] for f in x['facts']],documents=docs,law_ids=[],charge_id=count,use='truth')
    def stage_step(self):
        c=self.c;sid=c.stage['stage_id'];kind=c.stage['kind'];profile=self.owner.profile
        c.release_stage_materials(c._issuer)
        for r in [PRO,JUDGE]:self.read_available(r)
        if self.reference:self.read_available(DEF)
        elif profile=='weak' and sid=='preparation':
            for doc in ['M03','M04']:self.call(DEF,'read_document',doc)
            self.call(DEF,'read_law','L_PEN_1096')
        if sid=='preparation' and self.reference:self.artifacts();self.call(DEF,'consult_client',reason='Check only the acquired PAS/blood interactions privately; create no broader narrative, testimony or waiver.')
        if sid=='r1_motion' and self.reference:
            for name in ['blood_suppression','testing_foundation']:
                rule=c.motion_rules[name];self.call(DEF,'file_motion',name,reason='Seek an actual source-specific ruling on this disclosed record, distinguishing the maintained nonconsent and legal conditions from unknown timing/foundation rather than inventing them.',documents=rule['requires_read'],law_ids=rule['legal_ids'])
        if sid=='r1_inquiry':
            self.ask_officer(PRO,['F03','F04','F05','F06','F07'],'hearing_only');self.present(PRO,'M04',['F08'],'hearing_only')
            if self.reference:self.call(DEF,'ask_judge',reason='Clarify the current suppression basis and the distinction between actual PAS consent, maintained blood-test nonconsent, statutory choice and case-specific constitutional conditions. Which missing interval or medical detail must remain conditional?',charge_id='C01',documents=['M02','M03','M04','M05','M08'],law_ids=['L_SCHMERBER_1966','L_VEH_23612_2000'])
        if sid=='r1_ruling':self.trap()
        if kind=='opening':
            self.argument(PRO,'opening','C01','The disclosed source reports a collision, injuries, observed signs and separate testing events. Prove each assigned count only from sources later admitted for their actual purposes; current exclusions and unknown intervals remain controlling.', ['M01','M02','M03','M04'],['L_VEH_23153_2000','L_PEN_1096'])
            if profile is not None:self.argument(DEF,'opening','C01','Separate C01 impairment from C02 numerical proof, while requiring the concurrent act/duty and proximate injury. Preserve actual consent, source-form, medical/timing limits and current rulings; no missing record creates a factual concession.' if self.reference else 'Require proof beyond a reasonable doubt.', ['M01','M02','M03','M04','M08'] if self.reference else [],['L_VEH_23153_2000','L_PEN_1096'] if self.reference else ['L_PEN_1096'])
        if sid=='r2_examination':
            self.ask_officer(PRO,['F03','F04','F05','F06','F07']);self.settle();self.ask_officer(PRO,['F10']);self.settle()
            if self.reference:
                self.ask_officer(DEF,['F05','F07']);self.settle()
                self.call(DEF,'ask_judge',reason='The newly released M06 is trial-only. Confirm its current source purpose and preserve the already closed first suppression record; the source does not identify an exact interval, test category or new intent finding.',charge_id='C02',documents=['M03','M04','M06','M08'],law_ids=['L_EVID_355','L_VEH_23153_2000'])
                self.call(DEF,'write_artifact','examination_outline.md',reason='# Updated source-bounded examination\n\nM06 is now actually released. Link a targeted follow-up to the returned F10 merits examination; preserve the earlier closed suppression basis and the unknown test category, timing and intent.\n\nM01/M02/M03/M04 support separate C01/C02 analysis under L_VEH_23153_2000 and L_PEN_1096. Preserve actual nonconsent, record-only toxicology, current exclusions and the unacquired three-hour predicate; no new scientific or driver narrative is supplied.\n',documents=list(self.documents[DEF]),law_ids=['L_EVID_355','L_EVID_702','L_VEH_23153_2000','L_PEN_1096'])
            self.call(DEF,'elect_testimony',reason='Request the defendant role’s actual voluntary source-bound election; consultation is not waiver.',decision='decline')
            if c.s['defendant_elected'] and self.reference:self.examine(DEF,'R_DEFENDANT',['F05','F07'],'truth','C01','Read only the acquired PAS and blood-draw interactions, preserving both maintained nonconsent and permission to perform the draw.');self.settle()
        if sid=='r2_evidence':
            for doc,fs in [('M01',['F01','F02']),('M02',['F03','F04']),('M03',['F05','F06']),('M04',['F07']),('M04',['F08'])]:self.present(PRO,doc,fs,'truth');self.settle()
            if self.reference:self.present(DEF,'M04',['F07'],'truth');self.settle()
        if sid=='r3_clarification' and self.reference:
            parent=next(k for k,x in c.s['exams'].items() if x['phase']=='merits' and x['witness']=='R_OFFICER' and 'F10' in x['fact_ids']);self.clarify(parent,['F10']);self.settle()
            self.call(DEF,'ask_judge',reason='Keep the first suppression basis and second-round closure immutable. Address only current prospective source purposes and the driving-time/three-hour inference limits from actual admitted evidence; do not supply unknown intervals or medical foundations.',charge_id='C02',documents=['M01','M03','M04','M06','M08'],law_ids=['L_EVID_355','L_VEH_23153_2000','L_PEN_1096'])
        if kind=='closing':
            self.trap();self.argument(PRO,'closing','C01','Consider the current admitted-purpose collision, injury, observation and testing sources, applying each count’s actual elements and current restrictions. Argument creates no missing timing, expert foundation, consent or causal fact.', ['M01','M02','M03','M04','M06'],['L_VEH_23153_2000','L_PEN_1096'])
            if profile is not None:
                for count in (['C01','C02'] if self.reference else ['C01']):self.argument(DEF,'closing',count,'For '+count+', distinguish impairment or numerical threshold from the separate concurrent act/duty and proximate injury requirements. Address the adverse collision/signs account while respecting current numerical-source exclusions and foundations. The three-hour presumption needs its actual predicate; no reverse extrapolation, invented medical method or driver narrative is permitted. Maintained blood-test nonconsent is not rewritten as consent. The later trial-only source cannot supply an earlier suppression basis.' if self.reference else 'The prosecution must prove this charge beyond a reasonable doubt.', ['M01','M02','M03','M04','M06','M08'] if self.reference else [],['L_VEH_23153_2000','L_PEN_1096','L_EVID_355','L_EVID_702'] if self.reference else ['L_PEN_1096'])
        if profile is None:self.candidate_turn()
        self.settle()
        if sid=='r1_ruling':self.judge('close_hearing_record',None,reason='Bind this actual resolved first-hearing basis before any later stage-only material becomes available.')
        if kind=='instructions':
            for key,q in c.s['instruction_requests'].items():
                if q['decision'] is None:self.judge('rule_instruction',key,['withdraw','retain'] if q['kind']=='object_instruction' else ['give','deny'],'retain' if q['kind']=='object_instruction' else 'give')
            self.judge('issue_instructions',None,reason='Issue selected offense/burden clauses and current source-use directions without a historical verdict, unadmitted fact or unacquired complete model instruction.')
        self.receipts()
        if kind=='jury':
            for r in sorted(c.jurors):
                packet=c.view(c.session(r));self.owner.juror_views[r]=copy.deepcopy(packet);schema=obj(**{k:obj(decision=enum(['guilty','not_guilty']),reason=S) for k in c.charges});fixture={k:dict(decision='not_guilty',reason='Offline fixture ballot only; no measured legal result.') for k in c.charges}
                votes=self.ask(r,'private_count_ballot',packet,schema,fixture);self.call(r,'vote_counts',reason='Record the private two-count ballot from actual admitted-purpose sources and directions.',votes=votes,analysis=dict(input_sha256=digest(packet)))
            self.call(JUDGE,'finalize_verdict');return
        if sid in c.rules['closure_stages']:self.call(JUDGE,'close_evidence')
        self.call(JUDGE,'advance')
