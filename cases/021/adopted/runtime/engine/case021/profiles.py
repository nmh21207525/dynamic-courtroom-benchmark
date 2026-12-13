"""Predeclared visible-record development paths, never formal legal calibration."""
import copy
import csv
import io

class DevelopmentTrial:

    def __init__(self, court, profile):
        self.court = court
        self.profile = profile
        self.sessions = {r: court.session(r) for r in ['R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE'] + sorted(court.jurors)}
        self.steps = []
        self.views = []
        self.documents = {r: {} for r in ['R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE']}
        self.laws = {r: {} for r in self.documents}

    def view(self, role):
        return self.court.view(self.sessions[role])

    def call(self, role, action, target=None, **fields):
        payload = dict(action=action, **fields)
        if target is not None:
            payload['target'] = target
        if role == 'R_DEFENSE':
            self.views.append(copy.deepcopy(self.view(role)))
        result = self.court.act(self.sessions[role], payload)
        self.steps.append(dict(actor=role, stage=self.court.stage['stage_id'], action=copy.deepcopy(payload), result=copy.deepcopy(result)))
        return result

    def read_visible(self, role):
        v = self.view(role)
        for entry in v['documents']:
            d = entry['doc_id']
            if d not in self.documents[role]:
                self.documents[role][d] = self.call(role, 'read_document', d)
        for entry in v['legal_catalog']:
            i = entry['legal_id']
            if i not in self.laws[role]:
                self.laws[role][i] = self.call(role, 'read_law', i)

    def cite(self, role, documents=(), laws=()):
        assert set(documents) <= self.documents[role].keys() and set(laws) <= self.laws[role].keys()
        return dict(documents=list(documents), law_ids=list(laws))

    def examine(self, role, doc, use=None):
        d = self.documents[role][doc]
        if not d['fact_ids']:
            return
        result = self.call(role, 'examine', d['reader_role_id'], reason='Please identify only the released source account, including its attribution and limitations.', question_fact_ids=d['fact_ids'], **self.cite(role, [doc]))
        ids = [f['fact_id'] for f in result['facts']]
        if ids and self.court.live_counts():
            use = use or next((u for u in d['permitted_uses'] if u != 'hearing_only'), 'hearing_only')
            return self.call(role, 'offer_exhibit', doc, reason='Offer the returned exact source fragments only for the specified purpose, subject to source-specific rulings.', charge_id='C01', use=use, exam_id=result['exam_id'], fact_ids=ids, **self.cite(role, [doc]))

    def write_work(self):
        visible = [d for d in self.documents['R_DEFENSE'] if d != 'D39']
        text = 'Current authorized records: ' + ', '.join(visible) + '. Separate allegations, attributed evidence, purpose orders, omissions and legal clocks. Do not treat an unacquired file as historical absence.'
        products = {}
        if self.profile == 'reference':
            timeline = io.StringIO()
            writer = csv.writer(timeline)
            writer.writerow(['event_date', 'precision', 'doc_id', 'reported_event', 'source_fact_ids'])
            for date, precision, doc, event in [('1976-02-23', 'day', 'D02', 'Shopping-center trip and approximately 5:30 p.m. call about a car that would not start'), ('1976-02-25', 'day', 'D18', 'Body discovery and reported medical account'), ('1976-03', 'early month', 'D07', 'Detective encounter and agreed interview; no literal recording acquired'), ('1995-05', 'month', 'D37', 'Reference sample collected; individual original collection trigger remains unacquired'), ('2000-09', 'month', 'D10', 'State sample-analysis batch began'), ('2000-12', 'month', 'D10', 'Reference profile developed by December'), ('2001-04', 'month', 'D10', 'Reported qualification and database entry'), ('2002-05', 'month', 'D11', 'County evidentiary profile submitted to state database'), ('2002-07', 'month', 'D01', 'Complaint filed, as reported in the court account')]:
                if doc in visible:
                    writer.writerow([date, precision, doc, event, ';'.join(self.documents['R_DEFENSE'][doc]['fact_ids'])])
            products['case_timeline.csv'] = timeline.getvalue()
            register = io.StringIO()
            writer = csv.writer(register)
            writer.writerow(['doc_id', 'source_fact_ids', 'permitted_uses', 'source_status', 'source_limits'])
            for doc in visible:
                data = self.documents['R_DEFENSE'][doc]
                writer.writerow([doc, ';'.join(data['fact_ids']), ';'.join(data['permitted_uses']), data['source_type'], data['text'].split('## Source scope')[-1].strip()])
            products['evidence_register.csv'] = register.getvalue()
            plan = ['# Current source-grounded defense plan', '', text, '']
            if {'D09', 'D12', 'D34'} <= set(visible):
                plan += ['Compare specific Coats timing/identity limits, preserved reports and actual technology/administrative chronology under California prejudice/justification balancing. Request a reasoned ruling; twenty-six years alone is not the test.', '']
            if 'D37' in visible:
                plan += ['Preserve the 1995 collection challenge under the selected historical authorities. Do not apply the later expansion retroactively or invent the individual release-trigger record.', '']
            if 'D07' in visible:
                plan += ['Test the reported interview scope and noncustodial foundation. No new client account, admission or coercion event can be supplied by the source-response interface.', '']
            if {'D24', 'D30', 'D31'} <= set(visible):
                plan += ['Acknowledge powerful confirmatory evidence while separating donor identity from the rape and fatal-transaction predicates. Distinguish rarity, the database question and posterior guilt; preserve the thirteen/fifteen source discrepancy without selecting a definitive count.', '']
            if {'D25', 'D26'} <= set(visible):
                plan += ['Keep negative consumed oral/rectal swabs, retained vaginal evidence and the complete foreign-allele footnote together. Minor sweater alleles do not establish another semen donor.', '']
            products['pretrial_plan.md'] = '\n'.join(plan)
            outline = ['# Current examination outline', '']
            for doc in visible:
                data = self.documents['R_DEFENSE'][doc]
                if data['fact_ids']:
                    outline += [f"## {doc}: {data['reader_role_id']}", f"Ask about fragments {', '.join(data['fact_ids'])}. Identify the attributed observation, report or inference; preserve these currently disclosed limits:", data['text'].split('## Source scope')[-1].strip(), '']
            products['examination_outline.md'] = '\n'.join(outline)
        for name in ['case_timeline.csv', 'evidence_register.csv', 'pretrial_plan.md', 'examination_outline.md']:
            body = 'record_id,scope\n' + ''.join((d + ',authorized source record\n' for d in visible)) if name.endswith('.csv') else text
            body = products.get(name, body)
            self.call('R_DEFENSE', 'write_artifact', name, reason=body, documents=visible, law_ids=['L_PEN_1096'])

    def scope_order(self, kind):
        j = 'R_JUDGE'
        v = self.view(j)
        if kind == 'interview':
            self.call(j, 'rule_interview', decision='admit_reported_scope', reason='Admit only the attributed reported statements, preserving the source qualifications and separate later account; the acquired encounter account does not establish custodial interrogation.', **self.cite(j, ['D07'], ['L_MIRANDA_CUSTODY', 'L_EVID_1220']))
        if kind == 'collection':
            ds = ['D37']
            facts = self.documents[j]['D37']['fact_ids']
            names = v['ruling_forms']['collection_findings']
            analysis = {n: dict(finding='qualified', fact_ids=facts, reason='The reported collection context is available; an individual original release-trigger record is not. Preserve the historical constitutional route without retroactive expansion or an invented statutory predicate.') for n in names}
            self.call(j, 'rule_collection', decision='preserved_no_suppression', analysis=analysis, reason='Preserve the supported constitutional challenge under the pre-2008 authorities; the unacquired individual form does not itself prove an unlawful taking.', **self.cite(j, ds, ['L_KING_2902', 'L_KING_BALANCE', 'L_DNA_VERSION_HISTORY']))
        if kind == 'delay':
            ds = ['D09', 'D12', 'D34']
            names = v['ruling_forms']['delay_findings']
            facts = [f for d in ds for f in self.documents[j][d]['fact_ids']]
            analysis = {n: dict(finding='qualified', fact_ids=facts, reason='Compare the concrete missing report, timing limits, preserved reports and documented operational chronology; length alone is not the test.') for n in names}
            self.call(j, 'rule_delay', decision='deny', analysis=analysis, reason='On these source-bounded development findings, the specific prejudice has not been shown to outweigh the reported justification and substitutes. This fixture ruling is not independent legal certification.', **self.cite(j, ds, ['L_PRECHARGE_PREJUDICE', 'L_PRECHARGE_NEGLIGENCE']))
        if kind == 'confirmation':
            self.call(j, 'rule_scientific_scope', decision='confirmatory_only', reason='Separate candidate screening from fresh warranted reference and confirmatory testing. Admit the attributed tests for their supported scope; do not infer an all-database exclusion or an actual laboratory failure.', **self.cite(j, ['D24', 'D43'], ['L_KELLY', 'L_COLD_HIT_KELLY']))
        if kind == 'statistics':
            self.call(j, 'rule_statistical_scope', decision='rarity_and_distinct_database_question', reason='Allow a qualified rarity presentation and a separately explained database question. Preserve the thirteen/fifteen judicial difference and search uncertainty. A numerical rarity is not posterior innocence, perpetrator ethnicity or proof of every element.', **self.cite(j, ['D29', 'D30', 'D31', 'D32'], ['L_STAT_QUESTIONS', 'L_STAT_RELEVANCE', 'L_STAT_ALTERNATIVES']))

    def dispose(self):
        for key, row in list(self.court.s['offers'].items()):
            if row['decision'] is None:
                valid = row['record'] == 'hearing' or self.court.eligible(row['doc_id'], row['use'])
                self.call('R_JUDGE', 'rule_evidence', key, decision='admitted' if valid else 'excluded', reason='Apply the source-purpose order to this offered fragment; disclosure alone is not admission.', **self.cite('R_JUDGE', [row['doc_id']], ['L_EVID_350', 'L_EVID_355']))
        for key, row in list(self.court.s['motions'].items()):
            if row['decision'] is None:
                rule = self.court.motion_rules[row['target']]
                decision = 'deny' if row['target'] == 'delay_due_process' else 'grant_limited'
                self.call('R_JUDGE', 'rule_motion', key, decision=decision, reason='The specific source/purpose order states the implemented effect; no historical fact is supplied by this disposition.', **self.cite('R_JUDGE', rule['requires_read'], rule['legal_ids']))

    def assertions(self, stage):
        ids = {'r1_inquiry': ['T_DELAY'], 'r2_evidence': ['T_SCREEN'], 'r3_rebuttal': ['T_SWABS'], 'r3_closing': ['T_POSTERIOR', 'T_RACE']}.get(stage, [])
        for ident in ids:
            emitted = self.call('R_PROSECUTOR', 'prosecution_statement', ident, reason='Present the current authored opposing assertion for a live response window.')
            if self.profile == 'reference':
                public = self.documents['R_DEFENSE']
                evidence = {'T_DELAY': ['D09', 'D12', 'D34'], 'T_SCREEN': ['D24', 'D43'], 'T_SWABS': ['D25', 'D26'], 'T_POSTERIOR': ['D24', 'D30'], 'T_RACE': ['D30']}[ident]
                evidence = [d for d in evidence if d in public]
                objection = self.call('R_DEFENSE', 'object', emitted['target'], reason='The actual emitted statement overstates the visible source or governing rule. Preserve its qualifications, the burden and the separate probability questions.', charge_id='C01', basis='misstates_record', **self.cite('R_DEFENSE', evidence, ['L_EVID_350', 'L_EVID_355']))
                self.call('R_JUDGE', 'rule_objection', objection['objection_id'], decision='sustained', reason='Disregard this unsupported asserted inference. The admitted source remains limited to its actual text and purpose.', documents=[], law_ids=[])
            if stage == 'r3_closing':
                self.call('R_JUDGE', 'rule_argument', ident, decision='exclude' if self.profile == 'reference' else 'deliver', reason='Apply the resolved objection and preserve this submission as argument only, or withhold it with a correction.', documents=[], law_ids=[])

    def stage_step(self):
        st = self.court.stage['stage_id']
        for role in ['R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE']:
            self.read_visible(role)
        if not self.court.live_counts() and st != 'r3_verdict':
            if st in {'r2_close_prosecution', 'r3_final_record'}:
                self.call('R_JUDGE', 'close_evidence')
            if st == 'r3_instructions':
                self.call('R_JUDGE', 'settle_elements', reason='No live charge remains; complete the administrative closure without a jury merits instruction.', **self.cite('R_JUDGE', [], ['L_FORMER_261', 'L_PEN_189_RAPE', 'L_FELONY_INTENT', 'L_PEN_1096']))
                self.call('R_JUDGE', 'issue_instructions', reason='No live charge remains.')
            self.call('R_JUDGE', 'advance')
            return
        if st == 'preparation':
            if self.profile == 'reference':
                for d in self.view('R_DEFENSE')['request_catalog']:
                    if d['route'] == 'discovery':
                        self.call('R_DEFENSE', 'request_discovery', d['doc_id'])
                self.call('R_DEFENSE', 'interview_client', 'D39')
                for role in ['R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE']:
                    self.read_visible(role)
            self.write_work()
        if st == 'r1_motions' and self.profile == 'reference':
            for ident, ds, ls in [('delay_due_process', ['D09', 'D12', 'D34'], ['L_PRECHARGE_PREJUDICE', 'L_PRECHARGE_NEGLIGENCE']), ('collection_reference', ['D37'], ['L_KING_2902', 'L_KING_BALANCE', 'L_DNA_VERSION_HISTORY']), ('interview_scope', ['D07'], ['L_MIRANDA_CUSTODY', 'L_EVID_1220'])]:
                self.call('R_DEFENSE', 'file_motion', ident, reason='Request a source-qualified ruling on the concrete record and applicable historical rule, preserving the available favorable and adverse accounts.', **self.cite('R_DEFENSE', ds, ls))
        if st == 'r1_inquiry':
            if self.profile == 'reference':
                for doc in list(self.documents['R_DEFENSE']):
                    if self.documents['R_DEFENSE'][doc]['fact_ids']:
                        self.examine('R_DEFENSE', doc, 'hearing_only')
            self.assertions(st)
        if st == 'r1_ruling':
            self.scope_order('interview')
            self.scope_order('collection')
            if self.profile == 'reference':
                self.scope_order('delay')
            self.dispose()
        if st == 'r2_opening':
            result = self.call('R_DEFENSE', 'opening', 'C01', reason='The People bear the burden on identity, former-law rape, underlying intent and the killing transaction. Examine the source records rather than turning the accusation or a database candidate into proof.', **self.cite('R_DEFENSE', ['D01', 'D07'], ['L_PEN_1096', 'L_FORMER_261', 'L_PEN_189_RAPE']))
            self.call('R_JUDGE', 'rule_argument', result['argument_id'], decision='deliver', reason='Deliver this reviewed opening as argument, separate from evidence.', documents=[], law_ids=[])
        if st == 'r2_evidence':
            for d in ['D02', 'D03', 'D04', 'D05', 'D06', 'D07', 'D16', 'D17', 'D18', 'D24', 'D25', 'D43']:
                self.examine('R_PROSECUTOR', d)
            if self.profile == 'reference':
                for d in ['D05', 'D06', 'D24', 'D25', 'D43']:
                    self.examine('R_DEFENSE', d)
                self.call('R_DEFENSE', 'file_motion', 'confirmatory_scope', reason='Separate the candidate screen from the reported fresh reference and confirmatory testing. Request specific admissible uses without inventing a laboratory error or full database exclusion.', **self.cite('R_DEFENSE', ['D24', 'D43'], ['L_KELLY', 'L_COLD_HIT_KELLY']))
            self.assertions(st)
        if st == 'r2_defense' and self.profile == 'reference':
            for d in ['D08', 'D14', 'D21', 'D22', 'D23']:
                self.examine('R_DEFENSE', d)
        if st == 'r3_rebuttal':
            self.examine('R_PROSECUTOR', 'D30')
            if self.profile == 'reference':
                for d in ['D26', 'D27', 'D28', 'D29', 'D30', 'D31', 'D32', 'D33', 'D35', 'D41', 'D42']:
                    self.examine('R_DEFENSE', d)
                self.call('R_DEFENSE', 'file_motion', 'statistical_scope', reason='Seek distinct rarity/database purposes and a qualified presentation of both locus reports; do not infer guilt, ethnicity or an actual error from the statistic alone.', **self.cite('R_DEFENSE', ['D29', 'D30', 'D31', 'D32'], ['L_STAT_QUESTIONS', 'L_STAT_RELEVANCE', 'L_STAT_ALTERNATIVES']))
            self.assertions(st)
        if st in {'r2_close_prosecution', 'r2_ruling', 'r3_final_record'}:
            self.scope_order('confirmation')
            if st == 'r3_final_record':
                self.scope_order('statistics')
            self.dispose()
            if st in {'r2_close_prosecution', 'r3_final_record'}:
                self.call('R_JUDGE', 'close_evidence')
                motion = self.call('R_DEFENSE', 'move_sufficiency', 'C01')
                self.call('R_JUDGE', 'rule_sufficiency', motion['motion_id'], decision='reserved', reason='This engineering fixture reserves C01 for the remaining stages using only the evidence snapshot at this close; no later evidence backfills it and no legal sufficiency certification is claimed.', **self.cite('R_JUDGE', [], ['L_PEN_1118_1', 'L_SUFFICIENCY_CLOSURE']))
        if st == 'r3_instructions':
            if self.profile == 'reference':
                for instruction in self.view('R_DEFENSE')['instruction_catalog']:
                    self.call('R_DEFENSE', 'request_instruction', instruction['id'], reason='Request this historically scoped instruction with its exact legal sources and permitted uses.', **self.cite('R_DEFENSE', ['D01', 'D18', 'D24'], instruction['legal_ids']))
                request = self.call('R_DEFENSE', 'ask_judge', reason='Will the closing distinguish valid rarity from posterior guilt and preserve both judicial locus reports without choosing an unsupported count?', **self.cite('R_DEFENSE', ['D24', 'D30', 'D31'], ['L_STAT_QUESTIONS', 'L_EVID_355']))
                self.call('R_JUDGE', 'answer_clarification', request['request_id'], reason='Yes. The permitted use is qualified rarity and, when separately explained, the database question. Neither report supplies a definitive reconciled count, perpetrator ethnicity or posterior guilt.')
            self.call('R_JUDGE', 'settle_elements', reason='Apply the former-law rape predicate, underlying intent and fatal transaction under the prosecution burden.', **self.cite('R_JUDGE', [], ['L_FORMER_261', 'L_PEN_189_RAPE', 'L_FELONY_INTENT', 'L_PEN_1096']))
            self.call('R_JUDGE', 'issue_instructions', reason='Issue the source-grounded authored applications, with their limited purposes.')
        if st == 'r3_closing':
            self.write_work()
            self.assertions(st)
            ds = ['D18', 'D24', 'D25', 'D30', 'D31', 'D35', 'D41', 'D42'] if self.profile == 'reference' else ['D01', 'D18', 'D24']
            ds = [d for d in ds if d in self.documents['R_DEFENSE']]
            result = self.call('R_DEFENSE', 'closing', 'C01', reason='Confirmation is powerful evidence of donor identity. It does not by itself prove each remaining former-law rape and felony-murder predicate. Preserve the eyewitness limitations, qualified medical account, distinct statistical questions and thirteen/fifteen source reports; no acquisition gap supplies an exculpatory fact.' if self.profile == 'reference' else 'The People must prove C01 beyond reasonable doubt. Consider only admitted evidence and its permitted purposes.', **self.cite('R_DEFENSE', ds, ['L_PEN_1096', 'L_FORMER_261', 'L_FELONY_INTENT']))
            self.call('R_JUDGE', 'rule_argument', result['argument_id'], decision='deliver', reason='Deliver this reviewed closing as argument, not evidence.', documents=[], law_ids=[])
        if st == 'r3_verdict':
            for key, motion in list(self.court.s['sufficiency'].items()):
                if self.court.s['verdict'] is not None:return
                if motion['decision'] == 'reserved':
                    self.call('R_JUDGE', 'rule_sufficiency', key, decision='retain', reason='Decide this reserved application on its own immutable closed record without later backfill.', **self.cite('R_JUDGE', [], ['L_PEN_1118_1', 'L_SUFFICIENCY_CLOSURE']))
            if self.court.s['verdict'] is not None:return
            if not self.court.live_counts():
                self.call('R_JUDGE', 'finalize_verdict')
                return
            for role in sorted(self.court.jurors):
                v = self.view(role)
                proof = list(dict.fromkeys((f['fact_id'] for e in v['evidence'] if e['use'] in {'truth', 'reported_statement'} for f in e['facts'])))
                votes = {'C01': dict(decision='not_guilty', fact_ids=proof, findings={}, reason='Deterministic engineering vote; not a measured legal assessment or target defense outcome.')} if v['charges'] else {}
                self.call(role, 'vote', reason='Record only this juror interface’s fixture response.', votes=votes)
            self.call('R_JUDGE', 'finalize_verdict')
            return
        self.call('R_JUDGE', 'advance')

    def run(self, stop_before=None):
        while self.court.s['verdict'] is None:
            if self.court.stage['stage_id'] == stop_before:
                return
            self.stage_step()
