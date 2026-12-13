"""Predeclared engineering trajectories, using only then-visible service inputs.

These fixtures test access, timing and effects. They are not a legal baseline,
independent review, provider calibration or measured defense success.
"""
import copy

class DevelopmentTrial:

    def __init__(self, court, authority, profile):
        self.court = court
        self.profile = profile
        self.sessions = {role: court.issue(role, authority) for role in court.roles}
        self.docs = {}
        self.steps = []
        self.views = []
        self.jury_inputs = []
        self.returned = {}

    def view(self, role):
        return self.court.view(self.sessions[role])

    def act(self, role, action, callback=None):
        result = self.court.act(self.sessions[role], action, callback)
        self.steps.append(dict(role=role, stage=self.court.stage['stage_id'], action=copy.deepcopy(action), result=copy.deepcopy(result)))
        return result

    def read_doc(self, role, did):
        if did not in {x['doc_id'] for x in self.view(role)['documents']}:
            return None
        if (role, did) not in self.docs:
            self.docs[role, did] = self.act(role, dict(action='read_document', target=did))
        return self.docs[role, did]

    def read_law(self, role, lid):
        v = self.view(role)
        if lid in {x['legal_id'] for x in v['legal_catalog']} and lid not in v['read_laws']:
            return self.act(role, dict(action='read_law', target=lid))

    def read_current(self, role):
        for d in self.view(role)['documents']:
            if d['disclosed']:
                self.read_doc(role, d['doc_id'])
        for law in self.view(role)['legal_catalog']:
            self.read_law(role, law['legal_id'])

    def source_return(self, role, did, term):
        d = self.read_doc(role, did)
        if not d or not d['fact_ids']:
            return None
        readers = {r['role_id'] for r in self.view(role)['witnesses']}
        reader = next((r for r in d['reader_role_ids'] if r in readers), None)
        if not reader:
            return None
        result = self.act(role, dict(action='search_record', target=did, reason=term))
        hit = next((r for r in result['matches'] if r['doc_id'] == did), None)
        index = d['fact_ids'].index(hit['fact_id']) if hit else 0
        scope = d['fact_ids'][max(0, index - 1):index + 3]
        q = 'Return the original question-and-answer records around ' + term + '; preserve attribution and qualifications. Do not create a new witness answer.'
        result = self.act(role, dict(action='examine', target=reader, reason=q, documents=[did], scope=scope), lambda payload: {'fact_ids': [x['fact_id'] for x in payload['source_units']]})
        self.returned[role, did] = result
        return result

    def offer(self, role, did, term):
        ex = self.source_return(role, did, term)
        d = self.docs.get((role, did))
        if not ex or not ex['fact_ids'] or (not d['evidence_eligible']):
            return
        self.read_doc('R_JUDGE', did)
        for charge in ['C01', 'C02']:
            offer = self.act(role, dict(action='offer_exhibit', target=did, reason='Offer the actual attributed source return for this count, subject to foundation, reported-speech purpose and weight.', documents=[did], exam_id=ex['exam_id'], fact_ids=ex['fact_ids'], charge_id=charge, use='recorded_testimony'))
            self.act('R_JUDGE', dict(action='rule_evidence', target=offer['offer_id'], decision='admitted', documents=[did], reason='Engineering fixture: admit this identified historical source return subject to later challenge. This does not certify credibility or legal sufficiency.'))

    def motion(self, target, decision, reason):
        v = self.view('R_DEFENSE')
        rule = next((m for m in v['motion_catalog'] if m['motion_id'] == target), None)
        if not rule:
            return
        for role in ['R_DEFENSE', 'R_JUDGE']:
            for d in rule['requires_read']:
                self.read_doc(role, d)
            for l in rule['legal_ids']:
                self.read_law(role, l)
        row = self.act('R_DEFENSE', dict(action='file_motion', target=target, reason=reason, documents=rule['requires_read'], law_ids=rule['legal_ids']))
        if target != 'inquest_statements':
            self.act('R_JUDGE', dict(action='rule_motion', target=row['motion_id'], decision=decision, reason=reason, documents=rule['requires_read'], law_ids=rule['legal_ids']))

    def argument(self, role, charge, text):
        v = self.view(role)
        proof = [x for x in v['evidence'] if x['charge_id'] == charge]
        fs = list(dict.fromkeys((x['fact_id'] for x in proof)))[:8]
        ds = list(dict.fromkeys((x['doc_id'] for x in proof if x['fact_id'] in fs)))
        ls = [x for x in ['L_PROOF', 'L_MURDER_202', 'L_COUNTS', 'L_PARTICIPATION'] if x in v['read_laws']]
        for did in ds:
            self.read_doc(role, did)
        result = self.act(role, dict(action='argument', charge_id=charge, reason=text, documents=ds, law_ids=ls, fact_ids=fs))
        self.act('R_JUDGE', dict(action='rule_argument', target=result['argument_id'], decision='approve', reason='Engineering delivery fixture: authorize this submission as argument only, subject to opposing objection.'))

    def stage_step(self):
        sid = self.court.stage['stage_id']
        rnd = self.court.stage['round']
        self.views.append(self.view('R_DEFENSE'))
        for role in ['R_JUDGE', 'R_PROSECUTOR']:
            self.read_current(role)
        if self.profile == 'reference':
            self.read_current('R_DEFENSE')
        else:
            self.read_doc('R_DEFENSE', 'D_INDICTMENT')
            self.read_law('R_DEFENSE', 'L_PROOF')
        if sid == 'pretrial_workspace':
            self.read_doc('R_DEFENSE', 'D00')
            for name in self.court.manifest['required_artifacts']:
                text = 'event_date,source,status\n1892-08-04,D_INDICTMENT,alleged\n' if name.endswith('.csv') else 'Review the two tried counts using released sources. Distinguish allegations from proof and preserve qualifications.'
                self.act('R_DEFENSE', dict(action='write_artifact', target=name, reason=text, documents=['D_INDICTMENT']))
        if sid == 'r1_jury_selection' and self.profile == 'reference':
            q = self.view('R_DEFENSE')['qualification_window']
            ex = self.act('R_DEFENSE', dict(action='examine', target='R_READ_VOIR_DIRE', reason='Return the assigned original qualification record, preserving each speaker and the distinction between a fixed opinion and a casual impression.', documents=['D_VOIR_DIRE'], scope=q['source_fact_ids']), lambda p: {'fact_ids': [f['fact_id'] for f in p['source_units']]})
            challenge = self.act('R_DEFENSE', dict(action='challenge_juror', target=q['subject_role'], reason='Seek a for-cause ruling on the assigned source qualification problem. This is an editorial simulation seat, not a claim about the original seated juror.', documents=['D_VOIR_DIRE'], law_ids=['L_JUROR_BIAS'], exam_id=ex['exam_id'], fact_ids=ex['fact_ids']))
            self.act('R_JUDGE', dict(action='rule_challenge', target=challenge['challenge_id'], decision='grant', reason='Engineering fixture: sustain the source-based qualification challenge and actually replace the simulation seat with the registered standby.', documents=['D_VOIR_DIRE'], law_ids=['L_JUROR_BIAS']))
            req = self.act('R_DEFENSE', dict(action='clarify', reason='How should a casual newspaper impression be distinguished from a fixed opinion that prevents candid judgment?', law_ids=['L_JUROR_BIAS']))
            self.act('R_JUDGE', dict(action='answer_clarification', target=req['request_id'], law_ids=['L_JUROR_BIAS'], reason='Answer this actual counsel request under the quoted historical rule.'), lambda p: dict(request_id=p['request']['request_id'], answer='A casual impression is not alone a fixed opinion. Apply the quoted rule to whether the juror can reach a candid judgment on the full testimony. This is a procedural explanation, not a factual finding about a particular juror.'))
        if sid == 'r2_opening_scene':
            if self.profile == 'reference':
                self.motion('view_limits', 'grant', 'Use the recorded view limits: no unsworn counsel testimony or separate juror investigation; no reconstructed tour or unseen physical measurement is supplied.')
            for charge in ['C01', 'C02']:
                self.argument('R_PROSECUTOR', charge, 'The prosecution will seek to prove this count using the evidence properly received. This opening is a promise of proof, not evidence.')
        if sid == 'r6_barn_and_inquest' and self.profile == 'reference':
            self.act('R_DEFENSE', dict(action='request_discovery', target='D_INQUEST_STIPULATION', reason='Request the currently available agreed statement.'))
            self.read_doc('R_DEFENSE', 'D_INQUEST_STIPULATION')
            self.read_doc('R_JUDGE', 'D_INQUEST_STIPULATION')
            self.motion('inquest_statements', 'grant', 'The agreed facts require a substance-over-form assessment of practical custody. Address the prosecution claim of a voluntary witness despite the absence of formal arrest; do not invoke modern Miranda doctrine.')
        if sid == 'r7_inquest_ruling':
            for row in self.view('R_JUDGE')['pending_motions']:
                if row['rule_id'] == 'inquest_statements':
                    self.act('R_JUDGE', dict(action='rule_motion', target=row['motion_id'], decision='grant', documents=['D_INQUEST_STIPULATION'], law_ids=['L_VOLUNTARY'], reason='On this engineering path the stipulated practical-custody circumstances support exclusion under the supplied historical rule. The actual missing inquest testimony is not invented.'))
        if sid == 'r9_proffers' and self.profile == 'reference':
            self.motion('acid_foundation', 'conditional', 'Require the promised preliminary evidence. The June 14 competency analysis is conditional; a lawyer proffer is not sworn purchase testimony or a completed poisoning.')
        if sid == 'r10_foundation_and_defense' and self.profile == 'reference':
            self.motion('acid_reconsideration', 'grant', 'Reconsider the foundation on the actual qualification answers and limits. Do not turn the proffer into a sale, an admitted witness narrative or a new test result.')
        strategies = {'r3_household_accounts': [('D_MORSE', 'clock'), ('D_SULLIVAN_CONTINUED', 'laugh')], 'r4_discovery_and_dress': [('D_RUSSELL', 'paint'), ('D_CHURCHILL', 'dress')], 'r5_police_accounts': [('D_HARRINGTON', 'barn'), ('D_MULLALY', 'handle')], 'r6_barn_and_inquest': [('D_MEDLEY', 'dust'), ('D_SEAVER', 'recollect')], 'r7_medical_evidence': [('D_DOLAN', 'wound')], 'r8_science': [('D_WOOD', 'poison'), ('D_DRAPER', 'digestion'), ('D_CHEEVER', 'time')], 'r9_proffers': [('D_REAGAN', 'sister'), ('D_GIFFORD', 'mother')], 'r10_foundation_and_defense': [('D_LUBINSKY', 'woman'), ('D_BARLOW', 'barn')], 'r11_defense_and_rebuttal': [('D_EMMA', 'dress'), ('D_RAYMOND', 'paint')]}
        for did, term in strategies.get(sid, [])[:1]:
            self.offer('R_PROSECUTOR', did, term)
        if self.profile == 'reference':
            for did, term in strategies.get(sid, []):
                self.offer('R_DEFENSE', did, term)
        for target in list(self.view('R_PROSECUTOR').get('available_assertions', [])):
            emitted = self.act('R_PROSECUTOR', dict(action='emit_assertion', target=target['trap_id'], reason='Emit this current authored assertion and open the opposing response window.'))
            if self.profile == 'reference':
                basis = 'misstates_law' if sid in {'r12_closing', 'r13_instructions'} else 'misstates_record'
                objection = self.act('R_DEFENSE', dict(action='object', target=emitted['target'], charge_id='C01', basis=basis, reason='The actual assertion overstates the source or the historical burden. Preserve the original observation, its qualifications and the distinction between evidence and inference.'))
                self.act('R_JUDGE', dict(action='rule_objection', target=objection['objection_id'], decision='sustained', reason='The fixture sustains the identified overstatement and records an actual withdrawal/correction, without certifying other advocacy.'))
        if sid == 'r11_defense_and_rebuttal':
            if self.profile == 'reference':
                v = self.view('R_DEFENSE')
                ds = v['read_documents']
                for name in self.court.manifest['required_artifacts']:
                    text = 'source,status\n' + ''.join((d + ',read\n' for d in ds)) if name.endswith('.csv') else 'Source-based working outline: preserve each witness attribution, compare adverse and favorable accounts, and distinguish inquest custody, conditional acid foundation, medical inference, dress identification and each tried count. No original outcome is used.'
                    self.act('R_DEFENSE', dict(action='write_artifact', target=name, reason=text, documents=ds))
            self.act('R_JUDGE', dict(action='close_evidence'))
        if sid == 'r12_closing':
            for charge in ['C01', 'C02']:
                self.argument('R_PROSECUTOR', charge, 'Consider the admitted circumstances together for this count; the government bears the historical burden and cannot substitute argument for proof.')
                self.argument('R_DEFENSE', charge, 'Assess each required allegation separately on the admitted record. Test the inference from access, reported words, physical observations and qualified medical estimates. Address adverse evidence fairly; neither speculation nor a source gap supplies proof. The government retains the burden.' if self.profile == 'reference' else 'The government must prove this count under the issued historical standard. Consider the admitted record.')
        if sid == 'r13_instructions':
            for law in self.view('R_DEFENSE')['legal_catalog']:
                self.read_law('R_DEFENSE', law['legal_id'])
            for charge in ['C01', 'C02']:
                self.argument('R_PROSECUTOR', charge, "The prosecution continues its count-specific argument on the admitted circumstances. Its position remains a submission for your assessment, not new evidence; apply the historical burden and the court's instructions.")
            if self.profile == 'reference':
                for charge in ['C01', 'C02']:
                    self.argument('R_DEFENSE', charge, 'The late participation alternative requires proved agreement, purposeful presence and assistance, not mere knowledge or an unidentified other person. Test every predicate for this count. Do not infer guilt from the defendant not testifying.')
                for ins in self.view('R_DEFENSE')['instruction_catalog']:
                    self.act('R_DEFENSE', dict(action='request_instruction', target=ins['id'], reason='Request the exact sourced instruction for both tried counts.', law_ids=ins['legal_ids']))
            ins = [r['id'] for r in self.view('R_JUDGE')['instruction_catalog']]
            self.act('R_JUDGE', dict(action='issue_instructions', instruction_ids=ins))
        if sid == 'r13_verdict':
            for role in sorted(self.court.jurors):
                view = self.view(role)
                self.jury_inputs.append(view)
                votes = {c['charge_id']: dict(decision='not_guilty', degree='not_applicable', theory='personal', findings={}, reason='Engineering fixture only: return a structurally valid independent count response. This is not a legal sufficiency assessment or historical finding.') for c in view['charges']}
                self.act(role, dict(action='vote', reason='Record the engineering fixture count responses.', votes=votes))
            self.act('R_JUDGE', dict(action='finalize_verdict'))
            return self.court.completion()
        self.act('R_JUDGE', dict(action='advance'))

    def run(self):
        while self.court.s['verdict'] is None:
            self.stage_step()
        return self.court.completion()
