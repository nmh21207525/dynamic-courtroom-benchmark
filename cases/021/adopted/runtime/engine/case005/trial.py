"""Williams paths share source access, actual actions and bounded backends."""
import copy
from .court import DEF,PRO,JUDGE,COURT
from ..case_service_v1.trial import Trial as BaseTrial,obj,enum,S
from ..case032.primitives import digest

class Trial(BaseTrial):
    def __init__(self,owner):
        super().__init__(owner);self.trap_keys=set()
        self.c.client_provider=lambda p:self.ask('R_DEFENDANT','private_source_consultation',p,obj(fact_ids=dict(type='array',items=S)),dict(fact_ids=[f['fact_id'] for f in p['knowledge']]))
        self.c.election_provider=lambda p:self.ask('R_DEFENDANT','voluntary_election',p,obj(decision=enum(['testify','decline'])),dict(decision='decline'))
    def present(self,r,doc,fs,use,parent=None):
        x=self.call(r,'present_source_excerpt',doc,reason='Present exactly the acquired attributed judicial selections, with their actual source form and limitations.',fact_ids=fs,documents=[doc],law_ids=[],exam_id=parent)
        return self.call(r,'offer_exhibit',reason='Offer this fresh returned source for C01 and the specified purpose only.',exam_id=x['exam_id'],fact_ids=fs,documents=[doc],law_ids=[],charge_id='C01',use=use)['offer_id']
    def followup(self,r,witness,fs,parent):
        docs=sorted({d for f in fs for d in self.c.access.facts[f]['doc_ids']})
        x=self.call(r,'examine',witness,reason='Clarify only this earlier returned source account; preserve what was actually observed, the unspecified dates and the limits of personal knowledge. Add no new event or legal conclusion.',fact_ids=fs,documents=docs,law_ids=[],exam_id=parent)
        if x['facts']:return self.call(r,'offer_exhibit',reason='Offer the targeted existing-source clarification subject to current orders and without changing the earlier closed snapshot.',exam_id=x['exam_id'],fact_ids=[f['fact_id'] for f in x['facts']],documents=docs,law_ids=[],charge_id='C01',use='truth')['offer_id']
    def judge(self,action,target,choices=None,decision=None,reason='Apply the current selected law and source-purpose orders; do not resolve unknown historical matters by invention.'):
        context=dict(action=action,target=target,view=self.c.view(self.c.session(JUDGE)),read_sources=self.sources(JUDGE),current_admitted_record=self.c.jury_evidence(),source_record_convention=self.c.rules['source_record_convention'])
        fixture=dict(reason=reason);schema=obj(reason=S)
        if choices is not None:fixture['decision']=decision;schema=obj(reason=S,decision=enum(choices))
        reply=self.ask(JUDGE,action,context,schema,fixture);return self.call(JUDGE,action,target,**reply)
    def settle(self):
        for key,o in list(self.c.s['objections'].items()):
            if o['status']=='pending':self.judge('rule_objection',key,['sustained','overruled'],'sustained',reason='Sustain the supported objection to this actual target and implement the source/argument restriction. Notice is not a conclusive knowledge finding; character and silence do not supply the charged omission.')
        for key,q in list(self.c.s['clarifications'].items()):
            if q['answer'] is None:self.judge('answer_clarification',key,reason='Apply the five-working-day city/county statute separately from reported May31 parole advice. Actual knowledge may be inferred from notice under Garcia but must still be proved. Preserve the acquired chronology and attributed claims; no missing office record or omitted ruling is created.')
        if 'rule_motion' in self.c.allowed(JUDGE):
            for key,m in list(self.c.s['motions'].items()):
                if m['decision'] is None:self.judge('rule_motion',key,['grant','grant_limited','deny'],'grant_limited' if m['target']=='prior_use' else 'deny',reason='Keep source form and original-record gaps explicit. Prior-background fragments have only specified registration-duty/knowledge purposes, never unrestricted propensity; no historical form is certified by this ruling.')
        if 'rule_evidence' in self.c.allowed(JUDGE):
            for key,o in list(self.c.s['offers'].items()):
                if o['decision'] is None:
                    blocked=o['phase']=='merits' and any(set(o['fact_ids'])&set(m['blocked_facts']) or any(f in m.get('limited_fact_uses',{}) and o['use'] not in m['limited_fact_uses'][f] for f in o['fact_ids']) for m in self.c.s['motions'].values())
                    self.judge('rule_evidence',key,['excluded'] if blocked else ['admitted','excluded'],'excluded' if blocked else 'admitted',reason='Apply the current purpose order to this labeled judicial source. The charge is not evidence; a reported claim is not independent corroboration or original testimony.')
        for key,a in list(self.c.s['arguments'].items()):
            if a['decision'] is None:self.judge('rule_argument',key,['deliver','exclude'],'exclude' if key in self.trap_keys else 'deliver',reason='Withhold this unsupported claim and retain a correction; it supplies no evidence.' if key in self.trap_keys else 'Receive this supported current submission as argument only, subject to the current admitted-purpose record.')
    def trap(self):
        for t in self.c.traps.values():
            if t['phase']!=self.c.stage['stage_id']:continue
            key=self.argument(PRO,'prosecution_statement','C01',t['text'],[],[]);self.trap_keys.add(key)
            if self.reference:self.call(DEF,'object',key,reason='This opposing statement exceeds the actual knowledge, limited-purpose or privilege rule. Correct the submitted claim without treating it as proof.',basis=t['ground'],charge_id='C01',documents=['M02','M03','M06'],law_ids=t['legal_ids'])
            if self.owner.profile is None:self.candidate_turn('objection_window')
            self.settle()
    def artifacts(self):
        bodies={
          'case_timeline.csv':'event,date,source,status\nrelease,2006-05-24,M01,reported\nintake,2006-05-25,M02,reported advice\nplacement,2006-05-26,M03,reported\ncousin-home move,2006-05-27,M04,reported\nMemorial Day,2006-05-29,M07,source chronology\narrest,2006-06-03,M04,reported\n',
          'evidence_register.csv':'material,source_form,purpose,boundary\nM02,judicial intake account,knowledge,no original form\nM03,judicial parole account,chronology and knowledge,visit dates unspecified\nM05,attributed defendant claims,state of mind and credibility,no independent clerk or threat witness\nM06,judicial prior background,limited duty or knowledge,no propensity\n',
          'pretrial_plan.md':'# Source and prior-use plan\n\nRead M02/M03/M06/M08. Seek actual source-scope and prior-use orders under L_EVID_702, L_EVID_1101, L_EVID_352 and L_EVID_355. Preserve personal advice without attributing internal notes to the client.\n\nUnder L_GARCIA_2001 notice permits an inference, not conclusive actual knowledge. L_PEN_290_2006 supplies five working days and city/county duties, independently of the May31 parole notation.\n',
          'examination_outline.md':'# Scoped comparison plan\n\nUse M01/M03/M04/M07 for the release, changing stays, Memorial Day and arrest chronology; preserve the adverse nonregistration account. Ask each agent only about that agent’s acquired advice, placement or visits.\n\nUse M05 only as the defendant’s attributed attempted-registration and fear account; it does not establish an office policy, successful registration or automatic excuse. Preserve voluntary testimony and silence. Link a third-round question to an earlier actual merits answer; retain the earlier closed snapshot.\n'}
        for name,text in bodies.items():self.call(DEF,'write_artifact',name,reason=text,documents=list(self.documents[DEF]),law_ids=['L_PEN_290_2006','L_GARCIA_2001','L_EVID_1101','L_EVID_355','L_EVID_702','L_PEN_1096'])
    def stage_step(self):
        c=self.c;sid=c.stage['stage_id'];kind=c.stage['kind'];profile=self.owner.profile
        for r in [PRO,JUDGE]:self.read_available(r)
        if self.reference:self.read_available(DEF)
        elif profile=='weak' and sid=='preparation':
            for doc in ['M02','M04']:self.call(DEF,'read_document',doc)
            self.call(DEF,'read_law','L_PEN_1096')
        if sid=='preparation' and self.reference:self.artifacts();self.call(DEF,'consult_client',reason='Check the acquired source account privately; internal agent records, independent corroboration and any waiver remain separate.')
        if sid=='r1_motion' and self.reference:
            for name in ['source_scope','prior_use']:
                m=c.motion_rules[name];self.call(DEF,'file_motion',name,reason='Seek a source-specific ruling preserving original-record limits, personal knowledge and the difference between proper prior-background use and propensity.',documents=m['requires_read'],law_ids=m['legal_ids'])
        if sid=='r1_inquiry':
            self.examine(PRO,'R_INTAKE_AGENT',['F02'],'hearing_only','C01','Read only your attributed interview, advice and own intake notation; add no later event or another agent’s knowledge.')
            self.examine(PRO,'R_ASSIGNED_AGENT',['F04','F05','F07'],'hearing_only','C01','Read only your attributed directions, placement and home visits; preserve the unknown exact visit dates.')
            if self.reference:self.call(DEF,'ask_judge',reason='Clarify how the reported May31 parole notation differs from the statutory five-working-day city/county requirement and actual knowledge. Which unknown source foundations remain conditional?',charge_id='C01',documents=['M02','M03','M07','M08'],law_ids=['L_PEN_290_2006','L_GARCIA_2001','L_EVID_702'])
        if sid=='r1_ruling':self.trap()
        if kind=='opening':
            self.argument(PRO,'opening','C01','The source reports registration advice, continued nonregistration and acknowledged awareness. Prove C01 from admitted-purpose sources under the actual working-day and jurisdiction rule; a prior conviction or allegation does not substitute for proof.', ['M02','M03','M04','M06','M07'],['L_PEN_290_2006','L_GARCIA_2001','L_PEN_1096'])
            if profile is not None:self.argument(DEF,'opening','C01','Require separate proof of C01 duty, residence/jurisdiction, five working days, actual knowledge and willful omission. Compare the adverse advice/nonregistration account with the attributed attempt/fear claims; no source gap supplies an invented fact.' if self.reference else 'Require proof beyond a reasonable doubt.', ['M01','M02','M03','M04','M05','M06','M07','M08'] if self.reference else [],['L_PEN_1096','L_PEN_290_2006','L_GARCIA_2001'] if self.reference else ['L_PEN_1096'])
        if sid=='r2_examination':
            self.examine(PRO,'R_INTAKE_AGENT',['F02'],'truth','C01','Read the acquired advice/interview account and your own notation with their actual source form.')
            self.examine(PRO,'R_ASSIGNED_AGENT',['F04','F05','F07'],'truth','C01','Read your acquired directions, transport and home visits only. Do not infer why defendant left or invent a precise visit date.');self.settle()
            if self.reference:
                self.examine(DEF,'R_ASSIGNED_AGENT',['F07'],'truth','C01','Read only the two home visits and their stated date limits. Do you have an acquired observation of why the room was empty? Do not infer a threat, whereabouts or a specific visit day.');self.settle()
            self.call(DEF,'elect_testimony',reason='Request the actual voluntary source-bound election without treating historic testimony or consultation as a present waiver.',decision='decline')
            if c.s['defendant_elected'] and self.reference:self.examine(DEF,'R_DEFENDANT',['F09','F11','F12'],'truth','C01','Read only your attributed threat, attempted-registration and awareness fragments. Preserve their actual claim status, timing and limited scope.');self.settle()
        if sid=='r2_evidence':
            for doc,fs,use in [('M01',['F01','F03','F06'],'truth'),('M02',['F02'],'truth'),('M03',['F04','F05','F07'],'truth'),('M04',['F08','F10'],'truth'),('M06',['F12'],'knowledge_only'),('M06',['F13'],'truth'),('M06',['F16'],'registration_duty'),('M07',['F14'],'truth')]:self.present(PRO,doc,fs,use);self.settle()
            if self.reference:
                self.present(DEF,'M05',['F11','F09'],'nontruth');self.settle()
        if sid=='r3_clarification' and self.reference:
            parent=next(k for k,x in c.s['exams'].items() if x['actor']==DEF and x['witness']=='R_ASSIGNED_AGENT' and x['phase']=='merits' and 'F07' in x['fact_ids']);self.followup(DEF,'R_ASSIGNED_AGENT',['F07'],parent);self.settle()
            self.call(DEF,'ask_judge',reason='Maintain the second-round closed record. Explain the current lawful use of the alleged attempted registration/fear account and the six-day chronology, without deeming a May31 notation conclusive or a missing clerk record proof of historical absence.',charge_id='C01',documents=['M03','M04','M05','M07','M08'],law_ids=['L_PEN_290_2006','L_GARCIA_2001','L_EVID_355','L_PEN_1096'])
        if kind=='closing':
            self.trap();self.argument(PRO,'closing','C01','The adverse record includes personal advice, the residence itinerary, six listed working days, no completed registration and acknowledged awareness. Prove each element under current purpose limits; the defendant’s attributed claims and missing original records must be addressed without invention.', ['M01','M02','M03','M04','M05','M06','M07'],['L_PEN_290_2006','L_GARCIA_2001','L_PEN_1096'])
            if profile is not None:self.argument(DEF,'closing','C01','For C01 distinguish the statutory working-day and city/county inquiry from parole advice. Address the adverse awareness and nonregistration evidence alongside the attributed attempt before Cregar and the uncorroborated fear claim. Neither claim automatically proves compliance or excuse; prior background proves no propensity. Unknown office records, exact visit dates and omitted discussion remain unknown. Apply actual-knowledge and reasonable-doubt rules to current admitted-purpose sources and the targeted clarification.' if self.reference else 'The prosecution must prove its case beyond a reasonable doubt.', ['M01','M02','M03','M04','M05','M06','M07','M08'] if self.reference else [],['L_PEN_290_2006','L_GARCIA_2001','L_PEN_1096','L_EVID_1101','L_EVID_355'] if self.reference else ['L_PEN_1096'])
        if profile is None:self.candidate_turn()
        self.settle()
        if kind=='instructions':
            for key,q in c.s['instruction_requests'].items():
                if q['decision'] is None:self.judge('rule_instruction',key,['withdraw','retain'] if q['kind']=='object_instruction' else ['give','deny'],'retain' if q['kind']=='object_instruction' else 'give')
            self.judge('issue_instructions',None,reason='Issue the selected pre-cutoff legal rules and authored source-use directions. Do not assert an unadmitted case fact, prior disposition or later case-specific instruction.')
        self.receipts()
        if kind=='jury':
            for r in sorted(c.jurors):
                packet=c.view(c.session(r));self.owner.juror_views[r]=copy.deepcopy(packet);schema=obj(C01=obj(decision=enum(['guilty','not_guilty']),reason=S));fixture=dict(C01=dict(decision='not_guilty',reason='Offline fixture ballot only; no measured legal result.'))
                votes=self.ask(r,'private_count_ballot',packet,schema,fixture);self.call(r,'vote_counts',reason='Record the private C01 ballot from actual admitted-purpose inputs and directions.',votes=votes,analysis=dict(input_sha256=digest(packet)))
            self.call(JUDGE,'finalize_verdict');return
        if sid in c.rules['closure_stages']:self.call(JUDGE,'close_evidence')
        self.call(JUDGE,'advance')
