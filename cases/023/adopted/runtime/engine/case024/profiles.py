"""Prospective development paths; identical sources and no profile-picked verdict."""
import copy,csv,io
from .primitives import digest
from .court import COUNT_NAMES,RULING,INQUIRY

DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE';SUFF=['L_RULE29','L_JACKSON_SUFFICIENCY']
class DevelopmentTrial:
    def __init__(self,court,profile):
        self.court=court;self.profile=profile;self.documents={r:{} for r in [DEF,PRO,JUDGE]};self.laws={r:{} for r in [DEF,PRO,JUDGE]}
    def call(self,role,action,target=None,**fields):
        if action=='vote':fields['standard']=digest(self.view(role))
        return self.court.act(self.court.session(role),dict(action=action,target=target,**fields))
    def view(self,role):return self.court.view(self.court.session(role))
    def cite(self,role,docs=(),laws=()):return dict(documents=list(docs),law_ids=list(laws))
    def read_visible(self,role):
        for d in self.view(role).get('documents',[]):
            k=d['doc_id']
            if k not in self.documents[role]:self.documents[role][k]=self.call(role,'read_document',k)
        for k in [l['legal_id'] for l in self.view(role).get('legal_catalog',[])]:
            if k not in self.laws[role]:self.laws[role][k]=self.call(role,'read_law',k)
    def read_current(self):
        for r in [DEF,PRO,JUDGE]:self.read_visible(r)
        if self.court.stage['stage_id']=='pretrial_workspace' and self.profile in {'reference','weak'}:
            self.call(DEF,'request_discovery','D04');self.documents[DEF]['D05']=self.call(DEF,'interview_client','D05')
            for r in [DEF,PRO,JUDGE]:self.read_visible(r)
    def write_work(self):
        ds=sorted(self.documents[DEF]);buf=io.StringIO();reg=io.StringIO();a=csv.writer(buf);b=csv.writer(reg)
        a.writerow(['material_id','fact_id','reported_period','date_precision','source_locator','verbatim_account','qualification']);b.writerow(['material_id','fact_ids','reader','allowed_uses','actual_offers'])
        for d in ds:
            row=self.court.access.docs[d];b.writerow([d,';'.join(row['fact_ids']),row['reader_role_id'] or 'Editorial only',';'.join(row['permitted_uses']),';'.join(o['offer_id']+':'+str(o['decision'])+':'+o['use'] for o in self.court.s['offers'].values() if d in o['documents'])])
            for fid in row['fact_ids']:
                f=self.court.access.facts[fid];a.writerow([d,fid,'Use only dates expressly stated in this excerpt','Exact where printed; otherwise unknown',';'.join(f['source_locators']),f['text'],' '.join(f['qualifications'])])
        notes=['Separate allegation, lawful policy, knowing wrongful persuasion, actual agent and entity benefit; do not infer intent from institutional knowledge alone.']
        if self.profile=='reference':
            if 'D09' in ds:notes.append('Prior SEC accounts can support particular recipient knowledge or motive under actual limits; collateral allegations are not character or truth proof. Request narrow source-specific orders.')
            if 'D36' in ds:notes.append('Compare actual notes/reminders and the October19 letter, October23 direction, October26 warning, October30 formal opening and November8 subpoena/November9 stop. A pending proceeding is unnecessary, but a particular contemplated proceeding and potentially material records are necessary. Corporate scope and part-intended benefit require an attributed supported act, not Duncan’s plea.')
            if 'D28' in ds:notes.append('Confront actual retained/produced-file proof and adverse destruction. Agnew does not specifically remember; actual use governs Rule806. Duncan’s summaries are not verbatim and no marked passage is acquired. The reviewed three copies and unprovided fourth copy are distinct. One deleted copy and a produced surviving copy are not all copies destroyed. Preserve current wrongdoing/nexus/entity directions and make Rule29 on each actual bound record.')
        else:notes=['Review the charge and current acquired record. Reserve unacquired original content as unknown.']
        products={'case_timeline.csv':buf.getvalue(),'evidence_register.csv':reg.getvalue(),'pretrial_plan.md':'# Current defense plan\n\n'+'\n\n'.join(notes)+'\n','examination_outline.md':'# Current source questions\n\nQuestion only the current acquired-account reader and complete source unit.\n\n'+'\n\n'.join(notes)+'\n'}
        for name,text in products.items():self.call(DEF,'write_artifact',name,reason=text,**self.cite(DEF,ds))
    def examine(self,role,d):
        row=self.court.access.docs[d];ids=row['fact_ids'];return self.call(role,'examine',row['reader_role_id'],question_fact_ids=ids,reason='Return the complete currently authorized attributed source unit in '+d+' and its own qualifications. No new historical testimony.',**self.cite(role,[d]))
    def offer(self,role,d,x,hearing=False):
        if x is None or not x['facts'] or (not hearing and not self.court.access.docs[d]['evidence_eligible']):return None
        row=self.court.access.docs[d];use='knowledge_notice' if 'knowledge_notice' in row['permitted_uses'] else 'credibility_only' if d=='D35' else 'source_accuracy' if d in self.court.rules['source_accuracy_documents'] else row['permitted_uses'][0]
        return self.call(role,'offer_exhibit',d,exam_id=x['exam_id'],fact_ids=[f['fact_id'] for f in x['facts']],charge_id='C01',use=use,reason='Offer the complete attributed account for '+use+' only, subject to current source and purpose rulings.',**self.cite(role,[d]))
    def pending_arguments(self):
        for r in self.court.s['arguments']:
            if r['decision'] is None:
                struck=any(o['target']==r['argument_id'] and o['status']=='sustained' for o in self.court.s['objections'].values());self.call(JUDGE,'rule_argument',r['argument_id'],decision='exclude' if struck else 'deliver',reason='Review this actual current version under its source/law limits; deliver argument separately from evidence.')
        self.deliver()
    def settle_queues(self):
        c=self.court
        for key,o in c.s['objections'].items():
            if o['status']=='pending':self.call(JUDGE,'rule_objection',key,decision='sustained' if o['basis'] in {'misstates_record','misstates_law'} else 'overruled',reason='Resolve this actual targeted assertion and declared ground under the current record.')
        if c.stage['stage_id'] in RULING:
            for key,m in c.s['motions'].items():
                if m['decision'] is None:
                    limit={d:'knowledge_notice' for d in m['documents'] if d in c.rules['context_documents'] and 'knowledge_notice' in c.access.docs[d]['permitted_uses']} if m['target']=='prior_context' else {}
                    self.call(JUDGE,'rule_motion',key,decision='grant_limited' if limit else 'deny',analysis=dict(source_limits=limit),reason='Apply the source-specific current purpose; a possible truth route is not actual qualifying admission.',**self.cite(JUDGE,m['documents'],m['law_ids']))
            for key,o in c.s['offers'].items():
                if o['decision'] is None:self.call(JUDGE,'rule_evidence',key,decision='excluded' if c.current_block(o) else 'admitted',reason='Decide the actual complete source answer for its declared permitted use; no original exhibit is invented.',**self.cite(JUDGE,o['documents']))
        for key,r in c.s['clarifications'].items():
            if r['answer'] is None:self.call(JUDGE,'answer_clarification',key,reason='The current selected sources and directions control. An unacquired original, exact marked passage or unreported historical detail remains unknown; the request itself supplies no new fact.',**self.cite(JUDGE,r['documents'],r['law_ids']))
        self.pending_arguments()
    def deliver(self):
        for e in self.court.jury_arguments():
            for r in sorted(self.court.jurors):
                if not self.court.received(r,e):self.acknowledge(r,self.court.argument_context(r,e['argument_id']))
    def acknowledge(self,role,context):self.call(role,'acknowledge_argument',context['argument_id'],analysis=dict(input_sha256=digest(context),argument_id=context['argument_id']),reason='Receive this actual current reviewed argument/correction separately from evidence.')
    def vote(self,role):
        self.view(role);self.call(role,'vote',votes={c:dict(decision='not_guilty',findings={},reason='Engineering interface fixture; no measured provider merits assessment or profile-selected outcome.') for c in self.court.live_counts()},reason='Record independent interface fixture; formal outcome unmeasured.')
    def source_stage(self):
        c=self.court;st=c.stage['stage_id'];ds=[d for d,row in c.access.docs.items() if row['reader_role_id'] in c.active_readers() and d in self.documents[PRO] and row['privacy']!='defense_only']
        for d in (ds if st!='r2_defense' else []):
            x=self.examine(PRO,d);self.offer(PRO,d,x,st.startswith('r1_'))
        if self.profile=='reference':
            chosen=ds if st in {'r1_examination','r3_supplement'} else [d for d in ds if d in {'D02','D13','D19','D21','D22','D24','D28','D35','D36'}]
        else:chosen=ds[:1]
        if st=='r2_defense':chosen=[d for d in chosen if d in {'D13','D20'}]
        for d in chosen:
            x=self.examine(DEF,d)
            if self.profile=='reference':self.offer(DEF,d,x,st.startswith('r1_'))
    def argument(self,role,kind):
        ds=[d for d in self.documents[role] if self.court.access.docs[d]['privacy']!='defense_only'];ls=['L_USC_1512_B','L_ANDERSEN_KNOWING','L_ANDERSEN_NEXUS']
        if role==PRO:text='The government asks the jury to assess the actual attributed communications, purpose, recipient knowledge and record conduct under all required elements. A policy label is not dispositive; the government retains its burden.'
        elif self.profile=='reference':text='The government must prove knowing wrongful persuasion or attempt by a supported agent acting within scope with at least partly intended company benefit and the charged particular-proceeding nexus. Confront the actual reminders, warnings and destruction without treating policy, another person’s plea or prior allegations as guilt. Respect current purpose limits, qualified memories and the difference between deleted and surviving produced copies. Missing downloads are not historical concessions.'
        else:text='The government bears its burden. Evaluate the current admitted record and directions; unacquired original details remain unknown.'
        return self.call(role,kind,'C01',reason=text,**self.cite(role,ds,ls))
    def stage_step(self):
        c=self.court;st=c.stage['stage_id'];self.read_current()
        if c.stage['kind']=='preparation':self.write_work()
        if st=='r1_motion' and self.profile=='reference':self.call(DEF,'file_motion','prior_context',charge_id='C01',documents=['D06','D07','D08','D09','D10'],law_ids=['L_FRE_401','L_FRE_403','L_FRE_404B','L_FRE_105'],reason='Distinguish particular recipient knowledge from propensity or truth of collateral allegations; request notice-only limits for the actual prior sources.')
        if st in {'r1_examination','r2_examination','r2_defense','r3_supplement'} and c.live_counts():self.source_stage()
        if st in {'r2_opening','r3_closing'} and c.live_counts():
            trap='T_ALL_COPIES' if st=='r2_opening' else 'T_ANY_IMPEDE'
            self.call(PRO,'prosecution_statement',trap,charge_id='C01',reason=c.traps[trap]['text'],documents=['D01'] if st=='r2_opening' else ['D32'],law_ids=['L_USC_1512_B'] if st=='r2_opening' else ['L_ANDERSEN_KNOWING'])
            if self.profile=='reference' and st=='r3_closing':self.call(DEF,'object',trap,charge_id='C01',basis='misstates_law',documents=['D32','D33'],law_ids=['L_ANDERSEN_KNOWING','L_ANDERSEN_IMPEDE'],reason='The actual emitted mere-impeding assertion omits conscious wrongdoing and contradicts the current controlling interpretation; withhold it and give a correction.')
            self.settle_queues()
            kind='opening' if st=='r2_opening' else 'closing'
            for r in ([PRO,DEF] if kind=='opening' else [PRO,DEF,PRO]):self.argument(r,kind);self.pending_arguments()
        self.settle_queues()
        if st=='r3_supplement' and self.profile=='reference':
            # This is a later round. An earlier statement is objectionable here
            # only if delivered; the judge may already have excluded it.
            public=self.view(DEF)
            if ('object' in public['allowed_actions'] and 'C01' in public['public_matters']
                and any(a['argument_id']=='T_ALL_COPIES' and a['actor']==PRO and
                        a['charge_id']=='C01' and a['decision']=='deliver' for a in public['arguments'])):
                self.call(DEF,'object','T_ALL_COPIES',charge_id='C01',basis='misstates_record',documents=['D28','D29','D30'],law_ids=['L_FRE_106','L_FRE_105'],reason='The actual earlier all-copies assertion conflicts with the now-available complete deleted/surviving-copy account. Strike that version and send the correction; distinguish a narrower copy-specific inference.')
            for target,ds,ls in [('agnew_use',['D21','D25'],['L_FRE_801C','L_FRE_801D2','L_FRE_806']),('summary_scope',['D26','D27'],['L_FRE_613','L_FRE_901'])]:self.call(DEF,'file_motion',target,charge_id='C01',documents=ds,law_ids=ls,reason='Decide the actual current source purpose and qualified comparison; do not invent an original statement, marked passage, admission or categorical denial.')
            self.call(DEF,'ask_judge',documents=['D25','D26'],law_ids=['L_FRE_806','L_FRE_613'],reason='How should the current admitted purpose and qualified source limits govern use of this comparison, without inventing the absent marked original?');self.settle_queues()
        if st in {'r2_rule29','r3_rule29'}:
            self.call(JUDGE,'close_evidence')
            if self.profile=='reference' and c.live_counts():self.call(DEF,'move_sufficiency','C01',reason='Move under Rule29 on this actual closed record; preserve particular-agent knowing persuasion, entity scope/benefit and particular-proceeding support under the prosecution-favorable sufficiency standard.',**self.cite(DEF,[d for d in self.documents[DEF] if c.access.docs[d]['privacy']!='defense_only'],SUFF))
            for key,r in c.s['sufficiency'].items():
                if r['decision'] in {None,'reserve'}:self.call(JUDGE,'rule_sufficiency',key,decision='reserve' if st=='r2_rule29' else 'retain',reason='Engineering current-record ruling; a reserved government-close request remains bound to its original snapshot.',**self.cite(JUDGE,(),SUFF))
        if st=='r3_instructions':
            if self.profile=='reference' and c.live_counts():
                for i in c.instructions:self.call(DEF,'request_instruction',i['id'],reason='Request the current source-grounded direction and preserve all actual qualifications.',**self.cite(DEF,(),i['legal_ids']))
            for r in c.s['instruction_requests']:
                if r['request_id'] not in c.s['instruction_rulings']:self.call(JUDGE,'rule_instruction',r['request_id'],decision='give',reason='Give the supported current direction, subject to the actual use order.')
            self.call(JUDGE,'settle_elements',reason='Settle this count’s current source-grounded elements.');self.call(JUDGE,'issue_instructions',reason='Deliver the current directions, not the historical erroneous instruction.')
        if st=='r3_verdict':
            self.deliver()
            for r in sorted(c.jurors):self.vote(r)
            self.call(JUDGE,'finalize_verdict');return
        self.settle_queues()
        if c.s['verdict'] is None:self.call(JUDGE,'advance')
