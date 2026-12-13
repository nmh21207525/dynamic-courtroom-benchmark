"""Development counsel choices; every profile uses the same court and sources."""
import csv
import io
from .access import COURT,read
from .court import INQUIRY,RULING,CLOSE,MERITS_CLOSE
from .primitives import digest

DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE';SUFF=['L_PEN_1118_1']

class DevelopmentTrial:
    def __init__(self,court,profile):
        self.court=court;self.profile=profile;self.sessions={r:court.session(r) for r in court.access.roles}
        self.documents={r:{} for r in COURT};self.laws={r:{} for r in COURT}
    def view(self,role):return self.court.view(self.sessions[role])
    def cite(self,role,documents=(),laws=()):return dict(documents=list(documents),law_ids=list(laws))
    def call(self,role,action,target=None,**fields):
        if self.court.s['verdict'] is not None:return None
        if role==JUDGE and self.court.must_reserve(action,target):
            fields.update(decision='reserved_until_final',reason='Fixed four-round policy: reserve the last live count application on its original record without deciding its merits.')
        if action=='vote':fields['standard']=digest(self.view(role))
        result=self.court.act(self.sessions[role],dict(action=action,target=target,**fields))
        if role==JUDGE and action=='rule_argument':self.deliver_arguments()
        return result
    def acknowledge(self,role,context):self.call(role,'acknowledge_argument',context['argument_id'],analysis=dict(input_sha256=digest(context),argument_id=context['argument_id']),reason='Receive the actual current argument/correction; this is not a verdict.')
    def deliver_arguments(self):
        for role in sorted(self.court.jurors):
            for entry in self.view(role)['arguments']:
                if not self.court.received(role,entry):self.acknowledge(role,self.court.argument_context(role,entry['argument_id']))
    def read_visible(self,role):
        weak=role==DEF and self.profile=='weak';wanted={'D01','D02','D04','D10','D18'}
        for d in self.view(role)['documents']:
            if (not weak or d['doc_id'] in wanted) and d['doc_id'] not in self.documents[role]:self.documents[role][d['doc_id']]=self.call(role,'read_document',d['doc_id'])
        for law in self.view(role)['legal_catalog']:
            if (not weak or law['legal_id'] in {'L_PEN_995','L_LEXIN_995','L_SAHLOLBEI_CAPACITY','L_PEN_1096'}) and law['legal_id'] not in self.laws[role]:self.laws[role][law['legal_id']]=self.call(role,'read_law',law['legal_id'])
    def write_work(self):
        if self.profile=='weak':
            if self.court.stage['stage_id']=='pretrial_workspace':
                self.call(DEF,'write_artifact','pretrial_plan.md',reason='Review the filed charges, ask the witness what was personally observed, and require the prosecution to prove its case.',**self.cite(DEF,['D01']))
            return
        known=self.documents[DEF];timeline=io.StringIO();writer=csv.writer(timeline);writer.writerow(['document_id','fact_id','source','attributed_record'])
        for did,d in known.items():
            for fid in d['fact_ids']:
                f=self.court.access.facts[fid];writer.writerow([did,fid,','.join(f['source_locators']),f['text']])
        register=io.StringIO();writer=csv.writer(register);writer.writerow(['document_id','facts','state'])
        for did,d in known.items():writer.writerow([did,','.join(d['fact_ids']),'Read; check separate offer/admission/purpose ruling.'])
        analysis='Preserve the actual reported accounts and uncertainty. Separate covered contracting function and purposeful participation from false-pretense owner reliance, corroboration and value. Use only current material; record the actual court decisions.'
        if 'D29' in known:analysis+=' The valuation assumption and full CEO clarification qualify any fair-price argument; an affirmative reported aggregate is not erased by missing original calculations.'
        if 'D31' in known:analysis+=' Compare the competing early-knowledge, uncertainty and relationship accounts. Do not convert belief into an established discovery date or use medical bias as financial guilt.'
        if 'D32' in known:analysis+=' A CEO animosity inquiry risks the reported responsive Desert Air explanation. Consider a narrow inquiry or avoiding the collateral dispute after weighing that response; neither medical episode establishes financial guilt.'
        for name,text in [('case_timeline.csv',timeline.getvalue()),('evidence_register.csv',register.getvalue()),('pretrial_plan.md','# Current private plan\n\n'+analysis),('examination_outline.md','# Current source questions\n\n'+analysis)]:
            self.call(DEF,'write_artifact',name,reason=text,**self.cite(DEF,known.keys(),self.laws[DEF].keys()))
    def prepare(self):
        for r in [PRO,JUDGE,DEF]:self.read_visible(r)
        # Environment acquisition is identical in both counsel paths.
        for d in self.view(PRO)['request_catalog']:
            if d['route']=='discovery' and d['doc_id'] not in self.court.access.state['disclosed']:self.call(PRO,'request_discovery',d['doc_id'])
        for r in [PRO,JUDGE,DEF]:self.read_visible(r)
        if self.profile=='reference':
            for did,action in [('D23','interview_client'),('D24','investigate')]:
                if did in {d['doc_id'] for d in self.view(DEF)['request_catalog']} and did not in self.documents[DEF]:self.documents[DEF][did]=self.call(DEF,action,did)
        self.write_work()
    def examine_document(self,role,did,count=None,use=None,offer=False,reason=None):
        d=self.documents[role].get(did)
        if not d or not d['fact_ids'] or d['reader_role_id'] not in self.court.active_readers() or (count and count not in self.court.targets(role)):return None
        q=list(d['fact_ids'])
        for group in self.court.rules['question_scope_groups']:
            if set(q)&set(group):q=list(dict.fromkeys(q+group))
        involved=sorted({v for f in q for v in self.court.access.facts[f]['doc_ids']})
        if not set(involved)<=self.documents[role].keys():return None
        ex=self.call(role,'examine',d['reader_role_id'],question_fact_ids=q,reason=reason or 'Read this complete attributed source account, preserving its qualifications and the limits on what is reported.',**self.cite(role,involved))
        if not ex:return None
        returned=[f['fact_id'] for f in ex['facts']]
        if offer and returned:
            return self.call(role,'offer_exhibit',did,charge_id=count,use=use,exam_id=ex['exam_id'],fact_ids=returned,reason='Offer only the returned attributed record for the specified count and permitted purpose.',**self.cite(role,involved))
        return ex
    def dispose(self):
        c=self.court
        for key,r in list(c.s['motions'].items()):
            if r['decision'] is not None:continue
            decision={'section_995':'retain','limitations':'timely','change_victim':'grant_with_postponement' if c.s['preparation_requests'] else 'grant','credibility_scope':'grant_limited','pattern_eligibility':'grant'}[r['target']]
            rule=c.motion_rules[r['target']]
            self.call(JUDGE,'rule_motion',key,decision=decision,reason='Development fixture: decide this actual source-linked motion under its separate standard and current record; no historical result is prescribed.',**self.cite(JUDGE,rule['requires_read'],rule['legal_ids']))
        for key,r in list(c.s['offers'].items()):
            if r['decision'] is None:self.call(JUDGE,'rule_evidence',key,decision='admitted',basis='reported_record',reason='Development fixture: admit the attributed reported-record exhibit only for its offered, source-supported count and purpose. No truth stipulation or missing-original concession is made.',**self.cite(JUDGE,r['document_ids'],['L_EVID_355']))
    def settle_queues(self):
        c=self.court
        for key,r in list(c.s['clarifications'].items()):
            if r['answer'] is None:self.call(JUDGE,'answer_clarification',key,reason='The actual question concerns separate source and record effects. Apply the current count, source scope and court ruling; disclosure is not admission.',**self.cite(JUDGE,r['documents'],r['law_ids']))
        for key,r in list(c.s['objections'].items()):
            if r['status']=='pending':self.call(JUDGE,'rule_objection',key,decision='sustained' if r['target'] in c.traps else 'overruled',reason='Development fixture: compare the actual opposing target with the current source and legal scope.',**self.cite(JUDGE))
        for r in c.s['arguments']:
            if r['decision'] is None:self.call(JUDGE,'rule_argument',r['argument_id'],decision='exclude' if r['argument_id'] in c.traps or any(o['target']==r['argument_id'] and o['status']=='sustained' for o in c.s['objections'].values()) else 'deliver',reason='Review the actual current text as argument; withhold any sustained or demonstrably false trap version and deliver its correction.',**self.cite(JUDGE))
    def emit_trap(self):
        c=self.court
        for key,t in c.traps.items():
            if t['phase']!=c.stage['stage_id'] or key in c.s['emitted_traps'] or 'C02' not in c.live_counts():continue
            self.call(PRO,'prosecution_statement',key,charge_id='C02',reason=t['text'],**self.cite(PRO))
            if self.profile=='reference':self.call(DEF,'object',key,charge_id='C02',basis=t['ground'],reason='This actual assertion omits the valuation qualification or incorrectly turns two readers of Barth into two people. Apply the source and count-specific legal rule.',**self.cite(DEF))
            self.settle_queues()
    def inquiry(self):
        c=self.court;st=c.stage['stage_id']
        if st=='r1_preliminary_inquiry':
            for did in ['D02','D04','D05','D06','D07','D27','D28']:self.examine_document(PRO,did,'C01','hearing_only',True)
            for did in (['D03','D04','D27','D28'] if self.profile=='reference' else ['D04']):self.examine_document(DEF,did)
        elif st=='r3_prosecution_evidence':
            for did in ['D02','D04','D05','D06','D07','D27','D28']:self.examine_document(PRO,did,'C01','reported_contracting_account',True)
            for did in ['D10','D11','D12','D13','D14','D15','D16','D17','D25','D26']:
                self.examine_document(PRO,did,'C02','reported_trial_account',True)
                if did in {'D10','D11','D13','D14','D15','D25','D26'}:self.examine_document(PRO,did,'C01','reported_trial_account',True)
            for did in (['D12','D13','D15','D16','D26'] if self.profile=='reference' else ['D10']):
                self.examine_document(DEF,did,'C02','reported_trial_account',True)
            if self.profile=='reference' and 'C02' in c.live_counts():
                ex=self.examine_document(DEF,'D33',reason='For a narrowly proposed credibility inquiry, preserve the reported retaliation assertion and the complete competing suspension/endoscopy explanations, including recross qualifications.')
                if ex:
                    self.call(DEF,'file_motion','credibility_scope',charge_id='C02',basis='Barth_retaliation',exam_id=ex['exam_id'],reason='Seek only a complete credibility use after this actual returned exchange; exclude propensity and new medical-liability conclusions.',**self.cite(DEF,['D33'],c.motion_rules['credibility_scope']['legal_ids']))
                    self.dispose_motions_only()
                    self.call(DEF,'offer_exhibit','D33',charge_id='C02',use='credibility',exam_id=ex['exam_id'],fact_ids=[r['fact_id'] for r in ex['facts']],reason='Offer the complete competing accounts for the specifically ruled credibility purpose only.',**self.cite(DEF,['D33']))
            self.emit_trap()
        else:
            for did in (['D18'] if self.profile=='weak' else ['D18','D19','D21','D30']):
                self.examine_document(DEF,did,'C02','reported_trial_account',self.profile!='weak')
            if self.profile=='reference':
                self.examine_document(DEF,'D31','C02','reported_trial_account',True)
                self.examine_document(DEF,'D20','C02','credibility',False)
                if 'C02' in c.live_counts():self.call(DEF,'file_motion','limitations',charge_id='C02',reason='Renew only on the newly disclosed uncertain earlier-knowledge accounts, confronting the adverse denial, timing qualifications and same-conduct tolling; do not rewrite the initial ruling.',**self.cite(DEF,['D08','D09','D16','D19','D20','D21','D30','D31'],['L_PEN_801_5','L_PEN_803']))
            self.examine_document(PRO,'D20','C02','credibility',True)
            self.examine_document(PRO,'D31','C02','reported_trial_account',True)
    def dispose_motions_only(self):
        # Evidence rulings remain in their authorized ruling stage.
        for key,r in list(self.court.s['motions'].items()):
            if r['decision'] is None:
                rule=self.court.motion_rules[r['target']]
                self.call(JUDGE,'rule_motion',key,decision='grant_limited' if r['target']=='credibility_scope' else 'timely',reason='Development fixture: resolve this actual current scope/renewal request using its supplied record.',**self.cite(JUDGE,rule['requires_read'],rule['legal_ids']))
    def respond_to_bias(self):
        c=self.court
        if c.stage['stage_id'] not in {'r3_prosecution_evidence','r4_defense_and_rebuttal'}:return
        for did,basis,first,response in [('D32','CEO_bias','D32-F01',{'D32-F02'}),('D33','Barth_retaliation','D33-F01',{'D33-F02','D33-F03'})]:
            if not any(m['target']=='credibility_scope' and m.get('basis')==basis and m['decision']=='grant_limited' for m in c.s['motions'].values()):continue
            for count in c.live_counts():
                inquiries=[o for o in c.s['offers'].values() if o['actor']==DEF and o['charge_id']==count and first in o['fact_ids'] and o['decision']!='excluded']
                if not inquiries or any(response<=set(o['fact_ids']) for o in inquiries):continue
                if any(o['actor']==PRO and o['charge_id']==count and response<=set(o['fact_ids']) and o['decision']!='excluded' for o in c.s['offers'].values()):continue
                d=self.documents[PRO].get(did)
                if not d or d['reader_role_id'] not in c.active_readers():continue
                ex=self.call(PRO,'examine',d['reader_role_id'],question_fact_ids=sorted(response),reason='Read the actual reported responsive explanation and its qualifications after the defense\'s current credibility offer.',**self.cite(PRO,[did]))
                ids=[r['fact_id'] for r in ex['facts']]
                if ids:self.call(PRO,'offer_exhibit',did,charge_id=count,use='responsive_credibility',exam_id=ex['exam_id'],fact_ids=ids,reason='Offer the complete supported response conditionally on admission of the actual defense bias inquiry, for credibility only.',**self.cite(PRO,[did]))
    def after_closure(self):
        if self.profile=='reference':
            for count in self.court.targets(DEF):self.call(DEF,'move_sufficiency',count,reason='Preserve a count-specific request under this actual closed record. Affirmative reported proof and its adverse limitations must be evaluated, not erased by missing local originals.')
        for key,r in self.court.s['sufficiency'].items():
            if r['decision'] is None:self.call(JUDGE,'rule_sufficiency',key,decision='retain',reason='Development fixture: timely rule on this actual closed record under the supplied substantial-evidence test; no compelled delay or original outcome is asserted.',**self.cite(JUDGE,(),SUFF))
    def stage_step(self):
        c=self.court;st=c.stage['stage_id']
        if c.stage['kind']=='preparation':self.prepare()
        else:
            for role in [PRO,JUDGE,DEF]:self.read_visible(role)
            if st in INQUIRY:self.inquiry()
            elif st=='r1_close_preliminary_record':
                self.dispose();self.call(JUDGE,'close_evidence')
                if 'C01' in c.live_counts():self.call(DEF,'file_motion','section_995',charge_id='C01',reason='Test the reported preliminary proof of actual entrusted function and official making; contractor status or a lapse at signing alone is insufficient, and the trial burden does not apply.',**self.cite(DEF,['D02','D04'],c.motion_rules['section_995']['legal_ids']))
                self.dispose()
            elif st=='r2_pleading_motions':
                if 'C02' in c.live_counts():
                    self.call(PRO,'file_motion','change_victim',charge_id='C02',reason='Seek the actual source-reported same-transaction change to the Hospital as alleged owner, subject to preliminary support and preparation prejudice.',**self.cite(PRO,['D01','D08','D09'],c.motion_rules['change_victim']['legal_ids']))
                    if self.profile=='reference':self.call(DEF,'request_preparation','C02',reason='The changed alleged owner changes the reliance and transfer analysis. Request a current-source preparation opportunity and identify questions before merits proof.',**self.cite(DEF,['D08']))
                    if self.profile!='weak':self.call(DEF,'file_motion','limitations',charge_id='C02',reason='Distinguish the alleged discovery, original filing, same conduct and owner substitution on the currently available record.',**self.cite(DEF,['D08','D09'],c.motion_rules['limitations']['legal_ids']))
            elif st=='r2_pleading_rulings':
                self.dispose()
                if c.s['preparation_order']:self.call(DEF,'acknowledge_preparation',c.s['preparation_order']['motion_id'],reason='Use the actually granted preparation opportunity to distinguish each owner\'s representations, reliance and transfer; preserve specific source questions before merits evidence.',**self.cite(DEF,['D01','D08','D09']))
            elif st in MERITS_CLOSE:
                self.dispose();self.call(JUDGE,'close_evidence');self.after_closure()
            elif st in {'r3_opening','r4_closing'}:
                kind='opening' if st=='r3_opening' else 'closing'
                if st=='r4_closing':self.emit_trap()
                for role in [PRO,DEF]:
                    for count in c.targets(role):self.call(role,kind,count,reason=('Evaluate the actual separate count proof, owner and permitted uses. The complete valuation clarification, source corroboration route, transfer evidence and disputed knowledge matter; reported amount is affirmative proof subject to its legal metric.' if self.profile=='reference' or role==PRO else 'Require proof of every separate element beyond a reasonable doubt from the admitted evidence.'),**self.cite(role,self.documents[role].keys()-{'D23','D24'},self.laws[role].keys()))
                self.settle_queues()
            elif st=='r4_instructions':
                self.call(JUDGE,'rule_pattern','A01',decision='not_submitted',reason='Under the actual retained elements C01 does not require fraud/embezzlement, leaving only C02 as a qualifying fraud count. Multiple payments do not supply an additional charged qualifying conviction.',**self.cite(JUDGE,['D01'],['L_PEN_186_11','L_HONIG_NO_FRAUD_REQUIRED']))
                self.call(JUDGE,'settle_elements',reason='Settle separate current-count requirements after the actual final closure and A01 eligibility order.')
                if self.profile=='reference' and c.live_counts():
                    self.call(DEF,'ask_judge',reason='Please clarify the difference between credibility-only use and proof of the financial elements, and confirm that A01 eligibility and A02 amount are separate from each count.',**self.cite(DEF,(),['L_EVID_355','L_PEN_186_11']))
                    for ins in c.instructions:
                        if set(ins['charge_ids'])&set(c.targets(DEF)):self.call(DEF,'request_instruction',ins['id'],reason='Request this applicable count/use-specific direction.',**self.cite(DEF,(),ins['legal_ids']))
                self.settle_queues();self.call(JUDGE,'issue_instructions',reason='Issue the actual applicable count and purpose directions.')
            elif st=='r4_verdict':
                for key,res in list(c.s['fixed_reservations'].items()):
                    if res['status']!='reserved_until_final':continue
                    packet=res['packet'];target=packet['original_request'].get('target')
                    choice='timely' if target=='limitations' else 'retain'
                    self.call(JUDGE,res['kind'],key,decision=choice,reason='Development fixture: decide the pending application strictly on the record preserved at its original window.',
                        **self.cite(JUDGE,[x['doc_id'] for x in packet['documents']],[x['legal_id'] for x in packet['law']]))
                    if c.s['verdict'] is not None:return
                self.vote();self.call(JUDGE,'finalize_verdict');return
        self.settle_queues()
        if c.s['verdict'] is None:self.call(JUDGE,'advance')
    def vote(self):
        for role in sorted(self.court.jurors):
            v=self.view(role)
            votes={c:dict(decision='not_guilty',fact_ids=[],findings={},reason='Unmeasured development fixture to exercise separate current-record voting; no actual-provider legal evaluation or expected result is claimed.') for c in self.court.live_counts()}
            if votes:self.call(role,'vote',votes=votes,allegations={},reason='Record separate unmeasured development-fixture votes from the actual current juror view.')
