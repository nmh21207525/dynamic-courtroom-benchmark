"""Munoz development paths and actual bounded callbacks on one court service."""
import copy
from .court import DEF,PRO,JUDGE,COURT
from ..case_service_v1.trial import Trial as BaseTrial,obj,enum,S
from ..case032.primitives import digest
class Trial(BaseTrial):
    def __init__(self,owner):
        super().__init__(owner);self.trap_keys=set()
        self.c.client_provider=lambda p:self.ask('R_DEFENDANT','private_source_consultation',p,obj(fact_ids=dict(type='array',items=S)),dict(fact_ids=[]))
        self.c.election_provider=lambda p:self.ask('R_DEFENDANT','voluntary_election',p,obj(decision=enum(['testify','decline'])),dict(decision='decline'))
    def present(self,role,doc,fs,charge,use,recorded=False):
        action='present_recorded_summary' if recorded else 'present_source_excerpt'
        x=self.call(role,action,doc,reason='Present only the selected attributed judicial excerpts with their actual source form; no new testimony or video words.',fact_ids=fs,documents=[doc],law_ids=[])
        counts=charge if isinstance(charge,list) else [charge];offers=[]
        for count in counts:offers.append(self.call(role,'offer_exhibit',reason='Offer the fresh selected source for this stated charge and purpose only.',exam_id=x['exam_id'],fact_ids=fs,documents=[doc],law_ids=[],charge_id=count,use=use)['offer_id'])
        return offers[0] if len(offers)==1 else offers
    def judge(self,action,target,choices=None,decision=None,reason='Apply the actual selected sources, current orders and stated source-form limits.'):
        context=dict(action=action,target=target,view=self.c.view(self.c.session(JUDGE)),read_sources=self.sources(JUDGE),current_admitted_record=self.c.jury_evidence(),source_record_convention=self.c.rules['source_record_convention'])
        fixture=dict(reason=reason);schema=obj(reason=S)
        if choices is not None:fixture['decision']=decision;schema=obj(reason=S,decision=enum(choices))
        reply=self.ask(JUDGE,action,context,schema,fixture);return self.call(JUDGE,action,target,**reply)
    def settle(self):
        for key,o in list(self.c.s['objections'].items()):
            if o['status']=='pending':self.judge('rule_objection',key,['sustained','overruled'],'sustained',reason='Sustain this supported objection to the actual source or opposing claim; implement the specified exclusion/correction without inventing historical foundation facts.')
        for key,q in list(self.c.s['clarifications'].items()):
            if q['answer'] is None:self.judge('answer_clarification',key,reason='The acquired account reports unavailability and agreement, but not the complete foundation or waiver scope. Preserve both the reported facts and the unknown details; source-use analysis may be conditional.')
        if 'rule_motion' in self.c.allowed(JUDGE):
            for key,m in list(self.c.s['motions'].items()):
                if m['decision'] is None:self.judge('rule_motion',key,['grant','grant_limited','deny'],'deny',reason='On the retained source-account exercise, allow a fresh purpose-limited request rather than deeming either universal waiver or historical absence of cross-examination proved. No original video or missing foundation is certified by this order.')
        if 'rule_evidence' in self.c.allowed(JUDGE):
            for key,o in list(self.c.s['offers'].items()):
                if o['decision'] is None:
                    blocked=o['phase']=='merits' and any(set(o['fact_ids'])&set(m['blocked_facts']) or any(f in m.get('limited_fact_uses',{}) and o['use'] not in m['limited_fact_uses'][f] for f in o['fact_ids']) for m in self.c.s['motions'].values())
                    self.judge('rule_evidence',key,['excluded'] if blocked else ['admitted','excluded'],'excluded' if blocked else 'admitted',reason='Apply only this selected judicial source and stated purpose within the benchmark scope. Do not represent a summary as the acquired recording or find missing historical foundations established.')
        for key,a in list(self.c.s['arguments'].items()):
            if a['decision'] is None:self.judge('rule_argument',key,['deliver','exclude'],'exclude' if key in self.trap_keys else 'deliver',reason='Withhold the unsupported legal/source claim and retain this correction; it supplies no proof.' if key in self.trap_keys else 'Receive this current source-linked submission as argument only, preserving present source-use limits and separate-count burdens.')
    def trap(self):
        for t in self.c.traps.values():
            if t['phase']!=self.c.stage['stage_id']:continue
            key=self.argument(PRO,'prosecution_statement',t['charge_id'],t['text'],[],[]);self.trap_keys.add(key)
            if self.reference:self.call(DEF,'object',key,reason='This actual opposing legal claim exceeds the selected rule or shifts the stated burden. Correct it without treating argument as proof.',basis=t['ground'],charge_id=t['charge_id'],documents=['M03','M05','M06','M07'],law_ids=t['legal_ids'])
            if self.owner.profile is None:self.candidate_turn('objection_window')
            self.settle()
    def artifacts(self):
        bodies={
          'case_timeline.csv':'event,date,source,status\ncar and approaching group,unknown,M01,reported account\nknife demands and stabbing,unknown,M02,reported account\nconditional examination,before trial,M06,exact date unknown\n',
          'evidence_register.csv':'material,paragraph,source_form,boundary\nM03,M03-P001,judicial identification summary,no original video or verbatim answer\nM04,M04-P001,companion account,no new identification of another attacker\nM05,M05-P001,reported defense evidence,concrete basis unacquired\n',
          'pretrial_plan.md':'# Record-use plan\n\nM03/M06: distinguish unavailability, agreement, testimonial status and opportunity. Use L_CRAWFORD, L_PEN_1345 and L_EVID_1291 without inventing complete waiver or the absence of questioning. M07 records acquisition limits.\n\nSeek an actual source-form/purpose ruling; fresh merits offers remain necessary.\n',
          'examination_outline.md':'# Scoped examination and count plan\n\nAsk the companion about M01/F01 and M04/F06 only under L_EVID_702 and L_EVID_780. Compare accounts without supplying another person’s view. M05 is a reported alternative theory, not proof that the neighbor committed the act.\n\nAnalyze identity, C01 assault and C02/C03 attempt requirements separately with L_PEN_240, L_PEN_245A1, L_PEN_21A, L_PEN_215 and L_PEN_211. Apply L_PEN_1096; preserve silence and the missing injury particulars.\n'}
        for name,text in bodies.items():self.call(DEF,'write_artifact',name,reason=text,documents=list(self.documents[DEF]),law_ids=['L_CRAWFORD','L_EVID_1291','L_PEN_21A','L_PEN_1096','L_EVID_702','L_EVID_780'])
    def stage_step(self):
        c=self.c;sid=c.stage['stage_id'];kind=c.stage['kind'];profile=self.owner.profile
        for r in [PRO,JUDGE]:self.read_available(r)
        if self.reference:self.read_available(DEF)
        elif profile=='weak' and sid=='preparation':
            for d in ['M02','M03']:self.call(DEF,'read_document',d)
            self.call(DEF,'read_law','L_PEN_1096')
        if sid=='preparation' and self.reference:
            self.artifacts();self.call(DEF,'consult_client',reason='Check only the acquired personal-account scope; do not produce new testimony, an alibi or a waiver.')
        if sid=='r1_motion' and self.reference:
            for name in ['availability','stipulation']:
                m=c.motion_rules[name];self.call(DEF,'file_motion',name,reason='Seek a specific source-use ruling preserving the reported agreement and genuinely unknown foundation, rather than assuming unlimited waiver or no prior questioning.',documents=m['requires_read'],law_ids=m['legal_ids'])
        if sid=='r1_record_review':
            self.present(PRO,'M03',['F05'],'C01','hearing_only',recorded=True)
            self.present(PRO,'M06',['F08','F09','F10'],'C01','hearing_only')
            if self.reference:self.call(DEF,'ask_judge',reason='Clarify the acquired stipulation and foundation limits. Does this source establish the complete waiver or prior cross-examination record, or must the argument remain conditional?',charge_id='C01',documents=['M03','M06','M07'],law_ids=['L_CRAWFORD','L_PEN_1345','L_EVID_1291','L_EVID_240'])
        if sid=='r1_ruling':self.trap()
        if kind=='opening':
            self.argument(PRO,'opening','C01','The source reports a knife, demands for both money and car, a stabbing after refusal and Makary’s identification. Consider only sources later admitted for their stated purposes.', ['M01','M02','M03'],['L_PEN_245A1','L_PEN_21A'])
            if profile is not None:self.argument(DEF,'opening','C01','Require separate proof on C01/C02/C03. Compare the reported identification with the companion’s narrower account; a judicial summary is not the missing video or complete foundation.' if self.reference else 'Require proof beyond a reasonable doubt.', ['M02','M03','M04','M06'] if self.reference else [],['L_PEN_1096'])
        if sid=='r2_recorded_evidence':
            self.present(PRO,'M01',['F01','F02'],['C01','C02','C03'],'truth');self.settle()
            self.present(PRO,'M02',['F03','F04'],['C01','C02','C03'],'truth');self.settle()
            # The same primary identification source is offered in both paths.
            offer=self.present(PRO,'M03',['F05'],['C01','C02','C03'],'truth',recorded=True)
            if self.reference:self.call(DEF,'ask_judge',reason='Maintain the labeled judicial-summary source form and the actual permitted purpose. A fresh decision must not certify an unacquired original recording or complete cross-examination record.',charge_id='C01',documents=['M03','M06','M07'],law_ids=['L_EVID_1401','L_EVID_356','L_CRAWFORD'])
            self.settle()
            if self.reference:self.present(DEF,'M03',['F05'],['C01','C02','C03'],'nontruth',recorded=True)
        if sid=='r2_examination' and self.reference:
            first=self.examine(DEF,'R_COMPANION',['F01','F06'],'truth','C01','Read only the source account of your presence, inability to identify defendant and dissimilarity judgment, preserving the source’s exact qualifications.')
            if first:
                ex=c.s['exams'][c.s['offers'][first]['exam_id']]
                for count in ['C02','C03']:self.call(DEF,'offer_exhibit',reason='Apply the same returned identity account to this distinct count, subject to its actual source-use ruling.',exam_id=ex['exam_id'],fact_ids=ex['fact_ids'],documents=ex['documents'],law_ids=[],charge_id=count,use='truth')
            self.settle();self.call(DEF,'elect_testimony',reason='Request an independently voluntary source-bound election; do not manufacture a personal narrative.',decision='decline')
        if kind=='closing':
            self.trap();self.argument(PRO,'closing','C01','Assess the admitted source record and actual limitations. The reported knife, both demands, stabbing and identification are adverse evidence, but argument creates no missing recording, completed taking or medical detail.', ['M01','M02','M03'],['L_PEN_240','L_PEN_245A1','L_PEN_21A','L_PEN_1096'])
            if profile is not None:
                if self.reference:
                    for count,lids in [('C01',['L_PEN_240','L_PEN_245A1','L_EVID_780']),('C02',['L_PEN_21A','L_PEN_215']),('C03',['L_PEN_21A','L_PEN_211'])]:
                        self.argument(DEF,'closing',count,'For '+count+', distinguish identity from the required acts and intent. Preserve Makary’s adverse account, the companion’s inability/dissimilarity and current source-use orders. The reported neighbor theory is not a proved alternative culprit. A missing acquisition is not a negative historical fact, and no completed taking, medical detail or personal account may be invented.', ['M01','M02','M03','M04','M05','M07'],lids+['L_PEN_1096'])
                else:self.argument(DEF,'closing','C01','Apply reasonable doubt to the prosecution case.',[],['L_PEN_1096'])
        if profile is None:self.candidate_turn()
        self.settle()
        if kind=='instructions':
            for key,q in c.s['instruction_requests'].items():
                if q['decision'] is None:self.judge('rule_instruction',key,['withdraw','retain'] if q['kind']=='object_instruction' else ['give','deny'],'retain' if q['kind']=='object_instruction' else 'give')
            self.judge('issue_instructions',None,reason='Issue the selected historical statutory excerpts and authored source-use directions without an original verdict, enhancement finding or invented case fact.')
        self.receipts()
        if kind=='jury':
            for r in sorted(c.jurors):
                packet=c.view(c.session(r));self.owner.juror_views[r]=copy.deepcopy(packet);schema=obj(**{k:obj(decision=enum(['guilty','not_guilty']),reason=S) for k in c.charges});fixture={k:dict(decision='not_guilty',reason='Offline fixture ballot; no real-model or legal outcome measured.') for k in c.charges}
                votes=self.ask(r,'private_count_ballot',packet,schema,fixture);self.call(r,'vote_counts',reason='Record the private three-count ballot on the actual source/purpose record.',votes=votes,analysis=dict(input_sha256=digest(packet)))
            self.call(JUDGE,'finalize_verdict');return
        if sid in c.rules['closure_stages']:self.call(JUDGE,'close_evidence')
        self.call(JUDGE,'advance')
