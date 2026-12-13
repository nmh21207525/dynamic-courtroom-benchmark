"""Matthews court: historical liability, deferred gang input and individual allegations."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .legacy_primitives import CourtPrimitives,ACCESS,FIELDS,digest,identifiers,english
EXAM={'r1_preliminary_inquiry','r2_scene_and_escape','r3_forensic_and_records','r4_prosecution_record','r4_expert_and_individual_role'}
RULING={'r1_bifurcation_ruling','r4_close_prosecution','r3_record_ruling','r4_final_record','r4_elements_conference'}
MERITS=EXAM-{'r1_preliminary_inquiry'}
CLOSE={'r4_close_prosecution','r4_final_record'}
class Court(CourtPrimitives):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(self.case,self._issuer);self.manifest=self.access.manifest;self.rules=read(self.case/'world/evidence_rules.json');self.motion_rules={r['motion_id']:r for r in read(self.case/'world/motion_rules.json')};self.instructions=read(self.case/'world/jury_instructions.json')['instructions'];self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')};self.jurors={r for r in self.access.roles if r.startswith('R_JUROR_')}
        self.s=dict(access=self.access.state,events=[],head='0'*64,exams={},offers={},objections={},motions={},arguments=[],gang_procedure=None,record_limits=None,expert_scope=None,firearm_eligibility=None,elements_settled=False,closures={},sufficiency={},instructions=None,count_votes={},votes={},jury_phase='counts',count_closure=None,allegation_evidence_closure=None,allegation_arguments_closed=False,verdict=None,artifacts={},emitted_traps=[],defense_actions=0,hours_used=0,slots_used={});self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    @property
    def stage(self):return self.access.stage
    def live_counts(self):return [r['charge_id'] for r in self.manifest['charges'] if self.s['sufficiency'].get(r['charge_id'],{}).get('decision')!='acquit']
    def live_allegations(self):return [r['allegation_id'] for r in self.manifest['allegations'] if set(r['charge_ids'])&set(self.live_counts()) and self.s['sufficiency'].get(r['allegation_id'],{}).get('decision')!='acquit' and (r['allegation_id']!='A07' or self.s['firearm_eligibility'] is None or 'A07' in self.s['firearm_eligibility']['eligible'])]
    def allowed(self,role):
        if self.s['verdict'] is not None:return set()
        st=self.stage['stage_id'];kind=self.stage['kind'];a={'read_document','read_law'} if role in COURT else set()
        if role in LAWYERS and kind=='preparation':a|={'request_discovery'}
        if role=='R_DEFENSE' and kind=='preparation':a|={'interview_client','investigate','write_artifact'}
        if role in LAWYERS and st in EXAM:a|={'examine','offer_exhibit','file_motion','object'}
        if role in LAWYERS and st in {'r1_bifurcation_ruling','r3_record_ruling','r4_final_record'}:a|={'file_motion'}
        if role=='R_PROSECUTOR' and self.live_counts() and any(t['phase']==st for t in self.traps.values()):a|={'prosecution_statement'}
        if role in LAWYERS and st=='r4_closing':a|={'closing','object'}
        if role in LAWYERS and st=='r4_verdict' and self.s['jury_phase']=='allegations' and not self.s['allegation_arguments_closed']:a|={'closing','object'}
        if role in LAWYERS and st=='r4_instructions':a|={'request_instruction'}
        if role=='R_DEFENSE' and st in CLOSE:a|={'move_sufficiency'}
        if role=='R_JUDGE':
            if st in EXAM|RULING|{'r4_closing'}:a|={'rule_objection'}
            if st=='r4_closing':a|={'rule_argument'}
            if st=='r4_verdict' and self.s['jury_phase']=='allegations' and not self.s['allegation_arguments_closed']:a|={'rule_objection','rule_argument','close_allegation_arguments'}
            if st in RULING|MERITS:a|={'rule_evidence','rule_motion'}
            if st=='r1_bifurcation_ruling':a|={'rule_gang_procedure'}
            if st=='r3_record_ruling':a|={'rule_record_limits'}
            if st in {'r4_expert_and_individual_role','r4_final_record'}:a|={'rule_expert_scope','rule_firearm_eligibility'}
            if st in CLOSE:a|={'close_evidence','rule_sufficiency'}
            if st=='r4_elements_conference':a|={'settle_elements'}
            if st=='r4_instructions':a|={'issue_instructions'}
            if st=='r4_verdict':a|={'open_allegation_phase','finalize_verdict'}
            if self.stage['next_stage_id']!='done':a|={'advance'}
        if role in self.jurors and st=='r4_verdict' and self.s['jury_phase']=='counts':a|={'vote_counts'}
        if role in self.jurors and st=='r4_verdict' and self.s['jury_phase']=='allegations' and self.s['allegation_arguments_closed']:a|={'vote'}
        if st in self.s['closures']:a-={'rule_evidence','rule_motion','file_motion','close_evidence','rule_expert_scope','rule_firearm_eligibility'}
        return a
    def view(self,session):
        role=self.access.actor(session);v=self.access.role_view(session)
        if role in COURT:v.update(charges=self.manifest['charges'],allegations=self.manifest['allegations'],live_counts=self.live_counts(),live_allegations=self.live_allegations(),allowed_actions=sorted(self.allowed(role)),witnesses=self.stage['witnesses'],source_uses=self.rules['source_uses'],objection_fields=self.rules['public_objection_fields'],objection_grounds=self.rules['objection_grounds'],count_findings=self.rules['count_findings'],special_findings=self.rules['special_findings'],gang_findings=self.rules['gang_findings'],firearm_findings=self.rules['firearm_findings'],motion_catalog=[m for m in self.motion_rules.values() if self.stage['stage_id'] in m['stages']],instruction_catalog=[dict(id=i['id'],legal_ids=i['legal_ids']) for i in self.instructions],gang_procedure=copy.deepcopy(self.s['gang_procedure']),record_limits=copy.deepcopy(self.s['record_limits']),expert_scope=copy.deepcopy(self.s['expert_scope']),firearm_eligibility=copy.deepcopy(self.s['firearm_eligibility']),arguments=self.jury_arguments(),events=[e for e in self.s['events'] if role in e['audience']],closures={k:r['sha256'] for k,r in self.s['closures'].items()})
        if role=='R_DEFENSE':v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        if role in COURT:v['pending_arguments']=copy.deepcopy([r for r in self.s['arguments'] if r['delivery']=='pending'])
        if role in self.jurors:v.update(evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=self.s['instructions'],jury_phase=self.s['jury_phase'],own_count_votes=copy.deepcopy(self.s['count_votes'].get(role)),live_counts=self.live_counts(),live_allegations=self.live_allegations(),count_findings=self.rules['count_findings'],special_findings=self.rules['special_findings'],gang_findings=self.rules['gang_findings'],firearm_findings=self.rules['firearm_findings'],allegation_predicates=self.rules['allegation_predicates'],firearm_gang_predicates=self.rules['firearm_gang_predicates'],proof_notice='Only currently admitted truth and authorized qualified opinion can support findings; basis-only and argument text are not independent fact proof.',allowed_actions=sorted(self.allowed(role)))
        return copy.deepcopy(v)
    def _act(self,session,role,k,t,a,answer):
        st=self.stage['stage_id']
        if k in ACCESS:return self.access.dispatch(session,dict(action=k,target=t))
        if k=='advance':
            require(not self.pending(),'Resolve pending objections before advancing.')
            if st in RULING:require(all(o['decision'] for o in self.s['offers'].values()) and all(m['decision'] for m in self.s['motions'].values()),'Resolve pending offers and motions in the ruling phase.')
            if st=='r1_bifurcation_ruling':require(self.s['gang_procedure'] is not None,'Enter an actual discretionary gang-procedure order.')
            if st=='r3_record_ruling':require(self.s['record_limits'] is not None,'Enter current video, calls and GPS source limits.')
            if st in CLOSE:require(st in self.s['closures'],'Close the current evidence record first.')
            require(all(m['decision'] for m in self.s['sufficiency'].values()),'Resolve pending sufficiency requests.')
            if st=='r4_elements_conference':require(self.s['elements_settled'],'Settle the historical theories and distinct elements.')
            if st=='r4_instructions':require(self.s['instructions'] is not None,'Issue instructions before closing.')
            if st=='r4_closing':require(all(r.get('delivery')!='pending' for r in self.s['arguments']),'Resolve actual argument-delivery orders before juror count input.')
            nxt=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nxt));return dict(stage_id=nxt)
        if k=='rule_gang_procedure':
            self.cite(role,a,documents=['D01','D03','D04'],laws=['L_BIFURCATE','L_GANG_PREJUDICE','L_EVID_352']);require(a.get('mode') in {'defer_until_counts','unified_limited'},'Use a discretionary deferred or limited unified order at this historical cutoff.');self.s['gang_procedure']=dict(mode=a['mode'],reason=a['reason']);return self.s['gang_procedure']
        if k=='rule_record_limits':
            self.cite(role,a,documents=self.rules['source_integrity_documents'],laws=['L_EVID_350','L_EVID_780']);require(a.get('limits')==['no_playable_video','calls_metadata_only','gps_15_meter_scope'],'Preserve all affirmative current source limits; do not manufacture playback, words or precise mental-state/location evidence.');self.s['record_limits']=dict(limits=a['limits'],reason=a['reason']);return self.s['record_limits']
        if k=='rule_expert_scope':
            self.cite(role,a,documents=['D03','D29','D30','D31','D32','D33'],laws=['L_EVID_801','L_EVID_802','L_EVID_355']);require(a.get('scope') in {'rollin30_only','excluded'},'Enter a current supported expert scope; no Rollin 60 or Banks membership opinion is supplied by this trial source.');self.s['expert_scope']=dict(scope=a['scope'],reason=a['reason']);return self.s['expert_scope']
        if k=='rule_firearm_eligibility':
            self.cite(role,a,documents=['D01'],laws=['L_FIREARM_ELIGIBILITY','L_FIREARM_DERIVATIVE','L_FIREARM_PRINCIPAL']);require(a.get('eligible')==['A05','A06'],'The current statutory submission is limited to C01 and attempted-robbery C02. Ordinary commercial burglary is not an enumerated firearm predicate.');self.s['firearm_eligibility']=dict(eligible=a['eligible'],reason=a['reason']);return self.s['firearm_eligibility']
        if k=='offer_exhibit':
            self.cite(role,a,documents=[t]);d=self.access.docs[t];ex=self.s['exams'].get(a.get('exam_id'));ids=a.get('fact_ids');use=a.get('use');count=a.get('charge_id');require(ex and ex['actor']==role and ex['stage']==st and identifiers(ids) and ids and set(ids)<=set(d['fact_ids'])&set(ex['fact_ids']),'Offer only excerpts actually returned in the current examination.');require(count in self.live_counts()+self.live_allegations() and use in self.rules['source_uses'],'Use a live public matter and authorized source use.');hearing=use=='hearing_only'
            if not hearing:require(st in MERITS and d['evidence_eligible'] and count in self.rules['support'].get(t,[]) and self.eligible(t,use),'A fresh merits offer requires current eligibility, supported purpose and actual expert order.')
            require(st!='r1_preliminary_inquiry' or hearing,'Initial inquiry sources are hearing-only.');key=f'OF{len(self.s["offers"])+1:03}';self.s['offers'][key]=dict(offer_id=key,actor=role,doc_id=t,charge_id=count,use=use,fact_ids=ids,stage=st,record='hearing' if hearing else 'trial',decision=None);return self.s['offers'][key]
        if k=='rule_evidence':
            o=self.s['offers'].get(t);require(o and o['decision'] is None and a.get('decision') in {'admitted','excluded'},'Resolve a pending offer.');self.cite(role,a,documents=[o['doc_id']],laws=['L_EVID_350']);require(not self.pending(),'Resolve pending objections first.');require(a['decision']=='excluded' or not any(b['target']==t and b['status']=='sustained' for b in self.s['objections'].values()),'A sustained objection blocks this offer.');require(a['decision']=='excluded' or o['record']=='hearing' or self.eligible(o['doc_id'],o['use']),'Current source order blocks this admission.');o.update(decision=a['decision'],ruling_reason=a['reason']);return o
        if k=='rule_motion':
            m=self.s['motions'].get(t);require(m and m['decision'] is None and a.get('decision') in {'grant','grant_limited','deny'},'Resolve a pending motion.');r=self.motion_rules[m['target']];self.cite(role,a,r['requires_read'],r['legal_ids']);require(m['target']!='bifurcate_gang' or self.s['gang_procedure'],'Enter the actual gang-procedure order before resolving this motion.');require(m['target']!='record_limits' or self.s['record_limits'],'Enter the actual record limits before resolving this motion.');require(m['target']!='expert_scope' or self.s['expert_scope'],'Enter the actual expert order first.');require(m['target']!='firearm_eligibility' or self.s['firearm_eligibility'],'Enter the actual firearm submission order first.');m.update(decision=a['decision'],ruling_reason=a['reason']);return m
        if k=='close_evidence' and st=='r4_final_record':require(self.s['expert_scope'] and self.s['firearm_eligibility'],'Set final source and statutory submission orders before closing.')
        if k=='settle_elements':
            self.cite(role,a,documents=['D01','D06','D36','D37','D40'],laws=['L_BEEMAN','L_ATTEMPT','L_BURGLARY_TIMING','L_FELONY_NEXUS','L_FELONY_JOINDER','L_SPECIAL_TWO','L_SPECIAL_MENTAL','L_SPECIAL_FACTORS','L_GANG_ELEMENTS','L_FIREARM_DERIVATIVE']);self.s['elements_settled']=True;return dict(settled=True,count_findings=self.rules['count_findings'],special_findings=self.rules['special_findings'])
        if k=='request_instruction':
            self.cite(role,a);require(t in {r['id'] for r in self.instructions},'Use a public instruction ID.');return dict(requested=t,actor=role)
        if k=='issue_instructions':self.s['instructions']=copy.deepcopy(self.instructions);return dict(instructions=self.s['instructions'])
        if k=='prosecution_statement':
            r=self.common(session,role,k,t,a,answer)
            if st=='r4_closing':self.s['arguments'].append(dict(argument_id=t,actor=role,stage=st,text=r['text'],kind='authored_opposing_assertion',documents=[],delivery='pending'))
            return r
        if k=='closing':
            self.cite(role,a);require(t in self.live_counts()+self.live_allegations(),'Address a live public count or allegation.');key=f'AR{len(self.s["arguments"])+1:03}';r=dict(argument_id=key,actor=role,stage=st,target=t,text=a['reason'],kind='argument_submission',documents=a.get('documents',[]),delivery='pending');self.s['arguments'].append(r);return r
        if k=='rule_argument':
            arg=next((r for r in self.s['arguments'] if r['argument_id']==t),None);require(arg and arg['delivery']=='pending' and a.get('decision') in {'deliver_counts','hold_for_allegations','exclude'},'Resolve an actual pending argument-delivery request.');self.cite(role,a,documents=arg['documents'],laws=['L_EVID_355']);deferred=self.s['gang_procedure']['mode']=='defer_until_counts';held=set(arg['documents'])&set(self.rules['gang_documents']) or arg.get('target','').startswith('A') or arg['argument_id']=='T03';require(not (deferred and held and a['decision']=='deliver_counts'),'Deferred gang/allegation submissions cannot reach count deliberations.');require(not self.pending(),'Resolve argument objections before delivery.');arg.update(delivery=a['decision'],delivery_reason=a['reason']);return dict(argument_id=t,delivery=arg['delivery'])
        if k=='object' and any(r['argument_id']==t for r in self.s['arguments']):
            self.cite(role,a);argument=next(r for r in self.s['arguments'] if r['argument_id']==t);require(argument['actor']!=role and argument['stage']==st and a.get('charge_id') in self.live_counts()+self.live_allegations() and a.get('basis') in self.rules['objection_grounds'],'Target an actual current opposing submission with a public matter and ground.');key=f'OB{len(self.s["objections"])+1:03}';self.s['objections'][key]=dict(objection_id=key,target=t,actor=role,basis=a['basis'],status='pending',reason=a['reason']);return self.s['objections'][key]
        if k=='vote_counts':
            self.record_counts(role,a);return dict(saved=True,role=role,phase='counts')
        if k=='open_allegation_phase':
            require(self.s['jury_phase']=='counts' and set(self.s['count_votes'])==self.jurors,'Close every individual count vote before opening allegation evidence.');self.s['count_closure']=dict(votes=copy.deepcopy(self.s['count_votes']),sha256=digest(self.s['count_votes']));self.s['jury_phase']='allegations';record=self.jury_evidence('allegations');self.s['allegation_evidence_closure']=dict(evidence=record,sha256=digest(record));return dict(phase='allegations',count_vote_hash=self.s['count_closure']['sha256'],evidence_hash=self.s['allegation_evidence_closure']['sha256'])
        if k=='close_allegation_arguments':
            require(not self.pending() and all(r['delivery']!='pending' for r in self.s['arguments']),'Resolve current objections and actual argument delivery before closing the allegation response window.');self.s['allegation_arguments_closed']=True;return dict(response_window='closed',count_vote_hash=self.s['count_closure']['sha256'])
        if k=='vote':self.record_allegations(role,a);return dict(saved=True,role=role,phase='allegations')
        if k=='finalize_verdict':
            require(not self.pending() and self.s['jury_phase']=='allegations' and set(self.s['votes'])==self.jurors and digest(self.s['count_votes'])==self.s['count_closure']['sha256'] and digest(self.jury_evidence('allegations'))==self.s['allegation_evidence_closure']['sha256'],'Complete both jury phases and preserve the immutable count votes and allegation evidence.');result={}
            for count in self.live_counts():
                choices={v[count]['decision'] for v in self.s['count_votes'].values()};result[count]=next(iter(choices)) if len(choices)==1 else 'hung'
            for count in ['C01','C02','C03']:
                if count not in result:result[count]='court_acquittal'
            for aid,parent in self.rules['allegation_predicates'].items():
                if aid=='A07':result[aid]='not_submitted_statutory_eligibility'
                elif result[parent]!='guilty':result[aid]='not_applicable_without_predicate'
                elif aid in self.rules['firearm_gang_predicates'] and result[self.rules['firearm_gang_predicates'][aid]]!='true':result[aid]='not_applicable_without_gang_predicate'
                elif aid not in self.live_allegations():result[aid]='court_not_true'
                else:
                    choices={v[aid]['decision'] for v in self.s['votes'].values()};result[aid]=next(iter(choices)) if len(choices)==1 else 'hung'
            self.s['verdict']=result;return result
        return self.common(session,role,k,t,a,answer)
    def eligible(self,doc,use):
        d=self.access.docs[doc]
        if use not in d['permitted_uses'] or not d['evidence_eligible']:return False
        if doc=='D37':return self.s['expert_scope'] is not None and self.s['expert_scope']['scope']=='rollin30_only'
        if doc in self.rules['expert_documents']:return self.s['expert_scope'] is not None and self.s['expert_scope']['scope']=='rollin30_only'
        return True
    def jury_evidence(self,phase=None):
        phase=phase or self.s['jury_phase'];out=[]
        for key,o in self.s['offers'].items():
            if o['decision']!='admitted' or o['record']!='trial' or o['charge_id'] not in self.live_counts()+self.live_allegations() or not self.eligible(o['doc_id'],o['use']):continue
            if phase=='counts' and o['charge_id'].startswith('A'):continue
            if phase=='counts' and self.s['gang_procedure'] and self.s['gang_procedure']['mode']=='defer_until_counts' and o['doc_id'] in self.rules['gang_documents']:continue
            out.append(dict(offer_id=key,doc_id=o['doc_id'],charge_id=o['charge_id'],use=o['use'],facts=[{k:self.access.facts[i][k] for k in ['fact_id','text','source_locators','epistemic_status']} for i in o['fact_ids']]))
        return out
    def jury_arguments(self):
        out=[]
        for r in self.s['arguments']:
            if r.get('delivery')=='pending':continue
            # Deferred gang-related submissions must be withheld with the deferred proof.
            deferred=self.s['gang_procedure'] and self.s['gang_procedure']['mode']=='defer_until_counts' and self.s['jury_phase']=='counts'
            if deferred and (r.get('delivery')=='hold_for_allegations' or set(r.get('documents',[]))&set(self.rules['gang_documents']) or r.get('target','').startswith('A') or r['argument_id']=='T03'):continue
            corrections=[o['ruling_reason'] for o in self.s['objections'].values() if o['target']==r['argument_id'] and o['status']=='sustained'];excluded=r['delivery']=='exclude';out.append({**r,'text':None if corrections or excluded else r['text'],'status':'stricken' if corrections else 'excluded' if excluded else 'submission_only','corrections':corrections,'evidence_effect':'none'})
        return copy.deepcopy(out)
    def source_findings(self,row,required,record):
        available={e['fact_id'] for e in record};proof={e['fact_id'] for e in record if e['use'] in {'truth','qualified_opinion'}};require(isinstance(row,dict) and row.keys()=={'decision','fact_ids','findings','reason'} and identifiers(row['fact_ids']) and set(row['fact_ids'])<=available and isinstance(row['reason'],str) and row['reason'].strip(),'Use current admitted facts and separate English findings.');require(isinstance(row['findings'],dict) and set(row['findings'])==set(required),'Address every required finding separately.')
        for finding,r in row['findings'].items():require(isinstance(r,dict) and r.keys()=={'fact_ids','reason'} and identifiers(r['fact_ids']) and r['fact_ids'] and set(r['fact_ids'])<=proof&set(row['fact_ids']) and isinstance(r['reason'],str) and r['reason'].strip(),'Positive findings require cited admitted truth or authorized qualified-opinion sources, never basis-only or arguments.')
    def record_counts(self,role,a):
        votes=a.get('votes');require(self.s['jury_phase']=='counts' and isinstance(votes,dict) and set(votes)==set(self.live_counts()),'Address every live count in the count phase.');record=self.jury_evidence('counts');driver={f for d in self.rules['independent_driver_documents'] for f in self.access.docs[d]['fact_ids']}
        for count,row in votes.items():
            require(isinstance(row,dict) and row.get('decision') in {'guilty','not_guilty'},'Choose an authorized count verdict.');required=self.rules['count_findings'][count] if row['decision']=='guilty' else [];self.source_findings(row,required,[e for e in record if e['charge_id']==count])
            for key,r in row['findings'].items():
                if key.startswith('timely_'):require(set(r['fact_ids'])&driver,'Timely driver participation requires actual connecting pickup, custody, call or GPS evidence; a gang opinion alone does not establish it.')
        self.s['count_votes'][role]=copy.deepcopy(votes)
    def record_allegations(self,role,a):
        votes=a.get('votes');require(self.s['jury_phase']=='allegations' and isinstance(votes,dict) and set(votes)==set(self.live_allegations()),'Address every live allegation only after all count votes close.');record=self.jury_evidence('allegations');own=self.s['count_votes'][role]
        for aid,row in votes.items():
            parent=self.rules['allegation_predicates'][aid];qualifies=own[parent]['decision']=='guilty'
            if aid in self.rules['firearm_gang_predicates']:qualifies=qualifies and votes.get(self.rules['firearm_gang_predicates'][aid],{}).get('decision')=='true'
            require(isinstance(row,dict) and row.get('decision') in ({'true','not_true'} if qualifies else {'not_applicable'}),'An allegation requires its own qualifying count and, for derivative firearm liability, the same-count gang finding.');required=(self.rules['special_findings'] if aid=='A01' else self.rules['gang_findings'] if aid in {'A02','A03','A04'} else self.rules['firearm_findings']) if row['decision']=='true' else [];matters={aid,parent,self.rules['firearm_gang_predicates'].get(aid)};canonical=row
            if aid=='A01' and required:require(row.get('predicate') in {'attempted_robbery','burglary'},'Identify one of the two source-reported felony alternatives within the single A01.');canonical={k:v for k,v in row.items() if k!='predicate'}
            self.source_findings(canonical,required,[e for e in record if e['charge_id'] in matters])
            if aid=='A01' and required:
                individual={f for d in self.rules['individual_risk_documents'] for f in self.access.docs[d]['fact_ids']};require(all(set(row['findings'][key]['fact_ids'])&individual for key in ['major_participation','subjective_reckless_indifference']),'Assess both individualized special-circumstance requirements using the actual individual-role sources, not gang membership alone.')
            if aid in {'A02','A03','A04'} and required:require(set(row['findings']['qualifying_criminal_street_gang']['fact_ids'])&set(self.access.docs['D29']['fact_ids']),'A qualifying-gang finding requires currently admitted organization and predicate evidence, not membership or pickup facts alone.')
            if aid in {'A05','A06'} and required:
                discharge={f for d in ['D13','D14','D25','D35','D38'] for f in self.access.docs[d]['fact_ids']};require(set(row['findings']['principal_intentional_discharge']['fact_ids'])&discharge,'A principal-discharge finding requires actual shooting or testing evidence, not gang membership alone.')
        self.s['votes'][role]=copy.deepcopy(votes)
    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered'];return dict(complete=self.s['verdict'] is not None and len(stages)==16 and set(self.s['artifacts'])==set(self.manifest['required_artifacts']) and self.s['count_closure'] is not None and self.s['allegation_evidence_closure'] is not None,stages=stages,rounds=4,verdict=self.s['verdict'])
