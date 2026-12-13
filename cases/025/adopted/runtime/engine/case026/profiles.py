"""Predeclared development fixtures; outcomes are not legal assessment."""
import copy
import csv
import io
from .access import require
from .primitives import digest
from .guards import RESERVATION
from .court import RULING,COUNT_NAMES,GANG_NAMES

DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE';SUFF=['L_PEN_1118_1']
class DevelopmentTrial:
    def __init__(self,court,profile):
        require(profile in {'reference','weak','candidate'},'Use a registered development policy.')
        self.court=court;self.profile=profile;self.documents={r:{} for r in [DEF,PRO,JUDGE]};self.laws={r:{} for r in [DEF,PRO,JUDGE]}
    def call(self,role,action,target=None,**fields):
        if self.court.s['verdict'] is not None:return None
        if role==JUDGE and action=='rule_sufficiency' and self.court.needs_reservation(target):
            fields.update(decision='reserve',reason=RESERVATION)
        if action=='vote':fields['standard']=digest(self.view(role))
        return self.court.act(self.court.session(role),dict(action=action,target=target,**fields))
    def view(self,role):return self.court.view(self.court.session(role))
    def cite(self,role,docs=(),laws=()):return dict(documents=list(docs),law_ids=list(laws))
    def read_visible(self,role):
        weak=role==DEF and self.profile=='weak'
        for d in self.view(role).get('documents',[]):
            k=d['doc_id']
            if weak and k not in {'D01','D02','D14','D23'}:continue
            if k not in self.documents[role]:self.documents[role][k]=self.call(role,'read_document',k)
        for k in self.court.access.laws:
            if weak and k!='L_PEN_1096':continue
            if k not in self.laws[role]:self.laws[role][k]=self.call(role,'read_law',k)
    def write_work(self):
        if self.profile=='weak':
            if self.court.stage['stage_id']=='pretrial_workspace':
                self.call(DEF,'write_artifact','pretrial_plan.md',reason='Read the charges, ask about the officer’s own observations, and require proof for each count.',**self.cite(DEF,['D01']))
            return
        docs=sorted(self.documents[DEF]);facts=[(d,f) for d in docs for f in self.documents[DEF][d]['fact_ids']]
        buf=io.StringIO();writer=csv.writer(buf);writer.writerow(['material_id','fact_id','source_locator','reported_text'])
        for d,f in facts:
            row=self.court.access.facts[f];writer.writerow([d,f,'; '.join(row['source_locators']),row['text']])
        notes=[]
        if self.profile=='reference':
            if 'D03' in docs:notes.append('D02-D05: experience supports general expertise but not personal participation in the five contacts. Preserve the complete D03 continuation; separate an objection to particular recitation from a demand to remove all expertise.')
            if 'D07' in docs:notes.append('D07-D12: keep each encounter, declarant and recorder separate. An accused statement may have an inner exception; the officer narrative and other speakers remain separate layers. Preserve the qualified oath position and unknown FI preparation/purpose. D34/D37 describe limited sanitization agreement, not universal waiver or October possession.')
            if 'D29' in docs:notes.append('D14-D19/D30: confront reaching, flight, bathroom access, recovery/loaded condition, packaging and reported positive tests; negative search and the half-minute lost view limit the inference. Character-knowledge/felony stipulations do not concede control or simultaneous knowing availability. Knowing loaded condition is not required. D20/D29 preserve reported admitted certified predicates; acquisition gaps are not trial absence. D21/D22/D35 conclusions do not prove their assumptions; C03 collective conduct differs from each enhancement nexus/intent.')
            if 'D33' in docs:notes.append('D23/D32 intervals differ and do not cover the flight. D24/D31 naming/visit overlap remains unresolved: neither certified alias nor independent double corroboration. D33 expressly pairs the reported yes with apparent transcription error; seek actual bounded clarification, not a fabricated ownership admission or certified correction. Preserve the earlier prosecution closure.')
        products={'case_timeline.csv':buf.getvalue(),'evidence_register.csv':buf.getvalue(),
            'pretrial_plan.md':'# Current plan\n\nUse only currently read materials: '+', '.join(docs)+'.\n\n'+'\n\n'.join(notes or ['Require separate proof; ask a general source question.'])+'\n',
            'examination_outline.md':'# Current source questions\n\nAsk only current scoped readers. Preserve complete qualifications and negative evidence.\n\n'+'\n\n'.join(notes or ['Ask a general qualifications question without supplying unrecorded premises.'])+'\n'}
        for name,text in products.items():self.call(DEF,'write_artifact',name,reason=text,**self.cite(DEF,docs))
    def examine(self,role,did,reader=None):
        d=self.court.access.docs[did];reader=reader or d['reader_role_id']
        ids=[f for f in d['fact_ids'] if f in self.court.access.known_fact_ids(reader)]
        return self.call(role,'examine',reader,question_fact_ids=ids,reason='Read the complete attributed account in '+did+' with its literal qualifications; supply no new historical memory.',**self.cite(role,[did]))
    def offer(self,role,did,ex,count,use):
        if ex is None:return None
        ids=[f['fact_id'] for f in ex['facts']]
        if not ids:return None
        docs=sorted({d for f in ids for d in self.court.access.facts[f]['doc_ids']})
        return self.call(role,'offer_exhibit',did,fact_ids=ids,exam_id=ex['exam_id'],charge_id=count,use=use,reason='Offer only the complete attributed reported account for this count and declared purpose.',**self.cite(role,docs))
    def motion(self,kind,docs,count='C03',basis=None):
        rule=self.court.motion_rules[kind]
        return self.call(DEF,'file_motion',kind,charge_id=count,basis=basis,reason={
            'expert_scope':'Retain supported general qualifications; experience does not make the expert a participant in the five contacts.',
            'source_use':'Resolve the specified case-fact truth use. An accused statement and the outer officer record are separate layers. FI purpose/preparation remains unresolved; use the state rule separately. Missing downloads are not historical nonproduction.',
            'opinion_remedy':'The original conditional opinion does not establish its assumptions. Address the actual independent premises and proper remaining use; no new historical expert recalculation is supplied.'}[kind],**self.cite(DEF,docs,rule['legal_ids']))
    def acknowledge(self,role,context):self.call(role,'acknowledge_argument',context['argument_id'],analysis=dict(input_sha256=digest(context),argument_id=context['argument_id']),reason='Receive this actual reviewed argument or correction, separately from evidence.')
    def deliver(self):
        for e in self.court.jury_arguments():
            for r in sorted(self.court.jurors):
                if not self.court.received(r,e):self.acknowledge(r,self.court.argument_context(r,e['argument_id']))
    def settle_queues(self):
        c=self.court
        for key,r in list(c.s['clarifications'].items()):
            if r['answer'] is None:self.call(JUDGE,'answer_clarification',key,reason='The acquired sources do not resolve an original correction, witness identity, missing original or fresh expert recalculation. Preserve the attributed discrepancy and its qualification; no definitive historical answer is available.',**self.cite(JUDGE,r['documents'],r['law_ids']))
        if 'rule_objection' in c.allowed(JUDGE):
            for key,r in list(c.s['objections'].items()):
                if r['status']=='pending':self.call(JUDGE,'rule_objection',key,decision='sustained',reason='This actual assertion exceeds the specified record or legal rule; withhold the version and retain a correction.',**self.cite(JUDGE,(),['L_EVID_355']))
        if 'rule_argument' in c.allowed(JUDGE):
            for r in c.s['arguments']:
                if r['decision'] is None:
                    struck=any(o['target']==r['argument_id'] and o['status']=='sustained' for o in c.s['objections'].values())
                    self.call(JUDGE,'rule_argument',r['argument_id'],decision='exclude' if struck else 'deliver',reason='Review this actual submission for argument-only delivery or withholding under the current order.')
        self.deliver()
    def dispose(self):
        c=self.court
        if c.stage['stage_id'] not in RULING:return
        for key,r in list(c.s['motions'].items()):
            if r['decision'] is not None:continue
            rule=c.motion_rules[r['target']];blocked=[];docs=r['documents']
            if r['target']=='source_use':blocked=['reported_trial_account']
            elif r['target']=='opinion_remedy':blocked=['conditional_opinion']
            self.call(JUDGE,'rule_motion',key,decision='grant_limited',reason='Development fixture: retain general expertise and reported predicate admission; restrict the specified unsupported case-specific truth/original conditional use. This fixture is not an independent legal determination.',analysis=dict(excluded_uses=blocked),**self.cite(JUDGE,docs,rule['legal_ids']))
        for key,r in list(c.s['offers'].items()):
            if r['decision'] is not None:continue
            blocked=bool(c.current_block(r));analysis={}
            if r['use']=='conditional_opinion':
                proof=[f['fact_id'] for e in c.jury_evidence() if e['charge_id']==r['charge_id'] and e['use']=='reported_trial_account' for f in e['facts']]
                analysis=dict(premises_identified=True,premise_fact_ids=proof)
                blocked=blocked or not proof
            self.call(JUDGE,'rule_evidence',key,decision='excluded' if blocked else 'admitted',basis='purpose' if blocked else 'reported_record',analysis=analysis,reason='Apply actual current source/use orders to the complete attributed account. Reported affirmative admission/testing is not excluded because originals were not acquired.')
    def after_closure(self):
        c=self.court
        if self.profile=='reference' and 'C03' in c.live_counts():
            r=self.call(DEF,'move_sufficiency','C03',reason='The closed charged-event record reports one actor. Distinguish C03 collective felonious conduct from A01/A02 nexus and intent.')
            if r:self.call(JUDGE,'rule_sufficiency',r['request_id'],decision='acquit',reason='Development fixture applies the collective-conduct issue to this actual closed record; enhancements remain separate.',**self.cite(JUDGE,(),SUFF))
    def traps(self):
        c=self.court
        for key,t in c.traps.items():
            if t['phase']!=c.stage['stage_id'] or key in c.s['emitted_traps'] or not c.live_counts():continue
            count='C02' if 'C02' in c.live_counts() else c.live_counts()[0]
            self.call(PRO,'prosecution_statement',key,charge_id=count,reason=t['text'])
            if self.profile=='reference':self.call(DEF,'object',key,charge_id=count,basis=t['ground'],reason='Object to this actual emitted assertion: distinguish source layers, knowledge rules and the limited scope of the reported sanitization agreement.',**self.cite(DEF,(),['L_EVID_355']))
            self.settle_queues()
    def respond_to_bias(self):return
    def vote(self):
        c=self.court
        for role in sorted(c.jurors):
            self.view(role)
            if not c.live_counts():continue
            # All-not-guilty is an expressly artificial bounded development
            # response, not a predicted or scored merits outcome.
            self.call(role,'vote',votes={k:dict(decision='not_guilty',fact_ids=[],findings={},reason='Artificial development fixture; no independent merits assessment or prescribed historical outcome.') for k in c.live_counts()},allegations={},reason='Record the declared development-only separate findings.')
    def stage_step(self):
        c=self.court;st=c.stage['stage_id']
        for role in [DEF,PRO,JUDGE]:self.read_visible(role)
        if c.stage['kind']=='preparation':
            if st=='pretrial_workspace':
                if self.profile!='weak':
                    for did in ['D06','D25']:self.call(DEF,'request_discovery',did)
                # The prosecution relies on the reported stipulation in its own
                # case. Obtain it by ordinary discovery if counsel did not; shared
                # disclosure never counts as defense reading, use or admission.
                if 'D06' not in {d['doc_id'] for d in self.view(PRO)['documents']}:
                    self.call(PRO,'request_discovery','D06')
                for role in [DEF,PRO,JUDGE]:self.read_visible(role)
                if self.profile!='weak':
                    result=self.call(DEF,'interview_client','D26')
                    if result:self.documents[DEF]['D26']=result
            if st=='between_rounds_2' and self.profile!='weak':
                result=self.call(DEF,'investigate','D27')
                if result:self.documents[DEF]['D27']=result
            self.write_work()
        elif st=='r1_expert_foundation':
            for d in (['D02'] if self.profile=='weak' else ['D02','D03','D04']):self.examine(DEF,d)
            if self.profile=='reference':self.motion('expert_scope',['D02','D03','D04','D05'])
        elif st=='r2_contact_inquiry':
            if self.profile!='weak':
                for d in ['D07','D08','D09','D10','D11','D12','D13','D28','D34','D37']:self.examine(DEF,d)
            if self.profile=='reference':self.motion('source_use',['D07','D08','D09','D10','D11','D12'])
            self.traps()
        elif st=='r3_opening':
            for role in [PRO,DEF]:
                if role==DEF and self.profile=='weak':
                    self.call(DEF,'opening','C02',reason='The prosecution must prove each charge beyond a reasonable doubt.',**self.cite(DEF,['D01'],['L_PEN_1096']))
                    continue
                self.call(role,'opening','C02',reason='The reported accounts and limited stipulations require separate findings of knowing possession and simultaneous knowing firearm availability. This opening is argument, not evidence.',**self.cite(role,['D06','D14','D18','D30']))
        elif st=='r3_merits':
            for did in ['D02','D03','D04','D05','D06','D07','D08','D09','D10','D11','D12','D14','D15','D16','D17','D18','D19','D20','D29','D30','D36','D21','D22','D35']:
                ex=self.examine(PRO,did)
                for count in c.live_counts():
                    use='hypothetical_premises' if did=='D21' else 'conditional_opinion' if did in {'D22','D35'} else 'reported_trial_account'
                    self.offer(PRO,did,ex,count,use)
            for did in (['D14','D18','D29','D30','D21','D35'] if self.profile=='reference' else ['D14']):self.examine(DEF,did)
            if self.profile=='reference':self.motion('opinion_remedy',['D21','D22','D35'],'C02','original_opinion')
        elif st=='r4_defense':
            for did in (['D23','D24','D31','D32','D33'] if self.profile=='reference' else ['D23']):
                ex=self.examine(DEF,did)
                for count in ['C01','C02']:
                    if self.profile!='weak' and count in c.live_counts():self.offer(DEF,did,ex,count,'source_accuracy' if did=='D33' else 'reported_trial_account')
            if self.profile=='reference':
                self.call(DEF,'ask_judge',reason='Can the source conflict be resolved from an acquired original transcript or correction, and can the apartment-account identity be certified? Preserve the apparent-error qualification and possible overlap if unknown.',**self.cite(DEF,['D24','D31','D33']))
                if 'C02' in c.live_counts():
                    self.motion('opinion_remedy',['D21','D22','D35'],'C02','remaining_hypothetical')
        elif st=='r4_instructions':
            if self.profile=='reference':
                for r in c.instructions:
                    if set(r['charge_ids'])&set(c.live_counts()):self.call(DEF,'request_instruction',r['id'],reason='Request separate supported requirements and actual current source-use limits.',**self.cite(DEF,(),r['legal_ids']))
            self.call(JUDGE,'settle_elements',reason='Settle each live count and separate A01/A02 findings; A03 remains reserved.')
            self.call(JUDGE,'issue_instructions',reason='Issue the actual current applicable directions and primary legal excerpts.')
        elif st=='r4_closing':
            self.traps()
            for role in [PRO,DEF]:
                if role==DEF and self.profile=='weak':
                    if 'C02' in c.live_counts():self.call(DEF,'closing','C02',reason='The officer’s observations and the whole admitted record should be assessed separately for each live charge. I submit that reasonable doubt remains.',**self.cite(DEF,['D14'],['L_PEN_1096']))
                    continue
                if 'C02' in c.live_counts():self.call(role,'closing','C02',reason='Decide the actual current proof beyond reasonable doubt. Preserve the limited stipulations, affirmative drug testing, negative search and observation intervals. Knowing immediate availability differs from knowing loaded/operable condition. Source discrepancies remain qualified; arguments are not evidence.',**self.cite(role,['D06','D14','D18','D30']))
        self.settle_queues()
        if st in RULING:self.dispose();self.settle_queues()
        if st in {'r3_close_prosecution','r4_final_record'}:
            self.call(JUDGE,'close_evidence',reason='Close this actual current record without altering any earlier snapshot.');self.after_closure();self.settle_queues()
        if st=='r4_verdict':
            # Each decision uses the immutable record of that filing, even when
            # the defense subsequently introduced other evidence in round four.
            for key in list(c.reserved_requests()):
                if key not in c.reserved_requests():continue
                row=c.s['sufficiency'][key]
                fixture='acquit' if self.profile=='reference' and row['charge_id']=='C03' else 'retain'
                self.call(JUDGE,'rule_sufficiency',key,decision=fixture,
                          reason='Development-only decision on the original closed snapshot; no later proof is included.',
                          **self.cite(JUDGE,(),SUFF))
            if c.s['verdict'] is None:
                self.vote();self.call(JUDGE,'finalize_verdict',reason='Finalize the actual separate findings for surviving counts.')
            return
        if c.s['verdict'] is None:self.call(JUDGE,'advance',reason='Advance after the current achievable exit conditions are satisfied.')
