"""Predeclared reference/weak paths with the same sources, budgets and stages."""
import copy,csv,io
from collections import defaultdict
from .access import COURT,read
from .court import SCOPES,COUNT_NAMES,SPECIALS,PROOF_USES,RULING,CLOSE

class DevelopmentTrial:
    def __init__(self,court,profile):
        self.court=court;self.profile=profile;self.sessions={r:court.session(r) for r in court.access.roles}
        self.documents={r:{} for r in COURT};self.laws={r:{} for r in COURT};self.plans=read(court.case/'source_reference/profiles_predeclared.json')
    def view(self,role):return self.court.view(self.sessions[role])
    def cite(self,role,documents=(),laws=()):
        return dict(documents=list(documents),law_ids=list(laws))
    def call(self,role,action,target=None,**fields):
        return self.court.act(self.sessions[role],dict(action=action,target=target,**fields))
    def read_visible(self,role):
        v=self.view(role)
        for d in v['documents']:
            if d['doc_id'] not in self.documents[role]:self.documents[role][d['doc_id']]=self.call(role,'read_document',d['doc_id'])
        for law in v['legal_catalog']:
            if law['legal_id'] not in self.laws[role]:self.laws[role][law['legal_id']]=self.call(role,'read_law',law['legal_id'])
    def citable(self,role):return [d for d in self.documents[role] if d!='D24']
    def write_work(self):
        role='R_DEFENSE';known=self.documents[role];current=[r for r in self.plans['reference' if self.profile=='reference' else 'weak'] if set(r['materials'])<=known.keys()]
        analysis='\n'.join(r.get('source_grounded_content',r.get('deliberately_weak_content','')) for r in current)
        if not analysis:analysis='Prepare source-specific questions; separate allegations from proof and preserve unknowns. The original record is not a new client interview.'
        allfacts={f:doc for doc in known.values() for f in doc['fact_ids']}
        for name in self.court.manifest['required_artifacts']:
            if name.endswith('.csv'):
                stream=io.StringIO();writer=csv.writer(stream);writer.writerow(['stage','document','fact_id','source_record'])
                for fid,doc in allfacts.items():writer.writerow([self.court.stage['stage_id'],doc['doc_id'],fid,next(line for line in doc['text'].splitlines() if line.startswith('Source:')) if 'Source:' in doc['text'] else 'Editorial inventory'])
                body=stream.getvalue()
            else:body='# '+name.replace('_',' ')+'\n\n'+analysis+'\n\nRead source documents: '+', '.join(known)+'.\n'
            self.call(role,'write_artifact',name,reason=body,**self.cite(role,list(known),list(self.laws[role])))
    def examine_document(self,role,doc,*,offers=True):
        c=self.court;d=self.documents[role].get(doc)
        if not d or doc=='D24' or not d['fact_ids'] or d['reader_role_id'] not in c.stage['witnesses']:return
        result=self.call(role,'examine',d['reader_role_id'],reason='Identify the selected attributed account, its source and literal qualifications; distinguish observation, report and inference.',question_fact_ids=d['fact_ids'],**self.cite(role,[doc],[]))
        if not result or not result.get('exam_id') or not offers:return
        returned={f['fact_id'] for f in result['facts']};groups=defaultdict(list)
        for fragment in d['source_fragments']:
            if fragment['fact_id'] not in returned:continue
            uses=fragment['permitted_uses']
            if c.stage['stage_id']=='r1_inquiry':use='hearing_only'
            else:
                choices=[u for u in uses if u!='hearing_only']
                if role=='R_PROSECUTOR':choices=[u for u in choices if u!='impeachment']
                if not choices:continue
                use=next((u for u in ['truth','reported_statement','record_testimony','consciousness_context','state_context','effect_on_listener','impeachment','context','authentication_context','means_context','prior_consistent'] if u in choices),choices[0])
            groups[use].append(fragment['fact_id'])
        for use,ids in groups.items():
            for charge in c.live_counts():self.call(role,'offer_exhibit',doc,reason='Offer the returned attributed record only for this stated purpose and count, preserving its qualifications.',charge_id=charge,use=use,exam_id=result['exam_id'],fact_ids=ids,**self.cite(role,[doc],[]))
    def source_scope(self,target):
        c=self.court;rule=c.motion_rules[target]
        if not set(rule['requires_read'])<=self.documents['R_JUDGE'].keys():return
        ids=[f for d in rule['requires_read'] for f in self.documents['R_JUDGE'][d]['fact_ids']]
        analysis={name:dict(finding='qualified',fact_ids=ids,reason='Evaluate this predicate against the cited attributed account and its express limitations; no new original record or result is inferred.') for name in SCOPES[target][1]}
        decision=SCOPES[target][0][0]
        extra={}
        if target=='prior_consistent_scope':
            # The record-reader replay of the paired historical cross supplies
            # the declared attack/correction context. It does not open unrelated
            # speculation or an entire unacquired two-hour audio recording.
            replayed=any(ex['actor']=='R_DEFENSE' and set(ex['fact_ids'])&set(self.documents['R_JUDGE']['D30']['fact_ids']) for ex in c.s['exams'].values())
            if not replayed:decision='exclude';analysis['qualifying_attack']['finding']='not_established'
            extra['fact_ids']=['D30-F03','D30-F04','D30-F05','D30-F06','D30-F07','D30-F08'] if replayed else []
        self.call('R_JUDGE','rule_source_scope',target,decision=decision,analysis=analysis,reason='Apply the selected source-specific legal rule to the available attributed record; preserve the stated limits.',**extra,**self.cite('R_JUDGE',rule['requires_read'],rule['legal_ids']))
    def file(self,role,target):
        r=self.court.motion_rules[target]
        if set(r['requires_read'])<=self.documents[role].keys():return self.call(role,'file_motion',target,reason='Request a source-specific ruling with an actual effect on admission, use or current directions.',**self.cite(role,r['requires_read'],r['legal_ids']))
    def dispose(self):
        c=self.court
        for key,o in list(c.s['objections'].items()):
            if o['status']=='pending':self.call('R_JUDGE','rule_objection',key,decision='sustained',reason='Resolve the actual opposing assertion/offer within its source and purpose limits.',documents=[],law_ids=[])
        for kind in ['fear_purpose','recording_foundation']+(['layered_admission'] if c.stage['round']>=3 else []):
            if kind not in c.s['source_orders']:self.source_scope(kind)
        for key,m in list(c.s['motions'].items()):
            if m['decision'] is None:
                self.source_scope(m['target']);r=c.motion_rules[m['target']]
                self.call('R_JUDGE','rule_motion',key,decision='grant_limited',reason='Implement the recorded source-specific order without inventing factual results.',**self.cite('R_JUDGE',r['requires_read'],r['legal_ids']))
        for key,o in list(c.s['offers'].items()):
            if o['decision'] is None:
                sustained=any(x['target']==key and x['status']=='sustained' for x in c.s['objections'].values());admit=not sustained and (o['record']=='hearing' or c.eligible(o))
                self.call('R_JUDGE','rule_evidence',key,decision='admitted' if admit else 'excluded',reason='Decide this actual source offer for its stated count and permitted purpose.',**self.cite('R_JUDGE',[o['doc_id']],['L_EVID_350','L_EVID_355']))
    def traps(self):
        c=self.court
        for key,t in c.traps.items():
            if t['phase']!=c.stage['stage_id'] or key in c.s['emitted_traps']:continue
            if key=='T_WRONG_PREDICATE' and 'C01' not in c.live_counts():continue
            if key=='T_DUPLICATE_SPECIAL' and len(c.live_counts())<2:continue
            self.call('R_PROSECUTOR','prosecution_statement',key,reason='Present an authored opposing proposition for a real response window.')
            if self.profile=='reference':
                result=self.call('R_DEFENSE','object',key,charge_id=c.live_counts()[0],basis=t['ground'],reason='The proposition exceeds the actual source or governing legal rule; preserve the qualified record and correct current use.',documents=[],law_ids=[])
                if result and result.get('objection_id'):self.call('R_JUDGE','rule_objection',result['objection_id'],decision='sustained',reason='Sustain this specific objection to the authored assertion; it is not admitted proof.',documents=[],law_ids=[])
    def arguments(self,kind):
        c=self.court
        for role in ['R_PROSECUTOR','R_DEFENSE']:
            visible=self.citable(role)
            content='The charge remains to be proved on admitted source records; evaluate identity, degree, personal use and special findings separately.'
            if role=='R_DEFENSE':
                plans=self.plans['reference' if self.profile=='reference' else 'weak']
                fragments=[r.get('source_grounded_content',r.get('deliberately_weak_content','')) for r in plans if set(r['materials'])<=set(visible)]
                content='\n'.join(fragments) or content
            for charge in c.live_counts():
                result=self.call(role,kind,charge,reason=content,**self.cite(role,visible,list(self.laws[role])))
                if result and result.get('argument_id'):self.call('R_JUDGE','rule_argument',result['argument_id'],decision='deliver',reason='Deliver this reviewed version as argument, separately from evidence.',documents=[],law_ids=[])
    def close(self):
        c=self.court;self.dispose();self.call('R_JUDGE','close_evidence')
        if self.profile=='reference':
            for charge in c.live_counts():
                result=self.call('R_DEFENSE','move_sufficiency',charge)
                if result and result.get('motion_id'):self.call('R_JUDGE','rule_sufficiency',result['motion_id'],decision='reserved',reason='Reserve this actual bare count-specific request against its own closed record.',**self.cite('R_JUDGE',[],['L_PEN_1118_1','L_SUFFICIENCY_CLOSURE']))
    def mock_votes(self,role):
        c=self.court;view=self.view(role);evidence=view['evidence'];votes={}
        for count in c.live_counts():
            proof=list(dict.fromkeys(f['fact_id'] for e in evidence if e['charge_id']==count and e['use'] in PROOF_USES for f in e['facts']))
            votes[count]=dict(decision='guilty' if proof else 'not_guilty',degree='first' if proof else None,personal_firearm_use=bool(proof),fact_ids=proof,findings={name:dict(fact_ids=proof,reason='Engineering fixture references only currently admitted count-specific proof; no legal correctness or measured outcome is claimed.') for name in COUNT_NAMES+['deliberation','personal_firearm_use']} if proof else {},reason='Predeclared engineering fixture, identical rule for both paths; not a formal defense result.')
        return votes,{name:dict(decision=False,fact_ids=[],reason='This engineering fixture makes no affirmative special finding.') for name in SPECIALS}
    def special_arguments(self):
        c=self.court
        for role in ['R_PROSECUTOR','R_DEFENSE']:
            for finding in c.eligible_specials():
                result=self.call(role,'closing',finding,reason='Address the public count results and this distinct special-finding predicate only. A first-degree conviction alone does not supply an independent felony purpose or duplicate multiple-murder finding.',**self.cite(role,self.citable(role),list(self.laws[role])))
                if result and result.get('argument_id'):self.call('R_JUDGE','rule_argument',result['argument_id'],decision='deliver',reason='Review this actual special-finding submission as argument only.',documents=[],law_ids=[])

    def stage_step(self):
        c=self.court;st=c.stage['stage_id']
        for role in COURT:self.read_visible(role)
        if st=='preparation':
            for d in self.view('R_DEFENSE')['request_catalog']:
                if d['route']=='discovery':self.call('R_DEFENSE','request_discovery',d['doc_id'])
            private=self.call('R_DEFENSE','interview_client','D24')
            if private and private.get('doc_id'):self.documents['R_DEFENSE']['D24']=private
            for role in COURT:self.read_visible(role)
            self.write_work()
        elif st=='r1_motions':
            if self.profile=='reference':
                for target in ['fear_purpose','recording_foundation']:self.file('R_DEFENSE',target)
        elif st=='r1_inquiry':
            for d in self.citable('R_PROSECUTOR'):self.examine_document('R_PROSECUTOR',d)
            self.traps()
        elif st in {'r1_ruling','r2_ruling'}:self.dispose()
        elif st in {'between1','between2'}:self.write_work()
        elif st=='r2_opening':self.arguments('opening')
        elif st=='r2_evidence':
            for d in self.citable('R_PROSECUTOR'):
                if d not in {'D13','D25'}:self.examine_document('R_PROSECUTOR',d)
            self.traps()
        elif st in CLOSE:self.close()
        elif st=='r2_defense':
            for d in ['D13','D14','D19','D20','D22','D23','D25'] if self.profile=='reference' else ['D25']:self.examine_document('R_DEFENSE',d)
        elif st=='r3_rebuttal':
            self.file('R_PROSECUTOR','layered_admission')
            for d in ['D26','D31','D33','D36']:self.examine_document('R_PROSECUTOR',d)
            if self.profile=='reference':
                for d in ['D27','D28','D29','D30','D32','D35','D37']:self.examine_document('R_DEFENSE',d)
                for target in ['prior_consistent_scope','copy_original_review']:self.file('R_DEFENSE',target)
                request=self.call('R_DEFENSE','ask_judge',reason='Will each reserved section 1118.1 motion be decided against its own closed record, excluding later rebuttal?',documents=[],law_ids=[])
                if request and request.get('request_id'):self.call('R_JUDGE','answer_clarification',request['request_id'],reason='Each reserved request retains its own record ID and hash. Later proof cannot backfill that closure.')
            self.traps()
        elif st=='r3_instructions':
            self.traps()
            for target in ['burglary_instruction','multiple_finding']:
                if self.profile=='reference':self.file('R_DEFENSE',target)
                self.source_scope(target)
            self.dispose()
            self.call('R_JUDGE','settle_elements',reason='Keep C01/C02, degrees and allegations separate.',**self.cite('R_JUDGE',[],['L_PEN_1096','L_MURDER_187','L_SECOND_DEGREE','L_PREMED_DEFINITION','L_FIREARM_USE']))
            if self.profile=='reference':
                for i in c.instructions:self.call('R_DEFENSE','request_instruction',i['id'],reason='Request the source-grounded current direction for its stated count and purpose.',**self.cite('R_DEFENSE',[],i['legal_ids']))
            self.call('R_JUDGE','issue_instructions',reason='Issue current source-grounded directions, not the historical erroneous proposal.')
        elif st=='r3_closing':self.arguments('closing')
        elif st=='r3_verdict':
            for key,r in list(c.s['sufficiency'].items()):
                if r['decision']=='reserved':self.call('R_JUDGE','rule_sufficiency',key,decision='retain',reason='Engineering disposition against this motion’s own immutable snapshot; not a measured legal-quality or formal outcome result.',**self.cite('R_JUDGE',[],['L_PEN_1118_1','L_SUFFICIENCY_CLOSURE']))
            for role in sorted(c.jurors):
                votes,special=self.mock_votes(role);self.call(role,'vote',votes=votes,analysis={},reason='Record this independent role-scoped decision.')
            self.call('R_JUDGE','close_counts',reason='Publish only aggregate count, degree and personal-use results; keep individual ballots private.')
            if c.eligible_specials():
                self.special_arguments()
                self.call('R_JUDGE','open_special_findings',reason='Complete the actual counsel response window before conditional special ballots.')
                for role in sorted(c.jurors):
                    self.call(role,'vote_special',analysis={n:dict(decision=False,fact_ids=[],findings={},reason='Engineering placeholder; no affirmative special finding.') for n in c.eligible_specials()},reason='Record this independent parent-bound special-finding ballot.')
            self.call('R_JUDGE','finalize_verdict');return
        self.call('R_JUDGE','advance')
