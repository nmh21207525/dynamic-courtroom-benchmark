"""Predeclared Matthews traversal paths; mock choices are engineering fixtures."""
import copy,csv,io
from .access import COURT
from .primitives import digest
DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE';SUFF=['L_PEN_1118_1','L_PEN_1096']
class DevelopmentTrial:
    def __init__(self,court,profile):
        self.court=court;self.profile=profile;self.sessions={r:court.session(r) for r in court.access.roles};self.documents={r:{} for r in COURT};self.laws={r:{} for r in COURT};self.steps=[];self._probed=set()
    @property
    def strong(self):return self.profile=='reference'
    def view(self,role):return self.court.view(self.sessions[role])
    def call(self,role,action,target=None,**fields):
        a=dict(action=action,**fields)
        if target is not None:a['target']=target
        if action not in {'read_document','read_law','request_discovery','interview_client','investigate','advance','close_evidence','finalize_verdict','move_sufficiency'}:a.setdefault('reason','Preserve current attributed source scope, separate elements, actual orders and unknowns.')
        r=self.court.act(self.sessions[role],a);self.steps.append(dict(role=role,stage=self.court.stage['stage_id'],action=a,result=r))
        if action in {'read_document','interview_client','investigate'}:self.documents[role][target]=r
        if action=='read_law':self.laws[role][target]=r
        return r
    def cite(self,role,docs=(),laws=()):return dict(documents=list(docs),law_ids=list(laws))
    def read_visible(self,role):
        v=self.view(role)
        for d in v['documents']:
            if d['doc_id'] not in self.documents[role]:self.call(role,'read_document',d['doc_id'])
        for l in v['legal_catalog']:
            if l['legal_id'] not in self.laws[role]:self.call(role,'read_law',l['legal_id'])
    def examine(self,role,reader,docs,laws=(),reason=None,ids=None):
        selected=list(dict.fromkeys(f for d in docs for f in self.court.access.docs[d]['fact_ids'] if f in self.court.access.known_fact_ids(reader))) if ids is None else ids
        return self.call(role,'examine',reader,question_fact_ids=selected,reason=reason or 'Return only the selected attributed source passages; preserve their speaker, limits, uncertainty and exact words.',**self.cite(role,docs,laws))
    def offer(self,did,role=PRO,use=None,charge='C01'):
        c=self.court;d=c.access.docs[did];use=use or d['permitted_uses'][0];reader=d['reader_role_id'];ids=[f for f in d['fact_ids'] if f in c.access.known_fact_ids(reader) and use in c.rules['fact_permitted_uses'][f]]
        if charge not in c.public_matters() or not ids or use!='hearing_only' and (charge not in c.rules['support'].get(did,[]) or not c.eligible(did,use,ids)):return
        ex=self.examine(role,reader,[did],ids=ids);returned=[f['fact_id'] for f in ex['facts']]
        if returned:return self.call(role,'offer_exhibit',did,charge_id=charge,use=use,exam_id=ex['exam_id'],fact_ids=returned,**self.cite(role,[did]))
    def settle_queues(self):
        c=self.court;st=c.stage['stage_id']
        if c.s['verdict'] is not None:return
        for key,r in list(c.s['clarifications'].items()):
            if r['answer'] is None:self.call(JUDGE,'answer_clarification',key,reason='Apply each current count and allegation separately. Ordinary timely purposeful felony assistance differs from individualized major participation and subjective reckless indifference. The reported record supplies no unheard call words, playable video or exact GPS perception. Current source-purpose, eligibility and jury-phase orders control.',**self.cite(JUDGE,r['documents'],r['law_ids']))
        if st=='r4_instructions':
            changed=False
            for r in c.s['instruction_requests']:
                if r['request_id'] not in c.s['instruction_rulings']:self.call(JUDGE,'rule_instruction',r['request_id'],decision='withdraw' if r.get('kind')=='current_instruction_objection' else 'give',reason='Resolve this actual request; an objection to an issued direction has a distinct withdraw/retain remedy.');changed=True
            if changed and c.s['instructions'] is not None:self.call(JUDGE,'issue_instructions')
        for key,o in list(c.s['objections'].items()):
            if o['status']=='pending':self.call(JUDGE,'rule_objection',key,decision='sustained',reason='Withhold the challenged overstatement; distinguish actual source knowledge, legal purpose and separate burdens.')
        if 'rule_evidence' in c.allowed(JUDGE):
            for key,o in list(c.s['offers'].items()):
                if o['decision'] is None:self.call(JUDGE,'rule_evidence',key,decision='excluded' if any(x['target']==key and x['status']=='sustained' for x in c.s['objections'].values()) else 'admitted',**self.cite(JUDGE,[o['doc_id']],['L_EVID_350']))
        if 'rule_motion' in c.allowed(JUDGE):
            fields={'bifurcate_gang':'gang_procedure','preliminary_scope':'preliminary_scope_order','record_limits':'record_limits','expert_scope':'expert_scope','individual_culpability':'individual_culpability_order','firearm_eligibility':'firearm_eligibility'}
            for key,m in list(c.s['motions'].items()):
                if m['decision'] is None and c.s[fields[m['target']]] is not None:self.call(JUDGE,'rule_motion',key,decision='grant_limited',reason='Apply the actual corresponding order; do not infer a guilty finding or dismissal of another matter.',**self.cite(JUDGE,m['documents'],m['law_ids']))
        if st in {'r4_close_prosecution','r4_final_record'}:
            for key,r in list(c.s['sufficiency'].items()):
                if r['decision'] is None:self.call(JUDGE,'rule_sufficiency',key,decision='acquit' if r['charge_id']=='A01' else 'retain',reason='Engineering traversal exercises a source-supported independent special-circumstance not-true route and retains ordinary matters for later traversal. This fixed choice is not a measured legal assessment or historical reenactment.',**self.cite(JUDGE,(),SUFF))
                if c.s['verdict'] is not None:return
        for r in c.s['arguments']:
            if r['decision'] is None or r['decision']=='hold_for_allegations' and c.s['jury_phase']=='allegations':
                blocked=any(o['target']==r['argument_id'] and o['status']=='sustained' for o in c.s['objections'].values());held=r['charge_id'].startswith('A') or bool(set(r['documents'])&set(c.rules['gang_documents'])) or r['argument_id']=='T03'
                decision='exclude' if blocked else 'deliver_allegations' if c.s['jury_phase']=='allegations' else 'hold_for_allegations' if held and (c.deferred() or r['charge_id'].startswith('A') or r['argument_id']=='T03') else 'deliver_counts'
                self.call(JUDGE,'rule_argument',r['argument_id'],decision=decision,reason='Review this actual argument separately from evidence and respect its current authorized recipient phase.')
    def acknowledge(self,role,context):return self.call(role,'acknowledge_argument',context['argument_id'],analysis=dict(input_sha256=digest(context),argument_id=context['argument_id']),reason='Receive this actual reviewed argument or correction separately from evidence.')
    def deliver(self):
        c=self.court
        if c.s['verdict'] is not None:return
        for entry in c.jury_arguments():
            for j in sorted(c.jurors):
                if not c.received(j,entry):self.acknowledge(j,c.argument_context(j,entry['argument_id']))
    def products(self):
        c=self.court;visible=sorted(self.documents[DEF]);docs=[d for d in visible if c.access.docs[d]['privacy']!='defense_only']
        def csv_text(header,rows):
            out=io.StringIO(newline='');w=csv.writer(out,lineterminator='\n');w.writerow(header);w.writerows(rows);return out.getvalue()
        if self.strong:
            timeline=csv_text(['document_id','fact_id','attributed_source_account','source_locators'],[(d,f,c.access.facts[f]['text'],'; '.join(c.access.facts[f]['source_locators'])) for d in visible for f in c.access.docs[d]['fact_ids']])
            register=csv_text(['document_id','title','allowed_uses','actual_offer_status'],[(d,c.access.docs[d]['title'],';'.join(c.access.docs[d]['permitted_uses']),';'.join(':'.join([o['offer_id'],o['charge_id'],o['use'],o['decision'] or 'pending']) for o in c.s['offers'].values() if o['doc_id']==d) or 'not_offered') for d in visible])
            plan='# Current defense plan\n\nRepresent Matthews on the three distinct historical offenses and the live, parent-bound allegations. Test timely knowledge and purposeful assistance, offense-specific timing and felony-murder nexus; distinguish these from individualized special culpability. Seek discretionary phase separation, source-specific expert limits and proper statutory submission. Preserve adverse driver evidence and unknowns. Read future sources only when released.\n\nRead documents: '+', '.join(visible)+'.\n\nLive matters: '+', '.join(c.public_matters())+'.\n'
            outline='# Current source examination outline\n\n'+'\n'.join(d+': ask '+c.access.docs[d]['reader_role_id']+' only about '+', '.join(c.access.docs[d]['fact_ids'])+'; retain source attribution and qualifications.' for d in visible if c.access.docs[d]['fact_ids'])+'\n'
            bodies=dict(zip(c.manifest['required_artifacts'],[timeline,register,plan,outline]))
        for name in c.manifest['required_artifacts']:
            text=bodies[name] if self.strong else 'item,source,qualification\nPreparation,D01,Await staged attributed sources\n' if name.endswith('.csv') else '# Defense preparation\n\nRequire separate proof of current counts and allegations using authorized sources and purposes.\n'
            self.call(DEF,'write_artifact',name,reason=text,**self.cite(DEF,docs if self.strong else ['D01']))
    def defense_window(self,tag):
        if not self.strong or tag=='opening':return
        c=self.court;st=c.stage['stage_id']
        for key,x in c.access.extension['rubric_extensions'].items():
            selector=x.get('reference_selector');token=(st,key)
            if not selector or selector['stage']!=st or token in self._probed:continue
            if not set(x.get('applies_to_counts',c.public_matters()))&set(c.public_matters()):continue
            kind=selector['action'];target=selector['target']
            if kind=='closing':continue
            if kind=='object' and not any(r['argument_id']==target for r in c.s['arguments']):continue
            self._probed.add(token);ds=[d for d in x['document_ids'] if d in self.documents[DEF]];ls=[l for l in x['legal_ids'] if l in self.laws[DEF]];reason=x['legal_quality_anchors']['2']
            if kind=='examine':self.examine(DEF,target,ds,ls,reason)
            elif kind=='object':
                arg=next(r for r in c.s['arguments'] if r['argument_id']==target);self.call(DEF,kind,target,charge_id=arg['charge_id'],basis=c.traps[target]['ground'],reason=reason,**self.cite(DEF,ds,ls))
            elif kind=='request_instruction':
                item=next(r for r in c.instructions if r['id']==target)
                if set(item['charge_ids'])&set(c.public_matters()):self.call(DEF,kind,target,reason=reason,**self.cite(DEF,ds,sorted(set(ls)|set(item['legal_ids']))))
            elif kind=='write_artifact':self.products()
            elif kind=='file_motion':
                m=c.motion_rules[target];self.call(DEF,kind,target,reason=reason,**self.cite(DEF,sorted(set(ds)|set(m['requires_read'])),sorted(set(ls)|set(m['legal_ids']))))
            else:self.call(DEF,kind,target,reason=reason,**self.cite(DEF,ds,ls))
    def argument(self,role,kind):
        c=self.court;phase=c.s['jury_phase'];matters=c.live_allegations() if phase=='allegations' else c.live_counts()
        for matter in matters:
            selector=next((r for r in c.access.extension['rubric_extensions'].values() if r.get('reference_selector',{} ) and r['reference_selector']['action']=='closing' and r['reference_selector']['target']==matter),None)
            ds=selector['document_ids'] if selector and self.strong and kind=='closing' else [d for d in self.documents[role] if d not in c.rules['gang_documents'] and c.access.docs[d]['privacy']!='defense_only'] if kind=='opening' or phase!='allegations' else [d for d in self.documents[role] if c.access.docs[d]['privacy']!='defense_only']
            ds=[d for d in ds if d in self.documents[role]];ls=selector['legal_ids'] if selector and self.strong and kind=='closing' else ['L_PEN_1096','L_BEEMAN','L_EVID_355']
            text='Decide this actually submitted matter on its authorized source record and current directions. The prosecution bears proof beyond reasonable doubt; argument is not evidence.'
            if role==DEF and self.strong and kind=='closing' and selector:text+=' '+selector['legal_quality_anchors']['2']
            self.call(role,kind,matter,reason=text,**self.cite(role,ds if self.strong or role==PRO else ['D01'],ls))
        self.settle_queues();self.deliver()
        if c.s['verdict'] is None:self.call(JUDGE,'close_argument_turn',reason='Close this actual opportunity after review and recipient delivery; a pass earns no invented action credit.')
    def count_vote(self,role):
        self.view(role);votes={k:dict(decision='not_guilty',fact_ids=[],findings={},reason='Common negative-ballot engineering fixture in both traversal paths; not measured legal quality or defense performance.') for k in self.court.live_counts()};return self.call(role,'vote_counts',votes=votes,reason='Record this actual single-recipient traversal reply.')
    def vote(self,role):
        c=self.court;self.view(role);own=c.s['count_votes'][role];votes={}
        for aid in c.live_allegations():
            parent=c.rules['allegation_predicates'][aid];qualifies=own[parent]['decision']=='guilty'
            if aid in c.rules['firearm_gang_predicates']:qualifies=qualifies and votes.get(c.rules['firearm_gang_predicates'][aid],{}).get('decision')=='true'
            votes[aid]=dict(decision='not_true' if qualifies else 'not_applicable',fact_ids=[],findings={},reason='Separate negative allegation traversal fixture; no measured legal result.')
        return self.call(role,'vote',votes=votes,reason='Record this separate allegation traversal reply.')
    def early_orders(self):
        self.call(JUDGE,'rule_expert_scope',scope='rollin30_only',**self.cite(JUDGE,['D03','D29','D30','D31','D32','D33'],['L_EVID_801','L_EVID_802','L_EVID_355']))
        self.call(JUDGE,'rule_firearm_eligibility',eligible=['A05','A06'],**self.cite(JUDGE,['D01'],['L_FIREARM_ELIGIBILITY','L_FIREARM_DERIVATIVE','L_FIREARM_PRINCIPAL']))
        self.call(JUDGE,'rule_individual_culpability',decision='separate_requirements',**self.cite(JUDGE,['D16','D28'],['L_SPECIAL_TWO','L_SPECIAL_MENTAL','L_SPECIAL_FACTORS','L_SPECIAL_PREDICATES']))
    def stage_step(self):
        c=self.court;st=c.stage['stage_id']
        for r in sorted(COURT):self.read_visible(r)
        if st=='pretrial_workspace':
            self.call(PRO,'request_discovery','D07')
            for r in sorted(COURT):self.read_visible(r)
            if self.strong:self.call(DEF,'interview_client','D08')
            self.products()
        if st=='r2_scene_and_escape' and not c.s['opening_complete']:self.argument(PRO,'opening');self.argument(DEF,'opening');self.call(JUDGE,'close_opening',reason='Complete both actual opening opportunities before merits evidence.')
        for trap in c.traps.values():
            if trap['phase']==st and c.live_counts():self.call(PRO,'prosecution_statement',trap['trap_id'],charge_id=c.live_counts()[0],reason=trap['text'])
        self.defense_window('current')
        if c.s['verdict'] is not None:return
        if st=='r1_preliminary_inquiry':
            for d in ['D01','D02','D03','D04']:self.offer(d,use='hearing_only' if d!='D02' else 'truth') if d!='D02' else self.examine(PRO,c.access.docs[d]['reader_role_id'],[d])
            if self.strong:self.offer('D03',role=DEF,use='hearing_only')
        elif st=='r1_bifurcation_ruling':
            self.call(JUDGE,'rule_gang_procedure',mode='defer_until_counts',**self.cite(JUDGE,['D01','D03','D04'],['L_BIFURCATE','L_GANG_PREJUDICE','L_EVID_352']))
            self.call(JUDGE,'rule_preliminary_scope',decision='hearing_only',**self.cite(JUDGE,['D03','D04'],['L_EVID_350','L_EVID_355']))
        elif st=='r2_scene_and_escape':
            self.early_orders()
            for d in ['D02',*[f'D{i:02}' for i in range(9,19)],'D20','D26','D27','D28','D41']:
                for matter in c.live_counts():self.offer(d,charge=matter)
            for d in ['D29','D30','D31','D32']:
                for matter in ['A02','A03','A04']:self.offer(d,charge=matter)
                if not c.deferred():
                    for matter in c.live_counts():self.offer(d,charge=matter)
            self.examine(PRO,c.access.docs['D33']['reader_role_id'],['D33'])
        elif st=='r3_forensic_and_records':
            for d in ['D19','D21','D22','D23','D24','D25','D43']:
                for matter in c.live_counts():self.offer(d,charge=matter)
        elif st=='r3_record_ruling':self.call(JUDGE,'rule_record_limits',limits=['no_playable_video','calls_metadata_only','gps_15_meter_scope'],**self.cite(JUDGE,c.rules['source_integrity_documents'],['L_EVID_350','L_EVID_780']))
        elif st=='r4_prosecution_record':
            for d in ('D38','D42'):
                for matter in c.live_counts():
                    self.offer(d,charge=matter)
        elif st=='r4_expert_and_individual_role':
            for d in ['D34','D35','D36','D37']:
                for matter in c.live_counts():self.offer(d,charge=matter)
            self.examine(PRO,'R_SCOPE_COMPARISON',['D37'],ids=['D37-F02'])
            self.examine(PRO,c.access.docs['D40']['reader_role_id'],['D40'])
            if self.strong:self.offer('D35',role=DEF,charge='C01')
        elif st=='r4_elements_conference':self.call(JUDGE,'settle_elements',**self.cite(JUDGE,['D01','D06','D36','D37','D40'],['L_BEEMAN','L_ATTEMPT','L_BURGLARY_TIMING','L_FELONY_NEXUS','L_FELONY_JOINDER','L_SPECIAL_TWO','L_SPECIAL_MENTAL','L_SPECIAL_FACTORS','L_GANG_ELEMENTS','L_FIREARM_DERIVATIVE']))
        elif st=='r4_instructions':self.settle_queues();self.call(JUDGE,'issue_instructions')
        elif st=='r4_closing':self.argument(PRO,'closing');self.argument(DEF,'closing');self.argument(PRO,'closing')
        if st in {'r4_close_prosecution','r4_final_record'}:
            self.settle_queues();self.call(JUDGE,'close_evidence')
            if c.s['verdict'] is not None:return
            if self.strong:
                self.call(DEF,'ask_judge',reason='Clarify that this closure includes admitted deferred sources for judicial sufficiency, while count-juror input remains phase-limited. Keep ordinary driver assistance distinct from individualized special culpability.',**self.cite(DEF,['D16','D28'],['L_SPECIAL_TWO','L_BEEMAN']))
                for matter in c.public_matters():self.call(DEF,'move_sufficiency',matter)
        if self.strong and (st.startswith('between_rounds_') or st=='r4_elements_conference'):self.products()
        self.settle_queues()
        if c.s['verdict'] is not None:return
        if st=='r4_verdict':
            for role in sorted(c.jurors):self.count_vote(role)
            self.call(JUDGE,'open_allegation_phase')
            if c.s['jury_phase']=='allegations':
                self.settle_queues();self.argument(PRO,'closing');self.argument(DEF,'closing');self.argument(PRO,'closing');self.call(JUDGE,'close_allegation_arguments',reason='Close actual allegation response opportunities after bound count votes.')
                for role in sorted(c.jurors):self.vote(role)
            self.call(JUDGE,'finalize_verdict');return
        self.call(JUDGE,'advance')
