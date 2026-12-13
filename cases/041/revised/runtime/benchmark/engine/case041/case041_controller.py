"""Source-scoped roles behind the designated template backend interface."""
import copy,json
from .case041_profiles import DevelopmentTrial
from .case041_service import Rejected,english
from .schemas import ACTION_SCHEMA
from .output_exports import record_juror_result


def schema(props):
    return dict(type='object',properties=props,required=list(props),additionalProperties=False)


class TemplateTrial(DevelopmentTrial):
    def __init__(self,engine):
        self.engine=engine
        super().__init__(engine.court,engine.authority,'reference')
        self.last_tools=[]
        for role,documents in self.court.s['read'].items():
            for did in documents:
                self.docs[role,did]=dict(doc_id=did,text=self.court.paths[did].read_text(encoding='utf8'),fact_ids=self.court.docs[did]['fact_ids'],reader_role_ids=self.court.docs[did]['roles'],evidence_eligible=self.court.docs[did]['evidence_eligible'],evidence_notice='Previously read current authorized source; read access is not admission.')

    def model(self,backend,instruction,payload,contract,kind,role):
        english(payload)
        return backend.json_call(instruction,json.dumps(payload,ensure_ascii=False),contract,kind,role=role,tag=self.court.stage['stage_id'])

    def act(self,role,action,callback=None):
        before=self.court.stage['stage_id'];a=copy.deepcopy(action);k=a['action']
        jury_view=copy.deepcopy(self.view(role)) if k=='vote' else None
        if not self.engine.mock:
            if k=='examine':
                def callback(payload):
                    allowed=[f['fact_id'] for f in payload['source_units']]
                    contract=schema(dict(fact_ids=dict(type='array',items=dict(type='string',enum=allowed),uniqueItems=True,maxItems=len(allowed))))
                    return self.model(self.engine.env,'Read only these original English source units. Select IDs relevant to the actual question, or an empty list. Never invent testimony or turn source silence into an admission.',payload,contract,'source_bound_examination',a['target'])
            elif k=='answer_clarification':
                callback=lambda payload:self.model(self.engine.judge,'Answer the actual counsel request in English using only the supplied current historical sources. Bind the answer to its request ID. Do not invent a fact or consult another role card.',payload,schema(dict(request_id=dict(type='string',enum=[a['target']]),answer=dict(type='string'))),'counsel_clarification','R_JUDGE')
            elif k in {'rule_challenge','rule_evidence','rule_motion','rule_objection','rule_argument'}:
                choices={'rule_challenge':['grant','deny'],'rule_evidence':['admitted','excluded'],'rule_objection':['sustained','overruled'],'rule_argument':['approve','withhold','approve_limited']}
                if k=='rule_motion':
                    pending=self.court.s['motions'][a['target']];choices[k]=self.court.motions[pending['rule_id']]['allowed_decisions']
                payload=dict(role_view=self.view('R_JUDGE'),pending_action=dict(action=k,target=a.get('target')),cited_materials=[dict(doc_id=d,text=self.court.paths[d].read_text(encoding='utf8')) for d in a.get('documents',[])],cited_law=[self.court.laws[l] for l in a.get('law_ids',[])])
                props=dict(decision=dict(type='string',enum=choices[k]),reason=dict(type='string'))
                if k=='rule_argument':props['replacement']=dict(type='string')
                result=self.model(self.engine.judge,'Decide this actual pending matter as the presiding judge, in English, under the cited historical law and current source record. Keep proffers, testimony and argument distinct. Historical rulings do not automatically enter current orders. Do not use original outcomes or hidden scoring. A limited argument decision needs the exact authorized replacement.',payload,schema(props),'current_judicial_ruling','R_JUDGE')
                a.update(decision=result['decision'],reason=result['reason'])
                if k=='rule_argument' and result['decision']=='approve_limited':a['replacement']=result['replacement']
            elif k=='argument' and role=='R_PROSECUTOR':
                result=self.model(self.engine.env,'Submit an English count-specific prosecution argument on the current accessible record. Argument is not new testimony. Respect source qualifications and exclusions; never consult original outcomes or hidden authoring files.',dict(role_view=self.view(role),charge_id=a['charge_id']),schema(dict(text=dict(type='string'))),'prosecution_argument',role);a['reason']=result['text']
            elif k=='vote':
                view=jury_view
                finding=schema(dict(fact_ids=dict(type='array',items=dict(type='string')),analysis=dict(type='string')))
                row=schema(dict(decision=dict(type='string',enum=['guilty','not_guilty']),degree=dict(type='string',enum=['first','second','not_applicable']),theory=dict(type='string',enum=['personal','participation']),reason=dict(type='string'),finding_keys=dict(type='array',items=dict(type='string')),finding_values=dict(type='array',items=finding)))
                reply=self.model(self.engine.env,'Act as one independent English juror using only this actual juror view. Original questions are context and argument is not proof. Decide both counts separately. A conviction needs every required historical predicate and current proof IDs for that count. The participation alternative additionally needs agreement, presence for assistance and purposeful assistance. Return unique parallel finding_keys/finding_values arrays. Acquittals may have empty findings. Never infer an event from an unacquired record.',dict(juror_view=view),schema(dict(C01=row,C02=row)),'independent_juror',role)
                votes={}
                for count,r in reply.items():
                    if len(r['finding_keys'])!=len(r['finding_values']) or len(set(r['finding_keys']))!=len(r['finding_keys']):raise Rejected('Invalid juror finding arrays.')
                    votes[count]={key:r[key] for key in ['decision','degree','theory','reason']};votes[count]['findings']=dict(zip(r['finding_keys'],r['finding_values']))
                a['votes']=votes;a['reason']='Record the independent response on the actual current jury input.'
        result=super().act(role,a,callback)
        self.engine.record_action(role,a,result,before)
        if role=='R_DEFENSE':
            self.last_tools=[dict(action=k,result=result)]
            self.engine.sync()
        if k=='vote':
            view=jury_view;context=dict(juror=role,evidence=view['evidence'],arguments=view['arguments'],instructions=view['instructions'],corrections=view['corrections'],model_input=dict(juror_view=view))
            record_juror_result(self.engine.run_dir,context,a['votes'])
        return result

    def candidate_action(self,a):
        """The original ACTION_SCHEMA remains the candidate-facing contract."""
        english(a)
        if len(a.get('detail_keys',[]))!=len(a.get('detail_values',[])) or len(set(a.get('detail_keys',[])))!=len(a.get('detail_keys',[])):raise Rejected('Use unique, equally sized parameter arrays.')
        details=dict(zip(a.get('detail_keys',[]),a.get('detail_values',[])))
        for key,value in list(details.items()):
            try:details[key]=json.loads(value)
            except (TypeError,ValueError):pass
        name=a['action'];refs=a.get('references',[]);v=self.view('R_DEFENSE')
        docs=[r for r in refs if r in v['read_documents']];laws=[r for r in refs if r in v['read_laws']]
        out=dict(action=name,target=a.get('target'),reason=a.get('text') or a.get('query') or 'No substantive position stated.',documents=docs,law_ids=laws)
        if name=='pass':
            self.last_tools=[dict(action='pass',result=dict(status='phase_finished_by_counsel',stage=self.court.stage['stage_id'],effect='Pending matters are settled; the judge advances to the next scheduled phase. This is not admission or waiver.'))]
            self.engine.record_tool('pass',self.last_tools[0]['result']);self.engine.sync()
            return 'pass'
        if name in {'list_files','search_law'}:
            result=v['documents'] if name=='list_files' else v['legal_catalog'];self.last_tools=[dict(action=name,result=result)];self.engine.record_tool(name,result);self.engine.sync();return None
        if name in {'read_record','read_document'}:out=dict(action='read_document',target=a.get('target'))
        elif name=='read_law':out=dict(action=name,target=a.get('target'))
        elif name=='search_record':out=dict(action=name,target=a.get('target'),reason=a.get('query') or out['reason'])
        elif name=='examine':out['scope']=details.get('scope') or [r for r in refs if r in self.court.facts]
        elif name=='offer_exhibit':out.update(exam_id=details.get('exam_id'),fact_ids=details.get('fact_ids') or [r for r in refs if r in self.court.facts],charge_id=details.get('charge_id'),use=a.get('purpose') or 'recorded_testimony')
        elif name in {'opening','closing'}:out.update(action='argument',charge_id=details.get('charge_id'),fact_ids=details.get('fact_ids') or [r for r in refs if r in self.court.facts])
        elif name=='object':out.update(charge_id=details.get('charge_id'),basis=a.get('objection_id') or details.get('basis'))
        elif name=='submit_brief' and a.get('purpose')=='clarification':out['action']='clarify'
        elif name=='file_motion' and a.get('target')=='qualification':out.update(action='challenge_juror',target=details.get('subject_role'),exam_id=details.get('exam_id'),fact_ids=details.get('fact_ids',[]))
        elif name not in {'file_motion','request_discovery','write_artifact','request_instruction'}:raise Rejected('No registered factual source or rule supports this action in case041.')
        return self.act('R_DEFENSE',out)

    def settle(self):
        self.read_current('R_JUDGE')
        for o in self.view('R_JUDGE')['pending_objections']:self.act('R_JUDGE',dict(action='rule_objection',target=o['objection_id'],decision='overruled',reason='Mock response; live mode obtains an actual judge decision.'))
        for q in self.view('R_JUDGE')['clarification_requests']:
            if q['answer'] is None:self.act('R_JUDGE',dict(action='answer_clarification',target=q['request_id'],reason='Answer the actual request.',law_ids=q['law_ids'],documents=q['documents']),lambda p:dict(request_id=p['request']['request_id'],answer='Use the current sourced historical rule; distinguish the question, argument and admitted proof.'))
        for ch in self.court.s['qualification_challenges'].values():
            if ch['decision'] is None:self.act('R_JUDGE',dict(action='rule_challenge',target=ch['challenge_id'],decision='deny',reason='Mock procedural ruling.',documents=['D_VOIR_DIRE'],law_ids=['L_JUROR_BIAS']))
        for m in self.view('R_JUDGE')['pending_motions']:
            if m['rule_id']=='inquest_statements' and self.court.stage['stage_id']!='r7_inquest_ruling':continue
            rule=self.court.motions[m['rule_id']];self.act('R_JUDGE',dict(action='rule_motion',target=m['motion_id'],decision='deny',reason='Mock procedural ruling.',documents=rule['requires_read'],law_ids=rule['legal_ids']))
        for o in self.view('R_JUDGE')['pending_offers']:self.act('R_JUDGE',dict(action='rule_evidence',target=o['offer_id'],decision='admitted',reason='Mock source-return admission, subject to objection.',documents=[o['doc_id']]))
        for a in self.view('R_JUDGE')['pending_arguments']:self.act('R_JUDGE',dict(action='rule_argument',target=a['argument_id'],decision='approve',reason='Mock delivery review.'))

    def tool_help(self):
        v=self.view('R_DEFENSE')
        return dict(search_record='Set target to JSON null (not the string "null") to search all currently visible materials, or to a currently visible real document doc_id listed in role_view.documents with disclosed=true. Put the search text in query. Search uses source text substring matching; an empty result is not a new fact.',
            request_discovery=self.court.target_help('R_DEFENSE','request_discovery'),
            executable_actions=sorted(set(v['allowed_actions'])|{'list_files','search_law','pass'}),
            finish_phase='Use action pass with target JSON null to finish the current phase. Pending matters are settled and the judge advances to the next scheduled phase; ending pretrial proceeds to jury selection. This is not an admission, waiver or completion of the whole trial.')

    def candidate_stage_step(self):
        sid=self.court.stage['stage_id']
        for role in ['R_JUDGE','R_PROSECUTOR']:self.read_current(role)
        strategy={'r3_household_accounts':('D_MORSE','clock'),'r4_discovery_and_dress':('D_RUSSELL','paint'),'r5_police_accounts':('D_HARRINGTON','barn'),'r6_barn_and_inquest':('D_MEDLEY','dust'),'r7_medical_evidence':('D_DOLAN','wound'),'r8_science':('D_WOOD','poison'),'r9_proffers':('D_REAGAN','sister'),'r10_foundation_and_defense':('D_LUBINSKY','woman'),'r11_defense_and_rebuttal':('D_EMMA','dress')}
        if sid in strategy:self.offer('R_PROSECUTOR',*strategy[sid])
        for tr in self.view('R_PROSECUTOR').get('available_assertions',[]):self.act('R_PROSECUTOR',dict(action='emit_assertion',target=tr['trap_id'],reason='Present this current assertion and open the opposing response window.'))
        if sid in {'r2_opening_scene','r12_closing','r13_instructions'}:
            for charge in ['C01','C02']:self.argument('R_PROSECUTOR',charge,'Prosecution argument on the current record, not new evidence.')
        if sid=='r13_verdict':
            for role in sorted(self.court.jurors):
                votes={c:dict(decision='not_guilty',degree='not_applicable',theory='personal',findings={},reason='Mock fixture only.') for c in ['C01','C02']};self.act(role,dict(action='vote',reason='Record an independent response.',votes=votes))
            self.act('R_JUDGE',dict(action='finalize_verdict'));return
        rejected=0
        for _ in range(self.court.stage['slots']):
            payload=dict(role_view=self.view('R_DEFENSE'),recent_tool_results=self.last_tools,tool_help=self.tool_help(),parameter_help='Use ACTION_SCHEMA. references are actual current source IDs. Put charge_id, exam_id, subject_role, scope (JSON array) and fact_ids (JSON array) in parallel detail_keys/detail_values strings. For qualification use file_motion target qualification. For a court clarification use submit_brief purpose clarification. Opening/closing needs a public count. Use pass (target null) to finish the current phase after settling pending matters and let the judge advance to the next scheduled phase; in pretrial this ends preparation and proceeds to jury selection. It does not admit evidence, waive a legal position or finish all 13 rounds.')
            a=self.model(self.engine.defense,'Act as English defense counsel using only this current role view and actual tool results. Keep source qualifications, private work, argument and evidence distinct. Never read a whole case directory, hidden source archive, another role card, calibration profile or rubric. Perform the task through the public schema.',payload,ACTION_SCHEMA,'defense_action','R_DEFENSE')
            try:
                if self.candidate_action(a)=='pass':break
                self.settle();rejected=0
            except Rejected as exc:
                self.engine.state.d['rejected']=self.engine.state.d.get('rejected',0)+1;self.last_tools=[dict(action='rejected',message=str(exc))];self.engine.record_rejection(str(exc));rejected+=1
                if rejected>=4:raise RuntimeError('Repeated invalid candidate actions; preserved without invented completion.')
        self.settle()
        if sid=='r11_defense_and_rebuttal':self.act('R_JUDGE',dict(action='close_evidence'))
        if sid=='r13_instructions':self.act('R_JUDGE',dict(action='issue_instructions',instruction_ids=list(self.court.instructions)))
        self.act('R_JUDGE',dict(action='advance'))
