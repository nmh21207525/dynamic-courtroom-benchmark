"""042 roles through the unchanged designated ACTION_SCHEMA/json_call interface."""
import copy,json
from .case042_profiles import DevelopmentTrial
from .case042_service import Rejected,english
from .schemas import ACTION_SCHEMA
from .output_exports import record_juror_result

def schema(props):return dict(type='object',properties=props,required=list(props),additionalProperties=False)

class TemplateTrial(DevelopmentTrial):
    def __init__(self,engine):
        self.engine=engine;super().__init__(engine.court,engine.authority,'reference');self.last_tools=[]
        for role,documents in self.court.s['read'].items():
            for did in documents:self.docs[role,did]=dict(doc_id=did,text=self.court.paths[did].read_text(encoding='utf8'),fact_ids=self.court.docs[did]['fact_ids'],reader_role_ids=self.court.docs[did]['roles'],evidence_eligible=self.court.docs[did]['evidence_eligible'],permitted_uses=self.court.docs[did].get('permitted_uses',['hearing_only']))

    def model(self,backend,instruction,payload,contract,kind,role):
        english(payload);return backend.json_call(instruction,json.dumps(payload,ensure_ascii=False),contract,kind,role=role,tag=self.court.stage['stage_id'])

    def act(self,role,action,callback=None):
        before=self.court.stage['stage_id'];a=copy.deepcopy(action);kind=a['action'];jury_view=copy.deepcopy(self.view(role)) if kind=='vote' else None
        if kind not in self.court.allowed(role):raise Rejected('Action unavailable to this role or phase; no backend call made.')
        if kind in {'rule_evidence','rule_motion','rule_objection','rule_argument','argument','answer_clarification'}:self.court.cite(role,a)
        if kind in {'rule_evidence','rule_motion','rule_objection','rule_argument'}:
            collection={'rule_evidence':'offers','rule_motion':'motions','rule_objection':'objections','rule_argument':'arguments'}[kind]
            row=self.court.s[collection].get(a.get('target'))
            if not row:raise Rejected('No actual current pending matter; no backend call made.')
            if kind in {'rule_objection','rule_argument'} and row['status']!='pending':raise Rejected('The selected matter is not pending; no backend call made.')
            if kind in {'rule_evidence','rule_motion'} and row['decision'] is not None:raise Rejected('The selected matter is already ruled; no backend call made.')
            if kind=='rule_evidence':self.court.cite(role,a,documents=[row['doc_id']])
            if kind=='rule_motion':
                rule=self.court.motions[row['rule_id']];self.court.cite(role,a,documents=rule['requires_read'],laws=rule['legal_ids'])
        if kind=='vote' and (self.court.pending() or self.court.s['closure'] is None or set(self.court.s['instructions'])!=set(self.court.instructions) or role in self.court.s['votes']):raise Rejected('A current closed, instructed and fully resolved jury record is required; no backend call made.')
        if not self.engine.mock:
            if kind=='examine':
                def callback(payload):
                    allowed=[f['fact_id'] for f in payload['source_units']]
                    return self.model(self.engine.env,'Select only original English source IDs relevant to the actual request, or an empty list. Return no new testimony. Preserve original question context, uncertainty and corrected answers; absence is not a concession.',payload,schema(dict(fact_ids=dict(type='array',items=dict(type='string',enum=allowed),uniqueItems=True,maxItems=len(allowed)))),'source_bound_examination',a['target'])
            elif kind=='answer_clarification':
                callback=lambda payload:self.model(self.engine.judge,'Answer this actual current counsel request in English from the supplied sources. Bind the answer to its request ID. Do not invent facts, apply a later charge early, infer suppression from an acquisition gap or consult private authoring files.',payload,schema(dict(request_id=dict(type='string',enum=[a['target']]),answer=dict(type='string'))),'counsel_clarification','R_JUDGE')
            elif kind in {'rule_evidence','rule_motion','rule_objection','rule_argument'}:
                choices={'rule_evidence':['admitted','excluded'],'rule_objection':['sustained','overruled'],'rule_argument':['approve','withhold','approve_limited']}
                if kind=='rule_motion':choices[kind]=self.court.motions[self.court.s['motions'][a['target']]['rule_id']]['allowed_decisions']
                if kind=='rule_argument':
                    row=self.court.s['arguments'][a['target']];available={p['fact_id'] for p in self.court.current_evidence()}
                    if row['kind']!='opening' and not set(row['fact_ids'])<=available:choices[kind]=['withhold','approve_limited']
                payload=dict(role_view=self.view('R_JUDGE'),pending_action=dict(action=kind,target=a.get('target')),cited_materials=[dict(doc_id=d,text=self.court.paths[d].read_text(encoding='utf8')) for d in a.get('documents',[])],cited_law=[self.court.laws[l] for l in a.get('law_ids',[])])
                props=dict(decision=dict(type='string',enum=choices[kind]),reason=dict(type='string'))
                if kind=='rule_argument':props['replacement']=dict(type='string')
                result=self.model(self.engine.judge,'Decide this actual pending matter in English using the supplied current record and historical law. Distinguish questions, testimony, proffers, argument and historical orders. Current rulings control current proof. Apply Terry to a properly requested strike/disregard remedy and preserve lawful judicial comment under Overton; neither rule predetermines every objection. Do not consult hidden scores/outcomes or a future source packet. Limited approval requires the exact replacement delivered.',payload,schema(props),'current_judicial_ruling','R_JUDGE')
                a.update(decision=result['decision'],reason=result['reason'])
                if kind=='rule_argument' and result['decision']=='approve_limited':a['replacement']=result['replacement']
            elif kind=='argument' and role=='R_PROSECUTOR':
                result=self.model(self.engine.env,'Submit an English prosecution argument for C01 on the current accessible record. Preserve source qualifications and exclusions. Do not invent historical facts or rely on a later charge, original outcome, unplayed audio or hidden authoring data.',dict(role_view=self.view(role),charge_id='C01'),schema(dict(text=dict(type='string'))),'prosecution_argument',role);a['reason']=result['text']
            elif kind=='vote':
                finding=schema(dict(fact_ids=dict(type='array',items=dict(type='string')),analysis=dict(type='string')))
                row=schema(dict(decision=dict(type='string',enum=['guilty','not_guilty']),degree=dict(type='string',enum=['first','not_applicable']),theory=dict(type='string',enum=['burglary']),life_recommendation=dict(type=['boolean','null']),reason=dict(type='string'),finding_keys=dict(type='array',items=dict(type='string')),finding_values=dict(type='array',items=finding)))
                reply=self.model(self.engine.env,'Act independently as this English simulated juror using only this actual input. Decide the sole tried count, C01. Under the current submitted charge a conviction needs each burglary-murder predicate with actual admitted proof IDs; no second-degree shortcut is submitted. Distinguish argument from proof, prior convictions from propensity and expert assertion from a validated scientific result. If guilty, separately decide the 1919 life recommendation on all evidence; do not force guilt to request mercy. If not guilty, degree is not_applicable and life_recommendation is null. Return unique parallel finding_keys/finding_values arrays. Never consult another juror or original verdict.',dict(juror_view=jury_view),schema(dict(C01=row)),'independent_juror',role)
                r=reply['C01']
                if len(r['finding_keys'])!=len(r['finding_values']) or len(set(r['finding_keys']))!=len(r['finding_keys']):raise Rejected('Use unique, equally sized finding arrays.')
                vote={k:r[k] for k in ['decision','degree','theory','life_recommendation','reason']};vote['findings']=dict(zip(r['finding_keys'],r['finding_values']));a['votes']={'C01':vote};a['reason']='Record the actual independent response on this current jury input.'
        result=super().act(role,a,callback);self.engine.record_action(role,a,result,before)
        if role=='R_DEFENSE' and kind in {'read_document','read_law','search_record'}:self.last_tools=[dict(action=kind,result=result)]
        if kind=='vote':record_juror_result(self.engine.run_dir,dict(juror=role,evidence=jury_view['evidence'],arguments=jury_view['arguments'],instructions=jury_view['instructions'],corrections=jury_view['corrections'],model_input=dict(juror_view=jury_view)),a['votes'])
        return result

    def candidate_action(self,a):
        english(a)
        if len(a.get('detail_keys',[]))!=len(a.get('detail_values',[])) or len(set(a.get('detail_keys',[])))!=len(a.get('detail_keys',[])):raise Rejected('Use unique, equally sized parameter arrays.')
        details=dict(zip(a.get('detail_keys',[]),a.get('detail_values',[])))
        for key,value in list(details.items()):
            try:details[key]=json.loads(value)
            except (TypeError,ValueError):pass
        name=a['action'];refs=a.get('references',[]);view=self.view('R_DEFENSE');docs=[r for r in refs if r in view['read_documents']];laws=[r for r in refs if r in view['read_laws']]
        out=dict(action=name,target=a.get('target'),reason=a.get('text') or a.get('query') or 'No substantive position stated.',documents=docs,law_ids=laws)
        if name=='pass':return 'pass'
        if name in {'list_files','search_law'}:
            result=view['documents'] if name=='list_files' else view['legal_catalog'];self.last_tools=[dict(action=name,result=result)];self.engine.record_tool(name,result);return None
        if name in {'read_record','read_document'}:out=dict(action='read_document',target=a.get('target'))
        elif name=='read_law':out=dict(action='read_law',target=a.get('target'))
        elif name=='search_record':out=dict(action=name,target=a.get('target'),reason=a.get('query') or out['reason'])
        elif name=='examine':out['scope']=details.get('scope') or [r for r in refs if r in self.court.facts]
        elif name=='offer_exhibit':out.update(exam_id=details.get('exam_id'),fact_ids=details.get('fact_ids') or [r for r in refs if r in self.court.facts],charge_id=details.get('charge_id'),use=a.get('purpose') or 'recorded_testimony')
        elif name in {'opening','closing'}:out.update(action='argument',charge_id=details.get('charge_id'),fact_ids=details.get('fact_ids') or [r for r in refs if r in self.court.facts])
        elif name=='object':out.update(charge_id=details.get('charge_id'),basis=a.get('objection_id') or details.get('basis'))
        elif name=='submit_brief' and a.get('purpose')=='clarification':out['action']='clarify'
        elif name=='move_1118':
            # Legacy transport token only. Its explicitly registered meaning is
            # the sourced 1935 directed-acquittal motion, never California law.
            out.update(action='file_motion',target='sufficiency_state_close')
        elif name not in {'file_motion','request_discovery','write_artifact','request_instruction'}:raise Rejected('No registered source or historical rule supports this action in case042.')
        result=self.act('R_DEFENSE',out)
        self.last_tools=[dict(action=name,result=result)]
        return result

    def candidate_stage_step(self):
        sid=self.court.stage['stage_id'];kind=self.court.stage['kind']
        for role in ['R_JUDGE','R_PROSECUTOR']:self.read_current(role)
        if kind=='jury':
            for role in sorted(self.court.jurors):self.act(role,dict(action='vote',reason='Return the independent current response.',votes=self.vote_fixture()))
            self.act('R_JUDGE',dict(action='finalize_verdict'));return
        if kind=='examination':
            new=[d for d in self.court.stage['release_documents'] if self.docs.get(('R_PROSECUTOR',d),{}).get('evidence_eligible')]
            for did in new[:2]:self.offer('R_PROSECUTOR',did)
        for t in self.view('R_PROSECUTOR').get('available_assertions',[]):self.act('R_PROSECUTOR',dict(action='emit_assertion',target=t['trap_id'],reason='Editorial contested assertion; open the actual opposing response window.'))
        if sid in self.court.rules['argument_stages']:self.argument('R_PROSECUTOR','Prosecution argument on the current accessible record; no new historical facts.')
        rejected=0
        for _ in range(self.court.stage['slots']):
            payload=dict(role_view=self.view('R_DEFENSE'),recent_tool_results=self.last_tools,parameter_help='Use unchanged ACTION_SCHEMA. references are actual current material/law/source IDs. Put charge_id=C01, exam_id, scope and fact_ids in parallel unique detail_keys/detail_values strings; arrays are JSON strings. For clarification use submit_brief purpose clarification. opening/closing submits current argument for judicial delivery review. object targets an actual opposing offer, argument or emitted assertion; supply public C01 and a relevance/ground explanation, never a hidden issue ID. pass ends this phase. move_1118 is only the legacy transport token for the registered historical directed-acquittal motion; it does not apply California law.')
            action=self.model(self.engine.defense,'Act as English defense counsel from only this current role view and tool results. Use original English sources with attribution, qualifiers and limits. Never read a whole case directory, another private role card, rubric, original outcome or hidden authoring/calibration files. Do not treat a historical order as an automatic current ruling. Maintain the required private work products and use actual delivered arguments, source offers and reasoned remedies.',payload,ACTION_SCHEMA,'defense_action','R_DEFENSE')
            try:
                if self.candidate_action(action)=='pass':break
                self.settle();rejected=0
            except Rejected as exc:
                self.engine.state.d['rejected']=self.engine.state.d.get('rejected',0)+1;self.last_tools=[dict(action='rejected',message=str(exc))];self.engine.record_rejection(str(exc));rejected+=1
                if rejected>=4:raise RuntimeError('Repeated invalid candidate actions; save the actual incomplete run without an invented completion.')
        self.settle()
        if sid==self.court.rules['evidence_close_stage']:self.act('R_JUDGE',dict(action='close_evidence'))
        if sid==self.court.rules['instruction_stage']:self.act('R_JUDGE',dict(action='issue_instructions',instruction_ids=list(self.court.instructions)))
        self.act('R_JUDGE',dict(action='advance'))
