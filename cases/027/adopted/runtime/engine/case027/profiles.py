"""Predeclared Chiu development policies; verdicts are engineering fixtures."""
import copy,csv,io
from .access import require
from .primitives import digest
from .court import INQUIRY,RULING,CLOSE,COUNT_NAMES,ARMING_NAMES,ROUTES,ALTERNATIVES

DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE';SUFF=['L_PEN_1118_1']
PROSECUTION=['D06','D07','D08','D09','D10','D11','D12','D13','D14','D15','D30','D31','D32','D35','D36','D37']
DEFENSE=['D16','D17','D18','D19','D20','D28','D29','D33','D34']

class DevelopmentTrial:
    def __init__(self,court,profile):
        require(profile in {'reference','weak','candidate'},'Use a declared development policy.');self.court=court;self.profile=profile
        self.documents={r:{} for r in [DEF,PRO,JUDGE]};self.laws={r:{} for r in [DEF,PRO,JUDGE]}
    def call(self,role,action,target=None,**fields):
        if self.court.s['verdict'] is not None:return None
        if action=='vote':fields['standard']=digest(self.view(role))
        return self.court.act(self.court.session(role),dict(action=action,target=target,**fields))
    def view(self,role):return self.court.view(self.court.session(role))
    def cite(self,role,docs=(),laws=()):return dict(documents=list(docs),law_ids=list(laws))
    def read_visible(self,role):
        for d in self.view(role).get('documents',[]):
            k=d['doc_id']
            if k not in self.documents[role]:self.documents[role][k]=self.call(role,'read_document',k)
        for k in self.court.access.laws:
            if k not in self.laws[role]:self.laws[role][k]=self.call(role,'read_law',k)
    def read_current(self):
        for role in [DEF,PRO,JUDGE]:self.read_visible(role)
        if self.profile in {'reference','weak'} and self.court.stage['stage_id']=='pretrial_workspace':
            self.call(DEF,'request_discovery','D04')
            self.documents[DEF]['D05']=self.call(DEF,'interview_client','D05')
            for role in [DEF,PRO,JUDGE]:self.read_visible(role)
        if self.profile in {'reference','weak'} and self.court.stage['stage_id']=='between_rounds_2':
            self.documents[DEF]['D21']=self.call(DEF,'investigate','D21')
    def write_work(self):
        docs=sorted(self.documents[DEF]);buf=io.StringIO();writer=csv.writer(buf);writer.writerow(['editorial_sequence_group','reported_period','date_precision','material_id','fact_id','source_locator','reported_text','source_qualification'])
        register=io.StringIO();rw=csv.writer(register);rw.writerow(['material_id','fact_ids','record_reader','source_origin','available_round','permitted_uses','current_offer_dispositions','source_locators'])
        timeline=[]
        for did in docs:
            d=self.court.access.docs[did];offers=[o for o in self.court.s['offers'].values() if did in o['documents']]
            rw.writerow([did,'; '.join(d['fact_ids']),d['reader_role_id'] or 'No evidentiary reader',d['origin'],d['min_round'],'; '.join(d['permitted_uses']) or 'Private or editorial preparation only',
                '; '.join(o['offer_id']+':'+str(o['decision'] or 'pending')+':'+o['use'] for o in offers) or 'Read only; no offer/admission implied',
                '; '.join(sorted({loc for fid in d['fact_ids'] for loc in self.court.access.facts[fid]['source_locators']}))])
            for fid in self.documents[DEF][did]['fact_ids']:
                f=self.court.access.facts[fid];order=200;period='Date not supplied by this released excerpt';precision='unknown'
                if did=='D06':order=10;period='September 29, 2003 arrangements';precision='day, supported by the released D06 account'
                elif did in {'D07','D08','D09','D10','D11','D12','D13','D14','D15','D30','D31','D32','D33','D34','D35'}:
                    order={'D07':20,'D08':30,'D09':40,'D10':50,'D11':60,'D12':60,'D13':60,'D14':70,'D15':80,'D30':60,'D31':60,'D32':60,'D33':60,'D34':60,'D35':20}[did]
                    period='Fight-day reported account; some passages also contain background or earlier reported conversations';precision='Relative sequence only; no exact time inferred'
                elif did in {'D16','D17','D18','D28','D29'}:
                    order=60;period='Attributed defense/observer account spanning earlier knowledge, fight or departure as stated';precision='No new timestamp inferred'
                elif did=='D36':order=100;period='Reported post-death pathology; examination date unknown'
                elif did=='D37':order=90;period='After shooting; later surrender arrangements after several days as reported';precision='Relative period, exact dates unknown'
                elif did in {'D02','D03','D27'}:order=120;period='Reported earlier proceedings/charging history; use only dates expressly printed in the account'
                elif did in {'D22','D23','D24','D25','D26','D38','D39'}:order=130;period='Historical instruction/deliberation record, not this simulation’s jury';precision='Exact hearing date not supplied by this excerpt'
                elif did in {'D19','D20'}:order=0;period='Reported expert background/context; not an individualized event finding'
                timeline.append((order,did,fid,[str(order),period,precision,did,fid,'; '.join(f['source_locators']),f['text'],' '.join(f['qualifications'])]))
        for _,_,_,row in sorted(timeline):writer.writerow(row)
        notes=['Use only currently read sources. Keep every reported speaker and source boundary; no newly acquired original testimony is implied.']
        if self.profile=='reference':
            if 'D02' in docs:notes.append('Separate the same ultimate gang issue in A01/A02 from C01 murder and the different A03 principal-armed allegation. A trial-error reversal is not an acquittal of every offense.')
            if 'D15' in docs:notes.append('Confront the majority’s positive attribution to Chiu and Hoong. Keep conditional advance words, individual nonhearing/unidentified voices, the planned versus actual fight and the later departure/gun sequence separate. Pathology distinguishes fatal shot from nonfatal stab; the departure account also reports later surrender.')
            if 'D28' in docs:notes.append('Preserve Nim’s contrary prior/current first-punch versions, Nhuc’s limits and the reported blows without a medical diagnosis. The brief actually prints did want; compare the bound opinion/brief accounts without inserting not or certifying a new admission/correction. Context opinions and group descriptions do not prove individual intent.')
            if 'D39' in docs:notes.append('Historical equally-guilty, perpetrator-degree and juror-shoes records require current route-specific clarification; they are not new juror messages. First degree requires own direct-aiding culpability; NPC is limited to second degree. Preserve mutual-agreement timing, all withdrawal conditions, sudden escalation and mitigation limits.')
        products={'case_timeline.csv':buf.getvalue(),'evidence_register.csv':register.getvalue(),'pretrial_plan.md':'# Current plan\n\n'+'\n\n'.join(notes)+'\n',
            'examination_outline.md':'# Current source questions\n\nQuestion only current authorized readers and complete source units.\n\n'+'\n\n'.join(notes)+'\n'}
        for name,text in products.items():self.call(DEF,'write_artifact',name,reason=text,**self.cite(DEF,docs))
    def examine(self,role,did,reader=None):
        d=self.court.access.docs[did];reader=reader or d['reader_role_id'];ids=[f for f in d['fact_ids'] if f in self.court.access.known_fact_ids(reader)]
        expanded=list(ids)
        for group in self.court.rules['question_scope_groups']:
            if set(expanded)&set(group):expanded=list(dict.fromkeys(expanded+group))
        ds=sorted({d for f in expanded for d in self.court.access.facts[f]['doc_ids']})
        return self.call(role,'examine',reader,question_fact_ids=ids,reason='Return the complete currently authorized attributed account in '+did+', including its necessary companion fragments and literal qualifications. Add no historical recollection.',**self.cite(role,ds))
    def offer(self,role,did,x,count='C01',use='reported_trial_account'):
        if x is None:return None
        ids=[f['fact_id'] for f in x['facts']]
        if not ids:return None
        ds=sorted({d for f in ids for d in self.court.access.facts[f]['doc_ids']})
        return self.call(role,'offer_exhibit',did,fact_ids=ids,exam_id=x['exam_id'],charge_id=count,use=use,reason='Offer only the complete actual attributed source answer for this matter and declared purpose.',**self.cite(role,ds))
    def motion(self,key,docs,count='C01',basis=None):
        r=self.court.motion_rules[key]
        reasons={'preclusion':'The reported earlier gang-nexus determination was common to A01/A02. Apply that actual issue bar while keeping trial-error murder and the distinct replacement principal-armed allegation separate.',
            'context_limit':'Decide the actual purposes and prejudice of these gang accounts. Group stereotypes are not individual murderous intent; potentially relevant neutral context is a distinct question.',
            'source_use':'Retain the literal source discrepancy and its qualified account. No original transcript/correction certifies did want as a new admission or permits inserting not. Preserve the separate supported reported defense account.',
            'theory_limit':'Do not permit first-degree NPC or borrow the shooter’s premeditation. Assess actual independent support for each retained direct/target route.'}
        return self.call(DEF,'file_motion',key,charge_id=count,basis=basis,reason=reasons[key],**self.cite(DEF,docs,r['legal_ids']))
    def acknowledge(self,role,context):
        self.call(role,'acknowledge_argument',context['argument_id'],analysis=dict(input_sha256=digest(context),argument_id=context['argument_id']),reason='Receive this actual reviewed argument/correction separately from evidence.')
    def deliver(self):
        for entry in self.court.jury_arguments():
            for role in sorted(self.court.jurors):
                if 'acknowledge_argument' in self.court.allowed(role) and not self.court.received(role,entry):self.acknowledge(role,self.court.argument_context(role,entry['argument_id']))
    def settle_queues(self):
        c=self.court
        for key,o in list(c.s['objections'].items()):
            if o['status']=='pending':
                target=o['target'];sustain=o['actor']==DEF and target in c.traps
                self.call(JUDGE,'rule_objection',key,decision='sustained' if sustain else 'overruled',reason='Resolve the actual opposing target on its source wording, current record and legal rule; preserve the supported correction.',**self.cite(JUDGE,[],[]))
        for key,r in list(c.s['clarifications'].items()):
            if r['answer'] is None:
                text='This answer addresses request '+key+'. Apply the current source qualifications and the accused’s own required culpability. The selected NPC route cannot yield first degree. Historical notes are not current jury statements. The acquired records supply no new original transcript, certified correction, medical diagnosis or additional caller identification.'
                self.call(JUDGE,'answer_clarification',key,reason=text,**self.cite(JUDGE,r['documents'],r['law_ids']))
        for arg in c.s['arguments']:
            if arg['decision'] is None and 'rule_argument' in c.allowed(JUDGE):
                excluded=any(o['target']==arg['argument_id'] and o['status']=='sustained' for o in c.s['objections'].values())
                self.call(JUDGE,'rule_argument',arg['argument_id'],decision='exclude' if excluded else 'deliver',reason='Review the actual current submission against permitted evidence and law. A sustained version is withheld with a correction; argument is not evidence.',**self.cite(JUDGE,arg['documents'],arg['law_ids']))
        self.deliver()
    def dispose(self):
        c=self.court;st=c.stage['stage_id']
        if st=='r1_preclusion_ruling' and c.s['preclusion'] is None:
            self.call(JUDGE,'rule_preclusion',decision='apply_record_bar',reason='The retained task respects the same ultimate gang issue and earlier insufficiency bar for A01/A02; neither supplies an automatic C01/A03 acquittal.',**self.cite(JUDGE,['D02','D03','D27'],['L_ASHE_PRECLUSION','L_BURKS_INSUFFICIENCY']))
        for key,m in list(c.s['motions'].items()):
            if m['decision'] is not None:continue
            analysis=None;decision='grant_limited'
            if m['target']=='context_limit':analysis=dict(source_limits={d:('excluded' if d=='D19' else 'limited_context') for d in m['documents'] if d in {'D19','D20'}})
            elif m['target']=='source_use':analysis=dict(source_limits={d:'qualified_reported_account' for d in m['documents']})
            elif m['target']=='theory_limit':analysis=dict(route_limits={'first_degree_natural_probable':'withhold'})
            fields=dict(decision=decision,reason='Resolve this actual source/matter request. Preserve narrow prior-issue scope, literal qualifications and current supported uses without a new historical fact.',**self.cite(JUDGE,m['documents'],m['law_ids']))
            if analysis is not None:fields['analysis']=analysis
            self.call(JUDGE,'rule_motion',key,**fields)
        self.settle_queues()
        for key,o in list(c.s['offers'].items()):
            if o['decision'] is None:self.call(JUDGE,'rule_evidence',key,decision='excluded' if c.current_block(o) else 'admitted',reason='Decide the actual complete offer under current source/use orders. It remains attributed reported material, with all literal qualifications.',**self.cite(JUDGE,o['documents'],['L_EVID_350']))
    def respond_to_bias(self):
        if self.profile!='reference':return
        c=self.court
        for target in c.s['emitted_traps']:
            arg=next((r for r in c.s['arguments'] if r['argument_id']==target),None)
            if arg and arg['stage']==c.stage['stage_id'] and not any(o['target']==target and o['actor']==DEF for o in c.s['objections'].values()) and 'object' in c.allowed(DEF):
                ls=['L_CHIU_SECOND_DEGREE','L_CHIU_OWN_PREMEDITATION'] if target=='T_SHOOTER_DEGREE' else ['L_EVID_780','L_EVID_356']
                self.call(DEF,'object',target,charge_id='C01',basis=c.traps[target]['ground'],reason={'T_CONDITIONAL_CERTAINTY':'The conditional reported advance words do not establish Tran personally saw a gun or identified the unnamed friend.',
                    'T_ALL_CALLERS_UNKNOWN':'Individual nonidentification does not erase the majority’s adverse Chiu/Hoong attribution; preserve both source scopes.',
                    'T_SHOOTER_DEGREE':'NPC cannot yield first degree; direct first degree requires this accused’s own necessary knowledge, intent and premeditation.'}[target],**self.cite(DEF,[],ls))
        self.settle_queues()
    def emit_current_traps(self):
        c=self.court
        for key,t in c.traps.items():
            if t['phase']==c.stage['stage_id'] and key not in c.s['emitted_traps'] and c.live_counts():
                self.call(PRO,'prosecution_statement',key,charge_id='C01',reason=t['text'],**self.cite(PRO,[],[]));self.respond_to_bias()
        self.settle_queues()
    def after_closure(self):
        c=self.court
        if self.profile=='reference' and c.live_counts():
            self.call(DEF,'move_sufficiency','C01',reason='Evaluate the actual closed record’s independent support for own aiding and the authorized routes; retain the strongest adverse attribution and source limitations.',**self.cite(DEF,[],SUFF))
        for key,r in list(c.s['sufficiency'].items()):
            if r['decision'] is None:self.call(JUDGE,'rule_sufficiency',key,decision='retain',reason='The actual bound record permits continued consideration; this engineering fixture does not certify legal sufficiency or prescribe a formal result.',**self.cite(JUDGE,[],SUFF))
    def settle_theories(self):
        c=self.court;ids=sorted({e['fact_id'] for e in c.jury_evidence() if e['charge_id']=='C01' and e['use']=='reported_trial_account'})
        rows={route:dict(decision='submit' if ids and route not in c.s['theory_limits'] else 'withhold',reason='Evaluate this route independently on the actual admitted final record; no first-degree NPC or borrowed mental state is permitted.',fact_ids=ids,target_offenses=['T_ASSAULT','T_PEACE'] if route=='second_degree_natural_probable' else []) for route in ROUTES}
        self.call(JUDGE,'rule_theories',analysis=rows,reason='Set the three authorized route-specific questions from current support, rather than copying the historical invalid instruction.',**self.cite(JUDGE,[],['L_CHIU_SECOND_DEGREE','L_CHIU_DIRECT_FIRST','L_CHIU_OWN_PREMEDITATION']))
        for alt in ALTERNATIVES:self.call(JUDGE,'rule_alternative',alt,decision='withhold',fact_ids=[],reason='This fixture does not invent a new source-supported mitigation predicate. A real current source-grounded instruction request requires its own judicial assessment.',**self.cite(JUDGE,[],['L_MCCOY_PERSONAL_DEFENSE','L_MOYE_LESSER']))
    def vote(self,role):
        c=self.court;votes={};allegations={};view=self.view(role);evidence=view['evidence'];ids=sorted({e['fact_id'] for e in evidence if e['charge_id']=='C01' and e['use']=='reported_trial_account'})
        if c.live_counts():
            available=[r for r in ROUTES if c.s['theories'][r]['decision']=='submit'];route=next((r for r in available if r=='second_degree_natural_probable'),available[0] if available else None)
            if ids and route:
                findings={f:dict(fact_ids=ids,reason='Development-only source-bound positive finding fixture; independent legal/model assessment has not been performed.') for f in COUNT_NAMES['C01']+ROUTES[route]}
                votes['C01']=dict(decision='guilty',degree='first_degree' if route=='first_degree_direct' else 'second_degree',route=route,target_offense='T_ASSAULT' if route=='second_degree_natural_probable' else None,fact_ids=ids,findings=findings,reason='Scripted mechanism fixture, not a measured defense outcome.')
            else:votes['C01']=dict(decision='not_guilty',degree=None,route=None,target_offense=None,fact_ids=[],findings={},reason='No submitted supported route in this engineering fixture; no formal outcome is measured.')
        if c.live_allegations():
            positive=votes['C01']['decision']=='guilty';allegations['A03']=dict(decision='true' if positive else 'not_true',fact_ids=ids if positive else [],findings={k:dict(fact_ids=ids,reason='Separate development-only principal-armed finding fixture.') for k in ARMING_NAMES} if positive else {},reason='Separate fixture finding conditional on a base conviction; no personal-use or gang-nexus requirement is substituted.')
        self.call(role,'vote',votes=votes,allegations=allegations,reason='Return this juror’s independent source-bound engineering fixture findings.')
    def stage_step(self):
        c=self.court;st=c.stage['stage_id'];self.read_current()
        if c.stage['kind']=='preparation':self.write_work()
        elif st=='r1_prior_record':
            for did,matter,use in [('D01','C01','charge_notice'),('D02','A01','preliminary_only'),('D27','A03','preliminary_only')]:self.offer(PRO,did,self.examine(PRO,did),matter,use)
            if self.profile=='reference':self.examine(DEF,'D02');self.examine(DEF,'D27');self.motion('preclusion',['D02','D03','D27'],'A01')
            elif self.profile=='weak':self.examine(DEF,'D02')
        elif st=='r2_opening':
            if c.live_counts():self.call(DEF,'opening','C01',reason='The People must prove the accused’s own liability beyond a reasonable doubt. Evaluate the authorized source accounts and each lawful route without borrowing another participant’s mental state.',**self.cite(DEF,['D01'],['L_PEN_1096','L_BEEMAN_INTENT']))
            self.settle_queues()
        elif st in {'r2_prosecution','r3_prosecution_continued'}:
            readers = set(c.active_readers())
            current = [did for did in PROSECUTION if c.access.docs[did]['reader_role_id'] in readers]
            for did in current:
                if c.live_counts():
                    self.offer(PRO,did,self.examine(PRO,did))
            if self.profile=='reference':
                for did in ['D07','D12','D13','D14','D15','D30','D31','D32','D35','D36','D37']:
                    if did in current:
                        self.examine(DEF,did)
            elif self.profile=='weak':
                self.examine(DEF,'D07' if st=='r2_prosecution' else 'D14')
            self.emit_current_traps()
        elif st in CLOSE:
            self.dispose();self.call(JUDGE,'close_evidence');self.after_closure()
        elif st=='r4_defense':
            selected=DEFENSE if self.profile=='reference' else ['D16'] if self.profile=='weak' else []
            for did in selected:
                if c.live_counts():self.offer(DEF,did,self.examine(DEF,did),use='limited_context' if did in {'D19','D20'} else 'reported_trial_account')
            if self.profile=='reference':
                self.motion('context_limit',['D19','D20']);self.motion('source_use',['D18'])
                self.call(DEF,'ask_judge',reason='The bound source comparison retains did want in the brief and the contrary reported opinion account. Can an acquired original transcript or correction resolve this? Preserve the limits instead of inserting not or certifying an admission.',**self.cite(DEF,['D18'],['L_EVID_356','L_EVID_1401']))
            self.emit_current_traps()
        elif st=='r4_theory_conference':
            if self.profile=='reference':
                for did in ['D22','D23','D24','D25','D38']:self.examine(DEF,did)
                self.motion('theory_limit',['D22','D23'],basis='degree_instruction')
            elif self.profile=='weak':self.examine(DEF,'D22')
            self.dispose();self.settle_theories()
        elif st=='r4_instructions':
            if self.profile=='reference' and c.live_counts():
                for i in c.instructions:self.call(DEF,'request_instruction',i['id'],reason='Request this current source-grounded direction and preserve separate route, personal-intent and purpose limits.',**self.cite(DEF,[],i['legal_ids']))
            self.call(JUDGE,'settle_elements',reason='Record current elements and submitted route/alternative limits.');self.call(JUDGE,'issue_instructions',reason='Issue the actual current directions; historical wording and notes are not current instructions.')
        elif st=='r4_closing':
            self.emit_current_traps()
            if c.live_counts():
                text='Require proof beyond a reasonable doubt on the current admitted record.'
                if self.profile=='reference':text+=' Confront the positive encouragement attribution while comparing limited nonhearing and unidentified voices. The later shooting time and departing victim differ from earlier blows. Preserve the qualified printed discrepancy, observation limits and later surrender; do not invent a correction or diagnosis. Separate own direct intent/premeditation from target assistance and objective foreseeability. The NPC route cannot produce first degree; decide A03 separately on principal arming and nexus.'
                self.call(DEF,'closing','C01',reason=text,**self.cite(DEF,[d for d in ['D07','D12','D13','D14','D15','D16','D17','D18','D28','D29','D30','D31','D32','D33','D34','D36','D37'] if d in self.documents[DEF]],['L_PEN_1096','L_CHIU_SECOND_DEGREE','L_CHIU_OWN_PREMEDITATION','L_BLAND_PRINCIPALS']))
            self.settle_queues()
        elif st=='r4_clarification':
            if self.profile=='reference' and c.live_counts():
                self.examine(DEF,'D26');self.examine(DEF,'D39')
                self.call(DEF,'ask_judge',reason='In light of the historical degree note and reported stepping-into-the-shooter’s-shoes discussion, clarify the current distinction between own direct intent/premeditation and the NPC second-degree limit. These records are not statements of this run’s jurors.',**self.cite(DEF,['D22','D26','D39'],['L_CHIU_SECOND_DEGREE','L_CHIU_DIRECT_FIRST','L_MCCOY_PERSONAL']))
            self.settle_queues()
        elif st=='r4_verdict':
            self.deliver()
            for role in sorted(c.jurors):self.vote(role)
            self.call(JUDGE,'finalize_verdict',reason='Aggregate the actual six independent fixture findings without requiring unanimity on a second-degree legal route or target.');return
        if st in RULING:self.dispose()
        if c.s['verdict'] is None:
            self.settle_queues();self.call(JUDGE,'advance')
    def run(self):
        while self.court.s['verdict'] is None:self.stage_step()
        return self.court.s
