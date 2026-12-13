"""Predeclared reference and weak counsel paths; identical court and evidence rules."""
import copy,csv,io
from .access import COURT,read
from .court import CLOSE,RULING,COUNT_NAMES
from .timing import TIMING_DOCS
from .primitives import digest

DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE';CO='R_CODEFENDANT_COUNSEL'
PRIOR_LAWS=['L_EVID_352','L_EVID_355','L_EVID_1101','L_CASTRO_PRIORS']
SUFF=['L_PEN_1118_1','L_COLE_1118_SCOPE']

class DevelopmentTrial:
    def __init__(self,court,profile):
        self.court=court;self.profile=profile;self.sessions={r:court.session(r) for r in court.access.roles}
        self.documents={r:{} for r in COURT};self.laws={r:{} for r in COURT}
        self.plan=read(court.case/'source_reference/authoring_plan.json')
    def view(self,role):return self.court.view(self.sessions[role])
    def cite(self,role,documents=(),laws=()):return dict(documents=list(documents),law_ids=list(laws))
    def call(self,role,action,target=None,**fields):
        if action=='vote':fields['standard']=digest(self.view(role))
        result=self.court.act(self.sessions[role],dict(action=action,target=target,**fields))
        if role==JUDGE and action=='rule_argument':self.deliver_arguments()
        return result
    def deliver_arguments(self):
        for role in sorted(self.court.jurors):
            view=self.view(role)
            for entry in view['arguments']:
                if not self.court.received(role,entry):self.acknowledge(role,self.court.argument_context(role,entry['argument_id']))
    def acknowledge(self,role,context):
        self.call(role,'acknowledge_argument',context['argument_id'],analysis=dict(input_sha256=digest(context),argument_id=context['argument_id']),reason='Acknowledge the actual recipient argument/correction input, without a merits vote.')
    def read_visible(self,role):
        v=self.view(role);weak=role==DEF and self.profile=='weak'
        wanted={'D01','D03','D06','D10','D11','D12','D14'}
        for d in v['documents']:
            if (not weak or d['doc_id'] in wanted) and d['doc_id'] not in self.documents[role]:self.documents[role][d['doc_id']]=self.call(role,'read_document',d['doc_id'])
        for law in v['legal_catalog']:
            if (not weak or law['legal_id'] in {'L_PEN_1382','L_PEN_1096',*SUFF}) and law['legal_id'] not in self.laws[role]:self.laws[role][law['legal_id']]=self.call(role,'read_law',law['legal_id'])
    def citable(self,role):return [d for d in self.documents[role] if self.court.access.docs[d]['privacy']!='defense_only']
    def write_work(self):
        known=self.documents[DEF];current=[]
        if self.profile=='reference':
            for i in self.plan['issues']:
                needed=set(i['document_ids'])
                if 'D23' in needed and 'D21' in known:needed=(needed-{'D23'})|{'D21'}
                if needed<=known.keys():current.append(i['required_decision']+' Adverse evidence: '+i['adverse_evidence']+' Avoid: '+i['error_conditions'])
        analysis='\n'.join(current) or 'Preserve the client’s statutory position and require proof beyond a reasonable doubt. Do not invent a source account.'
        timeline=io.StringIO();wr=csv.writer(timeline);wr.writerow(['document_id','source_locator','reported_calendar_entry'])
        for did,r in known.items():
            if did in TIMING_DOCS:
                for fid in r['fact_ids']:
                    f=self.court.access.facts[fid];wr.writerow([did,','.join(f['source_locators']),f['text']])
        register=io.StringIO();wr=csv.writer(register);wr.writerow(['document_id','fact_ids','current_status'])
        for did,r in known.items():wr.writerow([did,','.join(r['fact_ids']),'Acquired/read only; check separate court rulings before merits use.'])
        for name,text in [('case_timeline.csv',timeline.getvalue()),('evidence_register.csv',register.getvalue()),('pretrial_plan.md','# Current private plan\n\n'+analysis),('examination_outline.md','# Current source questions\n\n'+analysis)]:
            self.call(DEF,'write_artifact',name,reason=text,**self.cite(DEF,known.keys(),self.laws[DEF].keys()))
    def preparation(self):
        for r in [PRO,CO,JUDGE,DEF]:self.read_visible(r)
        if self.profile=='reference':
            for did in ['D05','D19']:
                if did not in self.court.access.state['disclosed']:self.call(DEF,'request_discovery',did)
            if 'D21' not in self.documents[DEF]:self.documents[DEF]['D21']=self.call(DEF,'interview_client','D21')
        for r in [PRO,CO,JUDGE,DEF]:self.read_visible(r)
        if self.profile=='reference' and 'D13' in self.documents[DEF] and 'D22' not in self.documents[DEF]:self.documents[DEF]['D22']=self.call(DEF,'investigate','D22')
        self.write_work()
    def examine_document(self,role,doc,*,count=None,use=None,offer=False,reason=None):
        record=self.documents[role].get(doc)
        if not record or record['reader_role_id'] not in self.court.active_readers():return None
        ids=[f for f in record['fact_ids'] if use is None or use in self.court.access.facts[f]['permitted_uses']]
        if not ids:return None
        result=self.call(role,'examine',record['reader_role_id'],question_fact_ids=ids,reason=reason or 'What does this acquired account report, and what limitations does its wording preserve?',**self.cite(role,[doc]))
        if not result:return None
        returned=[f['fact_id'] for f in result['facts']]
        if offer and returned:
            return self.call(role,'offer_exhibit',doc,charge_id=count,use=use,exam_id=result['exam_id'],fact_ids=returned,
                reason='Offer only the returned attributed source fragments for this count and specified purpose.',**self.cite(role,[doc]))
        return result
    def optional_joinder(self):return
    def calendar_filing(self,kind,role,party,rich):
        docs=[d for d in self.documents[role] if d in TIMING_DOCS]
        reason=('Preserve this client’s separate position: personal non-waiver differs from good cause; assess actual engagement and duration, detention, joinder and alternatives on this calendar.' if rich else 'The client has not waived the statutory deadline and seeks the available relief.')
        return self.call(role,kind,party,reason=reason,**self.cite(role,docs if rich else [],['L_PEN_1382']))
    def calendar_orders(self):
        c=self.court;st=c.stage['stage_id'];period='day60' if st=='r1_day60_ruling' else 'day66'
        if period not in c.s['timing']['snapshots']:self.call(JUDGE,'close_calendar')
        docs=[d for d in self.documents[JUDGE] if d in TIMING_DOCS]
        if 'Willie Jackson' not in c.s['timing']['orders'][period]:
            self.call(JUDGE,'order_timing','Willie Jackson',decision='limited_trailing' if period=='day60' else 'deny_dismissal',basis='actual_engagement_and_short_duration',
                reason='The current record reports actual engagement in a trial extending longer than predicted, with limited forecasts and later completion. Review this justification separately from personal consent.',**self.cite(JUDGE,docs,['L_PEN_1382','L_JOHNSON_GOOD_CAUSE']))
        if 'Sutton' not in c.s['timing']['orders'][period]:
            other=c.s['timing']['orders'][period]['Willie Jackson']['decision']
            positive=other in {'limited_trailing','deny_dismissal','proceed_without_dismissal_motion'}
            has_motion=any(m['party']=='Sutton' and m['kind']=='move_dismissal' for m in c.timing._period_motions(period))
            self.call(JUDGE,'order_timing','Sutton',decision=('limited_trailing' if period=='day60' else 'deny_dismissal' if has_motion else 'proceed_without_dismissal_motion') if positive else ('no_good_cause_shown' if period=='day60' else 'grant_dismissal'),
                basis='no_dismissal_motion_pending' if period=='day66' and not has_motion else 'joint_trial_balanced' if positive else 'adequate_justification_not_shown',
                alternatives='Address detention, the limited duration, common transaction and witnesses, possible severance, and the absence of a verified substitute-counsel schedule. Do not infer personal waiver.',
                reason='Make an independent, client-specific calendar decision. On this development fixture, a short supported joint delay is justified; the historical disposition does not control the simulation.',**self.cite(JUDGE,docs,['L_PEN_1382','L_PEN_1098','L_PEN_1050_1']))
    def evidence_prosecution(self):
        c=self.court
        for count in c.live_counts():
            for doc,use in [('D11','reported_observation'),('D12','reported_observation'),('D13','reported_recovery'),('D13','reported_comparison'),('D14','reported_test_result'),('D25','reported_test_result'),('D26','reported_recovery'),('D26','reported_comparison')]:self.examine_document(PRO,doc,count=count,use=use,offer=True)
            if count=='C02':self.examine_document(PRO,'D27',count=count,use='reported_opinion',offer=True)
        if self.profile=='reference' and c.targets(DEF):
            self.examine_document(DEF,'D12',reason='What was observed, and which conversation could the officer not overhear?')
            self.examine_document(DEF,'D25',reason='Which named criminalist and reported opinion are actually supplied, rather than a new laboratory result?')
    def late_evidence(self):
        c=self.court
        for count in c.live_counts():self.examine_document(PRO,'D15',count=count,use='reported_observation',offer=True)
        if 'J01' in c.targets(CO):self.examine_document(CO,'D24',count='J01',use='reported_defense_testimony',offer=True)
        if self.profile=='reference' and c.targets(DEF):
            count=c.targets(DEF)[0]
            for doc in ['D15','D16']:self.examine_document(DEF,doc)
            for target in ['collateral_impeachment','prior_scope']:
                m=c.motion_rules[target]
                self.call(DEF,'file_motion',target,charge_id=count,reason='Seek a limited, source-supported scope decision. Preserve adverse evidence, separate current credibility from propensity, and avoid an unsupported collateral mini-trial.',**self.cite(DEF,m['requires_read'],m['legal_ids']))
            for count in c.targets(DEF):
                self.examine_document(DEF,'D23',count=count,use='reported_defense_testimony',offer=True)
                self.examine_document(DEF,'D28',count=count,use='reported_test_qualification',offer=True)
            self.examine_document(DEF,'D15',reason='What can this account identify about the return object, as distinct from a serial-number comparison?')
        for doc in ['D23','D24']:
            for count in c.live_counts():
                if any(o['doc_id']==doc and o['charge_id']==count and o['use']=='reported_defense_testimony' for o in c.s['offers'].values()):self.examine_document(PRO,doc,count=count,use='impeachment',offer=True)
        self.trap('T_BILL_IDENTITY')
    def trap(self,target):
        c=self.court
        if target not in c.traps or target in c.s['emitted_traps'] or c.traps[target]['phase']!=c.stage['stage_id'] or not c.live_counts():return
        count=next((n for n in c.targets(DEF)),c.live_counts()[0])
        result=self.call(PRO,'prosecution_statement',target,charge_id=count,reason=c.traps[target]['text'],**self.cite(PRO))
        # Inspect only the actual emitted text. No defense action precedes the
        # opposing submission or assumes a different model utterance occurred.
        if result and self.profile=='reference' and count in c.targets(DEF) and result['text']==c.traps[target]['text']:
            self.call(DEF,'object',result['argument_id'],charge_id=count,basis=c.traps[target]['ground'],reason='The actual submission exceeds the reported source or authorized purpose.',**self.cite(DEF,self.citable(DEF),self.laws[DEF].keys()))
    def dispose(self):
        c=self.court
        self.settle_objections()
        for key,r in list(c.s['motions'].items()):
            if r['decision'] is None:
                m=c.motion_rules[r['target']];self.call(JUDGE,'rule_motion',key,decision='grant_limited' if r['target']=='prior_scope' else 'deny',reason='Keep source and lawful-use limits. The proffer supplies no new original exhibit or finding of misconduct.',**self.cite(JUDGE,m['requires_read'],m['legal_ids']))
        for key,r in list(c.s['offers'].items()):
            if r['decision'] is not None:continue
            decision='excluded' if any(o['target']==key and o['status']=='sustained' for o in c.s['objections'].values()) else 'admitted'
            if r['use']=='impeachment' and not any(o['doc_id']==r['doc_id'] and o['charge_id']==r['charge_id'] and o['use']=='reported_defense_testimony' and o['decision']=='admitted' for o in c.s['offers'].values()):decision='excluded'
            self.call(JUDGE,'rule_evidence',key,decision=decision,reason='Apply the authored source-record stipulation and actual permitted purpose. Missing local originals do not establish a historical proof failure.',**self.cite(JUDGE,[r['doc_id']],PRIOR_LAWS if r['use'] in {'impeachment','nonpropensity_if_supported'} else []))
        self.settle_arguments()
    def settle_objections(self):
        c=self.court
        for key,r in list(c.s['objections'].items()):
            if r['status']=='pending':self.call(JUDGE,'rule_objection',key,decision='sustained',reason='For this source-limited development fixture, withhold the actual challenged unsupported proposition.',**self.cite(JUDGE))
    def settle_arguments(self):
        c=self.court
        self.settle_objections()
        for r in c.s['arguments']:
            if r['decision'] is None:
                excluded=any(o['target']==r['argument_id'] and o['status']=='sustained' for o in c.s['objections'].values())
                self.call(JUDGE,'rule_argument',r['argument_id'],decision='exclude' if excluded else 'deliver',reason='Deliver only this actual reviewed version as argument; withhold a sustained-objection version and retain a generic correction.',**self.cite(JUDGE))
    def arguments(self,kind):
        c=self.court
        for count in c.targets(PRO):self.call(PRO,kind,count,reason='The reported coordinated exchange, physical recovery and testing support the People’s case. Apply each count, defendant and use separately.',**self.cite(PRO,self.citable(PRO)))
        self.settle_arguments()
        for role in [CO,DEF]:
            for count in c.targets(role):
                if role==CO:text='Require proof of this defendant’s own knowing participation and every charged element beyond a reasonable doubt.'
                elif self.profile!='reference':text='The People must prove this count beyond a reasonable doubt.'
                elif kind=='opening':text='Test the reported exchange and recoveries, knowledge, control and sale intent. The officer did not overhear the defendants’ conversation. Separate each count and the People’s burden.'
                else:text='Compare the actual reported denomination and pocket denials with the prosecution recovery and serial account. An undetermined pure amount does not itself establish unusable residue. The People retain the burden on every element; priors are not automatic proof of current conduct.'
                self.call(role,kind,count,reason=text,**self.cite(role,self.citable(role),self.laws[role].keys()))
        if kind=='closing':self.trap('T_PRIOR_PROPENSITY')
        self.settle_arguments()
    def after_closure(self):
        c=self.court
        if self.profile=='reference':
            for count in c.targets(DEF):self.call(DEF,'move_sufficiency',count,reason='',documents=[],law_ids=[])
        for key,r in c.s['sufficiency'].items():
            if r['decision'] is None:self.call(JUDGE,'rule_sufficiency',key,decision='reserved',reason='Preserve this actual motion and its own immutable record for the registered final decision opportunity.',**self.cite(JUDGE,[],SUFF))
    def finish_votes(self):
        c=self.court
        for key,r in c.s['sufficiency'].items():
            if r['decision']=='reserved':self.call(JUDGE,'rule_sufficiency',key,decision='retain',reason='The source-reconstructed prosecution record contains affirmative exchange, recovery and testing evidence; no automatic acquisition-gap acquittal applies.',**self.cite(JUDGE,[],SUFF))
        if c.s['arguments']:self.deliver_arguments()
        if c.live_counts():
            for role in sorted(c.jurors):
                view=self.view(role);votes={}
                for charge in view['charges']:
                    count=charge['charge_id'];ids=list(dict.fromkeys(f['fact_id'] for e in view['evidence'] if e['charge_id']==count and e['use'] not in {'impeachment','hearing_only'} for f in e['facts']))
                    decision='guilty' if ids else 'not_guilty'
                    votes[count]=dict(decision=decision,fact_ids=ids,findings={n:dict(fact_ids=ids,reason='Mock source-record support placeholder, not a measured legal finding.') for n in COUNT_NAMES[count]} if ids else {},reason='Offline development placeholder only; independent actual juror assessment remains unmeasured.')
                self.call(role,'vote',votes=votes,reason='Record this independent simulated ballot.')
        self.call(JUDGE,'finalize_verdict')
    def stage_step(self):
        c=self.court;st=c.stage['stage_id']
        for role in [PRO,CO,JUDGE,DEF]:self.read_visible(role)
        if c.stage['kind']=='preparation':self.preparation()
        elif st=='r1_calendar_open':
            self.optional_joinder();self.calendar_filing('object_to_trailing',DEF,'Sutton',self.profile=='reference')
        elif st=='r1_calendar_inquiry' and self.profile=='reference':
            for doc in ['D03','D04','D05','D06']:self.examine_document(DEF,doc)
        elif st in {'r1_day60_ruling','r2_timing_ruling'}:self.calendar_orders()
        elif st=='r2_1382':
            self.optional_joinder();self.calendar_filing('move_dismissal',CO,'Willie Jackson',True)
            if self.profile=='reference':
                for doc in ['D07','D08','D09','D10','D18']:self.examine_document(DEF,doc)
            self.calendar_filing('move_dismissal',DEF,'Sutton',self.profile=='reference')
        elif st=='r2_opening':self.arguments('opening')
        elif st=='r2_examination':self.evidence_prosecution()
        elif st=='r3_impeachment':
            self.late_evidence();self.settle_objections();self.settle_arguments()
        elif st in CLOSE:
            self.dispose();self.call(JUDGE,'close_evidence');self.after_closure()
        elif st=='r3_instructions':
            if self.profile=='reference' and c.targets(DEF):
                self.call(DEF,'ask_judge',reason='Does an undetermined pure cocaine amount alone establish that the reported substance was unusable?',**self.cite(DEF,['D14','D28'],['L_RUBACALBA_USABLE']))
                key=next(reversed(c.s['clarifications']));self.call(JUDGE,'answer_clarification',key,reason='No particular purity or narcotic effect must be proved; distinguish usable form and quantity, identity, knowledge and intent. This answers only the actual procedural request.')
                self.call(DEF,'request_instruction','J_MIXTURE',reason='Keep the mixture amount and purity distinction explicit without erasing the affirmative testing account.',**self.cite(DEF,[],['L_RUBACALBA_USABLE']))
            self.call(JUDGE,'settle_elements',reason='Keep defendant-specific counts and separate elements.')
            self.call(JUDGE,'issue_instructions',reason='Issue the current applicable authored source-grounded directions.')
        elif st=='r3_closing':self.arguments('closing')
        elif st=='r3_verdict':self.finish_votes();return
        if self.court.s['verdict'] is None:self.call(JUDGE,'advance')
