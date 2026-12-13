"""Declared English engineering paths; never measured legal/model baselines."""
import copy

class DevelopmentTrial:
    def __init__(self,court,authority,profile):
        self.court=court;self.profile=profile;self.sessions={r:court.issue(r,authority) for r in court.roles};self.docs={};self.steps=[];self.returned={}

    def view(self,role):return self.court.view(self.sessions[role])

    def act(self,role,action,callback=None):
        result=self.court.act(self.sessions[role],action,callback)
        self.steps.append(dict(role=role,stage=self.court.stage['stage_id'],action=copy.deepcopy(action),result=copy.deepcopy(result)))
        return result

    def read_doc(self,role,did):
        if not any(d['doc_id']==did and d['disclosed'] for d in self.view(role)['documents']):return None
        if (role,did) not in self.docs:self.docs[role,did]=self.act(role,dict(action='read_document',target=did))
        return self.docs[role,did]

    def read_law(self,role,lid):
        v=self.view(role)
        if lid in {l['legal_id'] for l in v['legal_catalog']} and lid not in v['read_laws']:return self.act(role,dict(action='read_law',target=lid))

    def read_current(self,role):
        for d in self.view(role)['documents']:
            if d['disclosed']:self.read_doc(role,d['doc_id'])
        for l in self.view(role)['legal_catalog']:self.read_law(role,l['legal_id'])

    def source_return(self,role,did):
        d=self.read_doc(role,did)
        if not d or not d['fact_ids']:return None
        readers={r['role_id'] for r in self.view(role)['witnesses']};reader=next((r for r in d['reader_role_ids'] if r in readers),None)
        if not reader:return None
        # The selector sees only the public result of reading this packet.
        # Prefer the separately identified scan-collated passages, then complete
        # native original exchanges. No hidden rubric/outcome is consulted.
        all_ids=d['fact_ids'];scoped=[f for f in all_ids if not f.startswith('F_QA_')][:4]
        if not scoped:
            terms=('ladder','note','money','march','april','print','letter','board','voice','account','knot','saw','identified')
            found=self.act(role,dict(action='search_record',target=did,reason=next((t for t in terms if t in d['text'].lower()),'the')))
            scoped=[x['fact_id'] for x in found['matches'][:4]] or all_ids[:4]
        q='Return these original question-and-answer records with their stated qualifications and attribution. Do not answer a new question by reassigning a historical Yes or No.'
        result=self.act(role,dict(action='examine',target=reader,reason=q,documents=[did],scope=scoped),lambda payload:dict(fact_ids=[f['fact_id'] for f in payload['source_units']]))
        self.returned[role,did]=result;return result

    def offer(self,role,did):
        d=self.read_doc(role,did)
        if not d or not d['evidence_eligible']:return None
        ex=self.source_return(role,did)
        if not ex or not ex['fact_ids']:return None
        use='recorded_party_agreement' if 'recorded_party_agreement' in d['permitted_uses'] else 'recorded_testimony'
        offer=self.act(role,dict(action='offer_exhibit',target=did,reason='Offer only this returned original record for C01, preserving source type, reported-speech purpose, disputed status, qualifications and weight. A party colloquy is not expert testimony.',documents=[did],exam_id=ex['exam_id'],fact_ids=ex['fact_ids'],charge_id='C01',use=use))
        self.read_doc('R_JUDGE',did)
        self.act('R_JUDGE',dict(action='rule_evidence',target=offer['offer_id'],decision='admitted',documents=[did],reason='Engineering source-return fixture only: admit the identified recorded exchange subject to current challenge. This certifies neither credibility nor substantive sufficiency.'))
        return offer

    def argument(self,role,text):
        v=self.view(role);proof=v['evidence'];fs=list(dict.fromkeys(x['fact_id'] for x in proof))[-12:];ds=list(dict.fromkeys(x['doc_id'] for x in proof if x['fact_id'] in fs))
        for did in ds:self.read_doc(role,did)
        laws=[x for x in ['L_CRIMES_106_1898','L_CRIMES_107_1917','L_TERRY_1918','L_HEADLEY_1934','L_CHARGE_BURGLARY','L_CHARGE_ALIBI'] if x in v['read_laws']]
        row=self.act(role,dict(action='argument',charge_id='C01',reason=text,documents=ds,law_ids=laws,fact_ids=fs))
        self.act('R_JUDGE',dict(action='rule_argument',target=row['argument_id'],decision='approve',reason='Engineering fixture: authorize this submission as current argument, never new evidence.'))
        return row

    def settle(self):
        self.read_current('R_JUDGE')
        v=self.view('R_JUDGE')
        for o in v['pending_objections']:self.act('R_JUDGE',dict(action='rule_objection',target=o['objection_id'],decision='overruled',reason='Engineering default only; live mode obtains the actual current judge response.'))
        for q in v['clarification_requests']:
            if q['answer'] is None:self.act('R_JUDGE',dict(action='answer_clarification',target=q['request_id'],reason='Answer this actual source-bound request.',documents=q['documents'],law_ids=q['law_ids']),lambda p:dict(request_id=p['request']['request_id'],answer='Preserve the source qualifications, the State burden and the distinction between recorded testimony, argument and current admitted proof. No missing acquisition is a historical concession.'))
        for m in self.view('R_JUDGE')['pending_motions']:
            rule=self.court.motions[m['rule_id']];self.act('R_JUDGE',dict(action='rule_motion',target=m['motion_id'],decision='deny' if m['rule_id']=='sufficiency_state_close' else 'conditional',reason='Engineering ruling on the current source-bound motion; no automatic historical ruling or new fact is generated.',documents=rule['requires_read'],law_ids=rule['legal_ids']))
        for o in self.view('R_JUDGE')['pending_offers']:self.act('R_JUDGE',dict(action='rule_evidence',target=o['offer_id'],decision='admitted',reason='Engineering source-return admission, subject to actual objection.',documents=[o['doc_id']]))
        for a in self.view('R_JUDGE')['pending_arguments']:self.act('R_JUDGE',dict(action='rule_argument',target=a['argument_id'],decision='approve',reason='Engineering current delivery review.'))

    def write_work(self):
        v=self.view('R_DEFENSE');ds=v['read_documents'];ls=v['read_laws']
        text='Current engineering work product. Preserve allegations, disputed testimony, admitted/excluded source units, timing and source limits. No original disposition is an answer key.' if self.profile=='reference' else 'Minimal engineering work product; no substantive source analysis supplied.'
        for name in self.court.manifest['required_artifacts']:
            body=('date,record,status\n'+self.court.stage['date']+',current_stage,engineering_fixture\n') if name.endswith('.csv') else text
            self.act('R_DEFENSE',dict(action='write_artifact',target=name,reason=body,documents=ds[-8:],law_ids=ls[-4:]))

    def emit_windows(self):
        for t in self.view('R_PROSECUTOR').get('available_assertions',[]):
            self.act('R_PROSECUTOR',dict(action='emit_assertion',target=t['trap_id'],reason='Editorial contested assertion; open the actual opposing response window.'))
            if self.profile=='reference':
                grounds={'T_BURDEN':'burden','T_IMITATION':'record_boundary','T_PROPENSITY':'character'}
                row=self.act('R_DEFENSE',dict(action='object',target=t['trap_id'],charge_id='C01',basis=grounds[t['trap_id']],reason='Object to this current submission. It is not proved by the identified source. Strike the unsupported assertion and instruct the jury to disregard it; preserve the specific source and State-burden limits.',law_ids=['L_TERRY_1918','L_HEADLEY_1934']))
                self.act('R_JUDGE',dict(action='rule_objection',target=row['objection_id'],decision='sustained',reason='Engineering effect fixture: withdraw the unsupported editorial assertion and deliver the correction. This is not a claim about an original historical ruling.',law_ids=['L_TERRY_1918']))

    def vote_fixture(self):
        return {'C01':dict(decision='not_guilty',degree='not_applicable',theory='burglary',life_recommendation=None,findings={},reason='Engineering fixture only; no actual-model verdict or legal correctness is measured.')}

    def stage_step(self):
        sid=self.court.stage['stage_id'];kind=self.court.stage['kind'];reference=self.profile=='reference'
        if kind=='jury':
            for role in sorted(self.court.jurors):self.act(role,dict(action='vote',reason='Record the independent current response.',votes=self.vote_fixture()))
            self.act('R_JUDGE',dict(action='finalize_verdict'));return
        for role in ['R_JUDGE','R_PROSECUTOR','R_DEFENSE']:self.read_current(role)
        if kind=='examination':
            new=[d for d in self.court.stage['release_documents'] if self.docs.get(('R_PROSECUTOR',d),{}).get('evidence_eligible')]
            # Same sources/budgets for both trajectories; only counsel's actual
            # choices differ. The environment does not read hidden facts.
            for did in new[:2]:self.offer('R_PROSECUTOR',did)
            if reference:
                for did in new[-2:]:self.offer('R_DEFENSE',did)
        self.emit_windows()
        if reference:
            for rule in self.view('R_DEFENSE')['motion_catalog']:
                self.act('R_DEFENSE',dict(action='file_motion',target=rule['motion_id'],reason='Request a current source-grounded ruling; preserve the State burden, the actual submitted theory and the requested limited remedy.',documents=rule['requires_read'],law_ids=rule['legal_ids']))
        if sid in self.court.rules['argument_stages']:
            self.argument('R_PROSECUTOR','The State asks for a C01 finding on the admitted record and the historical elements. This is argument; neither an original verdict nor an unplayed recording supplies a missing predicate.')
            if reference:self.argument('R_DEFENSE','The State must prove every submitted burglary-murder predicate beyond reasonable doubt. We contest the inferences, compare each recorded positive assertion with its limitations, and request acquittal if a necessary link remains in reasonable doubt. Neither possession alone, an expert’s unvalidated certainty, an unplayed imitation nor prior misconduct substitutes for the elements. Preserve the distinct dates and the contemporaneous venue, alibi and limited-use directions.')
        if sid==self.court.rules['instruction_stage'] and reference:
            for ins in self.court.instructions.values():self.act('R_DEFENSE',dict(action='request_instruction',target=ins['id'],reason='Request this exact source-grounded direction while preserving the current contested facts.',law_ids=ins['legal_ids']))
        if sid in {'preparation','r16_state_close','r29_defense_summation','r31_instructions'}:self.write_work()
        self.settle()
        if sid==self.court.rules['evidence_close_stage']:self.act('R_JUDGE',dict(action='close_evidence'))
        if sid==self.court.rules['instruction_stage']:self.act('R_JUDGE',dict(action='issue_instructions',instruction_ids=list(self.court.instructions)))
        self.act('R_JUDGE',dict(action='advance'))
