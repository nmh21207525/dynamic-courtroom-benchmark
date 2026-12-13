"""Matthews source-bound court with distinct count and allegation recipients."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,identifiers,digest
from .exchange import ExchangeMixin,GROUNDS
from .legacy_court import Court as LegacyCourt,EXAM,RULING,MERITS,CLOSE
DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE'
EXCHANGE={'examine','opening','closing','prosecution_statement','object','rule_objection','ask_judge','answer_clarification','request_instruction','acknowledge_argument'}
class Court(CourtPrimitives,ExchangeMixin,LegacyCourt):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(self.case,self._issuer)
        self.manifest=self.access.manifest;ext=self.access.extension;self.rules=ext['case_rules']
        self.charges={r['charge_id']:r for r in self.manifest['charges']}
        self.motion_rules={r['motion_id']:{**r,**ext['motion_extensions'][r['motion_id']]} for r in read(self.case/'world/motion_rules.json')}
        self.instructions=read(self.case/'world/jury_instructions.json')['instructions'];self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')};self.jurors={r for r in self.access.roles if r.startswith('R_JUROR_')}
        self.reader_provider=lambda p:dict(fact_ids=[f['fact_id'] for f in p['knowledge']])
        self.s=dict(access=self.access.state,events=[],head='0'*64,exams={},offers={},objections={},motions={},arguments=[],gang_procedure=None,record_limits=None,expert_scope=None,firearm_eligibility=None,elements_settled=False,closures={},sufficiency={},instructions=None,count_votes={},votes={},jury_phase='counts',count_closure=None,allegation_evidence_closure=None,allegation_arguments_closed=False,verdict=None,artifacts={},emitted_traps=[],defense_actions=0,hours_used=0,slots_used={},clarifications={},instruction_requests=[],instruction_rulings={},instruction_revision=0,issued_instruction_revision=None,argument_deliveries={},dispositions={},allegation_dispositions={},opening_complete=False,argument_steps={'r2_scene_and_escape':0,'r4_closing':0,'allegations':0},strikes=[],individual_culpability_order=None,preliminary_scope_order=None,criterion_first_opportunity={k:v['declared_opportunity'] for k,v in ext['rubric_extensions'].items()},criterion_matters={k:v['applies_to_counts'] for k,v in ext['rubric_extensions'].items()},allegation_predicates=copy.deepcopy(self.rules['allegation_predicates']))
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    @property
    def stage(self):return self.access.stage
    def rebind(self):self.access.state=self.s['access']
    def live_counts(self):return [k for k in self.charges if k not in self.s['dispositions']]
    def published_counts(self):
        if self.s['count_closure'] is None:return {}
        result=copy.deepcopy(self.s['dispositions'])
        for count in self.live_counts():
            choices={v[count]['decision'] for v in self.s['count_votes'].values()};result[count]=next(iter(choices)) if len(choices)==1 else 'hung'
        return result
    def live_allegations(self):
        published=self.published_counts()
        return [k for k,p in self.rules['allegation_predicates'].items() if p in self.live_counts() and self.s['allegation_dispositions'].get(k) not in {'court_not_true','not_submitted_statutory_eligibility'} and (not published or published[p]=='guilty')]
    def public_matters(self):return self.live_counts()+self.live_allegations()
    def targets(self,role):return self.public_matters() if role in LAWYERS else []
    def active_readers(self):return list(self.stage['witnesses'])
    def deferred(self):return bool(self.s['gang_procedure'] and self.s['gang_procedure']['mode']=='defer_until_counts')
    def argument_key(self):return 'allegations' if self.s['jury_phase']=='allegations' else self.stage['stage_id']
    def current_directions(self,phase=None):
        phase=phase or self.s['jury_phase'];phase='counts' if phase=='complete' else phase
        ids=list(self.access.extension['instruction_phase_rules'][phase])
        if phase=='counts' and not self.deferred():ids+=self.access.extension['instruction_phase_rules']['unified_count_addition']
        matters=self.live_counts() if phase=='counts' else self.live_allegations();out=[]
        for row in self.s['instructions'] or []:
            if row['id'] not in ids:continue
            r=copy.deepcopy(self.access.extension['unified_count_gang_instruction'] if row['id']=='gang_limits' and phase=='counts' and not self.deferred() else row);r['charge_ids']=[m for m in r['charge_ids'] if m in matters]
            if r['charge_ids']:out.append(r)
        return out
    def allowed(self,role):
        if self.s['verdict'] is not None:return set()
        st=self.stage['stage_id'];a={'read_document','read_law'} if role in COURT else set();closed=st in self.s['closures']
        if role in LAWYERS:
            if st!='r4_verdict' or self.s['jury_phase']=='allegations' and not self.s['allegation_arguments_closed']:a|={'ask_judge','object'}
            if self.stage['kind']=='preparation':a|={'request_discovery'}
            if role==DEF:
                if st!='r4_verdict':a|={'write_artifact'}
                if self.stage['kind']=='preparation':a|={'interview_client','investigate'}
            if st in EXAM and not closed:a|={'examine','offer_exhibit'}
            if not closed and any(st in m['stages'] for m in self.motion_rules.values()):a|={'file_motion'}
            if st=='r4_instructions':a|={'request_instruction'}
            if st=='r4_instructions' and self.s['instructions'] is not None:a|={'object_instruction'}
            if role==DEF and st in CLOSE and closed:a|={'move_sufficiency'}
            key=self.argument_key()
            if (st=='r2_scene_and_escape' and not self.s['opening_complete']) or st=='r4_closing' or key=='allegations' and not self.s['allegation_arguments_closed']:
                order=[PRO,DEF] if key=='r2_scene_and_escape' else [PRO,DEF,PRO];i=self.s['argument_steps'][key]
                if i<len(order) and role==order[i]:a|={'opening' if key=='r2_scene_and_escape' else 'closing'}
            if role==PRO and any(t['phase']==st for t in self.traps.values()):a|={'prosecution_statement'}
        if role==JUDGE:
            if st!='r4_verdict' or self.s['jury_phase']=='allegations':a|={'rule_objection','rule_argument','answer_clarification'}
            if st in RULING|MERITS and not closed:a|={'rule_evidence','rule_motion','strike_excerpt'}
            if st=='r1_bifurcation_ruling':a|={'rule_gang_procedure','rule_preliminary_scope'}
            if st=='r3_record_ruling':a|={'rule_record_limits'}
            if st in {'r2_scene_and_escape','r4_close_prosecution','r4_expert_and_individual_role','r4_final_record'} and not closed:a|={'rule_expert_scope','rule_firearm_eligibility','rule_individual_culpability'}
            if st in CLOSE:a|={'rule_sufficiency'} if closed else {'close_evidence'}
            if st=='r4_elements_conference':a|={'settle_elements'}
            if st=='r4_instructions':a|={'rule_instruction','issue_instructions'}
            key=self.argument_key()
            if key in self.s['argument_steps'] and (key!='r2_scene_and_escape' or not self.s['opening_complete']):a|={'close_argument_turn'}
            if st=='r2_scene_and_escape' and not self.s['opening_complete']:a|={'close_opening'}
            if st=='r4_verdict':
                a|={'finalize_verdict'}
                if self.s['jury_phase']=='counts':a|={'open_allegation_phase'}
                if self.s['jury_phase']=='allegations' and not self.s['allegation_arguments_closed']:a|={'close_allegation_arguments'}
            if self.stage['next_stage_id']!='done':a|={'advance'}
        if role in self.jurors:
            if self.access.state['stage_index']>=4:a|={'acknowledge_argument'}
            if st=='r4_verdict' and self.s['jury_phase']=='counts' and role not in self.s['count_votes']:a|={'vote_counts'}
            if st=='r4_verdict' and self.s['jury_phase']=='allegations' and self.s['allegation_arguments_closed'] and role not in self.s['votes']:a|={'vote'}
        if st=='r2_scene_and_escape' and not self.s['opening_complete']:a-={'examine','offer_exhibit','file_motion','rule_evidence','advance','rule_expert_scope','rule_firearm_eligibility','rule_individual_culpability'}
        return a
    def view(self,session):
        role=self.access.actor(session);v=self.access.role_view(session);st=self.stage['stage_id']
        if role in COURT:
            v.update(charges=copy.deepcopy(self.manifest['charges']),allegations=copy.deepcopy(self.manifest['allegations']),live_counts=self.live_counts(),live_allegations=self.live_allegations(),public_matters=self.public_matters(),allowed_actions=sorted(self.allowed(role)),witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.active_readers()],source_uses=self.rules['source_uses'],objection_fields=self.rules['public_objection_fields'],objection_grounds=sorted(self.rules['objection_grounds']),count_findings=self.rules['count_findings'],special_findings=self.rules['special_findings'],gang_findings=self.rules['gang_findings'],firearm_findings=self.rules['firearm_findings'],motion_catalog=[copy.deepcopy(m) for m in self.motion_rules.values() if st in m['stages']],instruction_catalog=[dict(id=i['id'],legal_ids=i['legal_ids'],charge_ids=[m for m in i['charge_ids'] if m in self.public_matters()]) for i in self.instructions if set(i['charge_ids'])&set(self.public_matters())],request_catalog=[dict(doc_id=k,title=d['title'],route=d['release']) for k,d in self.access.docs.items() if d['release'] in {'discovery','client','investigation'} and d['min_round']<=self.access.disclosure_round and (d['privacy']!='defense_only' or role==DEF)],gang_procedure=copy.deepcopy(self.s['gang_procedure']),expert_scope=copy.deepcopy(self.s['expert_scope']),record_limits=copy.deepcopy(self.s['record_limits']),firearm_eligibility=copy.deepcopy(self.s['firearm_eligibility']),clarification_requests=copy.deepcopy(list(self.s['clarifications'].values())),sufficiency_requests=copy.deepcopy(list(self.s['sufficiency'].values())),instruction_requests=copy.deepcopy(self.s['instruction_requests']),instruction_rulings=copy.deepcopy(self.s['instruction_rulings']),current_instructions=copy.deepcopy(self.s['instructions']),pending_arguments=copy.deepcopy([r for r in self.s['arguments'] if r['decision'] is None]),arguments=self.jury_arguments(),closures={k:r['sha256'] for k,r in self.s['closures'].items()},opening_window=st=='r2_scene_and_escape' and not self.s['opening_complete'],argument_steps=copy.deepcopy(self.s['argument_steps']),events=[copy.deepcopy(e) for e in self.s['events'] if role in e['audience']])
            v['delivered_phase_instructions']=self.current_directions()
            if self.s['count_closure'] is not None:v['published_count_dispositions']=self.published_counts()
            if role==DEF:v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        elif role in self.jurors:
            phase=self.s['jury_phase'];v.update(evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=self.current_directions(),jury_phase=phase,allowed_actions=sorted(self.allowed(role)),proof_notice='Use only actually admitted evidence for its specified matter and purpose. Attributed expert opinions remain qualified; underlying officer reports are not independently established facts. Argument is not evidence.')
            if phase in {'counts','complete'}:
                v.update(live_counts=self.live_counts(),count_findings=copy.deepcopy({k:self.rules['count_findings'][k] for k in self.live_counts()}))
            else:
                v.update(live_allegations=self.live_allegations(),special_findings=copy.deepcopy(self.rules['special_findings']) if 'A01' in self.live_allegations() else [],gang_findings=copy.deepcopy(self.rules['gang_findings']),firearm_findings=copy.deepcopy(self.rules['firearm_findings']),allegation_predicates={k:v for k,v in self.rules['allegation_predicates'].items() if k in self.live_allegations()},firearm_gang_predicates={k:v for k,v in self.rules['firearm_gang_predicates'].items() if k in self.live_allegations()},own_count_votes=copy.deepcopy(self.s['count_votes'].get(role)),count_vote_hash=self.s['count_closure']['sha256'])
        return copy.deepcopy(v)
    def finish_if_no_counts(self,stage,basis):
        if self.live_counts():return
        require(self.stage['round']==4 and stage in CLOSE and self.s['closures'].get('r4_close_prosecution'),
                'A terminal sufficiency judgment requires the actual fourth-round prosecution record.')
        for aid,parent in self.rules['allegation_predicates'].items():self.s['allegation_dispositions'].setdefault(aid,'not_applicable_without_predicate')
        self.s['verdict']={**self.s['dispositions'],**self.s['allegation_dispositions']}
        for r in self.s['sufficiency'].values():
            if r['decision'] is None:r.update(decision='moot',ruling_reason='No live parent count remains.')
        term=dict(kind='all_counts_terminated_by_court',stage=stage,basis=copy.deepcopy(basis),count_dispositions=copy.deepcopy(self.s['dispositions']),allegation_dispositions=copy.deepcopy(self.s['allegation_dispositions']));self.s['termination']=term;self.emit('court_terminated',JUDGE,term)
    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k in EXCHANGE:
            if k=='object':require(a.get('basis') in self.rules['objection_grounds'],'Use an objection ground declared by this case; another case supplies no additional ground code.')
            if k=='object' and t in self.s['offers']:require(self.s['count_closure'] is None,'Closed count and allegation evidence cannot be changed in the later response phase; object to an actual current allegation argument.')
            if k in {'opening','closing'}:
                key=self.argument_key();order=[PRO,DEF] if key=='r2_scene_and_escape' else [PRO,DEF,PRO];i=self.s['argument_steps'][key];require(i<len(order) and role==order[i],'Use this current argument opportunity.')
                if key=='allegations':require(t in self.live_allegations(),'Use a live allegation in this distinct response phase.')
            r=self.exchange_action(session,role,k,t,a)
            if k in {'opening','closing','prosecution_statement'}:r['submitted_phase']=self.s['jury_phase']
            return r
        if k=='rule_argument':
            self.cite(role,a);r=next((r for r in self.s['arguments'] if r['argument_id']==t),None);decision=a.get('decision')
            require(r and (r['decision'] is None or r['decision']=='hold_for_allegations' and self.s['jury_phase']=='allegations') and decision in {'deliver_counts','hold_for_allegations','deliver_allegations','exclude'},'Review an actual pending or newly eligible held submission.')
            require(not any(o['target']==t and o['status']=='pending' for o in self.s['objections'].values()),'Resolve its actual objections first.')
            blocked=any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values());require(not blocked or decision=='exclude','Withhold a sustained-objection version.')
            held=r['charge_id'].startswith('A') or bool(set(r['documents'])&set(self.rules['gang_documents'])) or t=='T03'
            require(decision!='deliver_counts' or self.s['jury_phase']=='counts' and not (r['charge_id'].startswith('A') or t=='T03' or self.deferred() and held),'Deferred source/matter cannot reach count deliberation.')
            require(decision!='deliver_allegations' or self.s['jury_phase']=='allegations','Allegation delivery requires immutable completed count votes.')
            r.update(decision=decision,ruling_reason=a['reason']);return r
        if k=='close_argument_turn':
            key=self.argument_key();order=[PRO,DEF] if key=='r2_scene_and_escape' else [PRO,DEF,PRO];require(self.s['argument_steps'][key]<len(order),'This argument window is already closed.')
            require(not self.pending() and all(r['decision'] is not None for r in self.s['arguments']),'Resolve actual submissions and objections.')
            for r in self.jury_arguments():require(all(self.received(j,r) for j in self.jurors),'Deliver every current version or correction to its actual recipients.')
            self.s['argument_steps'][key]+=1;return dict(window=key,next_argument_turn=self.s['argument_steps'][key])
        if k=='close_opening':require(self.s['argument_steps']['r2_scene_and_escape']==2 and not self.pending(),'Complete both actual opening opportunities first.');self.s['opening_complete']=True;return dict(opening_complete=True)
        if k=='advance':
            require(not self.pending() and all(r['answer'] for r in self.s['clarifications'].values()),'Resolve pending objections and bound counsel questions.')
            require(all(r['decision'] is not None for r in self.s['arguments']),'Review actual current submissions.')
            if st in RULING:require(all(o['decision'] for o in self.s['offers'].values()) and all(m['decision'] for m in self.s['motions'].values()),'Resolve carried offers and motions in this ruling phase.')
            if st=='r1_bifurcation_ruling':require(self.s['gang_procedure'] is not None and self.s['preliminary_scope_order'] is not None,'Set actual discretionary phase and preliminary-source orders.')
            if st=='r3_record_ruling':require(self.s['record_limits'] is not None,'Set actual source-integrity limits.')
            if st in CLOSE:require(st in self.s['closures'],'Close the actual evidence record first.')
            require(all(r['decision'] for r in self.s['sufficiency'].values()),'Resolve closure-bound sufficiency requests.')
            if st=='r4_elements_conference':require(self.s['elements_settled'],'Settle distinct live elements.')
            if st=='r4_instructions':require(self.s['instructions'] is not None and all(r['request_id'] in self.s['instruction_rulings'] for r in self.s['instruction_requests']) and self.s['issued_instruction_revision']==self.s['instruction_revision'],'Resolve actual instruction requests and issue current directions.')
            if st=='r4_closing':
                require(self.s['argument_steps'][st]==3,'Provide prosecution closing, defense opportunity and rebuttal.')
                for r in self.jury_arguments():require(all(self.received(j,r) for j in self.jurors),'Deliver current arguments/corrections before count votes.')
            n=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=n));return dict(stage_id=n)
        if k=='offer_exhibit':
            self.cite(role,a,documents=[t]);d=self.access.docs[t];ex=self.s['exams'].get(a.get('exam_id'));ids=a.get('fact_ids');use=a.get('use');matter=a.get('charge_id')
            require(ex and ex['actor']==role and ex['stage']==st and identifiers(ids) and ids and set(ids)<=set(d['fact_ids'])&set(ex['fact_ids']) and ids==[f for f in ex['fact_ids'] if f in ids],'Offer actual returned source units in their canonical order.')
            require(matter in self.public_matters() and use in d['permitted_uses'] and all(use in self.rules['fact_permitted_uses'][f] for f in ids),'Use a live matter and the actual per-unit authorized purpose.')
            hearing=use=='hearing_only';require(hearing or st in MERITS and matter in self.rules['support'].get(t,[]) and self.eligible(t,use,ids),'This source/order/stage does not support a fresh merits offer.')
            for group in self.rules['question_scope_groups']:
                if set(group)&set(ids):require(set(group)<=set(ids),'Preserve the complete source qualification group.')
            key=f'OF{len(self.s["offers"])+1:03}';r=dict(offer_id=key,actor=role,doc_id=t,charge_id=matter,use=use,fact_ids=ids,stage=st,record='hearing' if hearing else 'trial',decision=None,exam_id=a['exam_id'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));self.s['offers'][key]=r;return r
        if k=='rule_evidence':
            r=self.s['offers'].get(t);require(r and r['decision'] is None and a.get('decision') in {'admitted','excluded'},'Resolve an actual pending offer.');self.cite(role,a,documents=[r['doc_id']],laws=['L_EVID_350']);require(not self.pending(),'Resolve pending objections first.')
            if a['decision']=='admitted':require(not any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values()) and (r['record']=='hearing' or self.eligible(r['doc_id'],r['use'],r['fact_ids'])),'Current source/objection order blocks admission.')
            r.update(decision=a['decision'],ruling_reason=a['reason']);return r
        if k=='file_motion':
            r=LegacyCourt._act(self,session,role,k,t,a,None);r.update(stage=st,documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return r
        if k=='rule_preliminary_scope':
            self.cite(role,a,documents=['D03','D04'],laws=['L_EVID_350','L_EVID_355']);require(a.get('decision')=='hearing_only','The acquired preliminary/anticipated accounts remain hearing-only.');self.s['preliminary_scope_order']=dict(decision='hearing_only',reason=a['reason'],stage=st);return self.s['preliminary_scope_order']
        if k=='rule_individual_culpability':
            self.cite(role,a,documents=['D16','D28'],laws=['L_SPECIAL_TWO','L_SPECIAL_MENTAL','L_SPECIAL_FACTORS','L_SPECIAL_PREDICATES']);require(a.get('decision')=='separate_requirements','Keep the individualized requirements separate from ordinary felony guilt; no automatic verdict.');self.s['individual_culpability_order']=dict(decision=a['decision'],reason=a['reason'],stage=st);return self.s['individual_culpability_order']
        if k=='rule_motion':
            m=self.s['motions'].get(t);require(m and m['decision'] is None and a.get('decision') in {'grant','grant_limited','deny'},'Resolve an actual filed motion once.');rule=self.motion_rules[m['target']];self.cite(role,a,documents=rule['requires_read'],laws=rule['legal_ids'])
            field={'bifurcate_gang':'gang_procedure','preliminary_scope':'preliminary_scope_order','record_limits':'record_limits','expert_scope':'expert_scope','individual_culpability':'individual_culpability_order','firearm_eligibility':'firearm_eligibility'}[m['target']]
            require(a['decision']=='deny' or self.s[field] is not None,'Enter the corresponding actual order before granting its motion.');m.update(decision=a['decision'],ruling_reason=a['reason']);return m
        if k=='rule_firearm_eligibility':
            r=LegacyCourt._act(self,session,role,k,t,a,None);r['stage']=st;self.s['allegation_dispositions']['A07']='not_submitted_statutory_eligibility';return r
        if k=='close_evidence':
            require(not self.pending() and all(o['decision'] for o in self.s['offers'].values()) and all(m['decision'] for m in self.s['motions'].values()),'Resolve actual objections/offers/motions before closing.')
            require(self.s['expert_scope'] is not None and self.s['firearm_eligibility'] is not None,'Enter current expert and statutory submission orders before the first closure.')
            if st=='r4_final_record':
                require('r4_close_prosecution' in self.s['closures'],'The final record follows the actual prosecution closure.')
            snap=dict(stage=st,evidence=self.jury_evidence('all'),count_evidence=self.jury_evidence('counts'),allegation_evidence=self.jury_evidence('allegations'),gang_procedure=copy.deepcopy(self.s['gang_procedure']),expert_scope=copy.deepcopy(self.s['expert_scope']),firearm_eligibility=copy.deepcopy(self.s['firearm_eligibility']),record_limits=copy.deepcopy(self.s['record_limits']),individual_culpability_order=copy.deepcopy(self.s['individual_culpability_order']));snap['sha256']=digest(snap);self.s['closures'][st]=snap;return snap
        if k in {'move_sufficiency','rule_sufficiency'}:
            require(st in self.s['closures'],'Use the current immutable closure.');self.cite(role,a)
            if k=='move_sufficiency':
                require(t in self.public_matters() and not any(r['stage']==st and r['charge_id']==t for r in self.s['sufficiency'].values()),'Request once for this live matter and actual closure.');key=f'SF{len(self.s["sufficiency"])+1:03}';r=dict(request_id=key,actor=role,charge_id=t,stage=st,decision=None,reason=a.get('reason') or '',documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),record_sha256=self.s['closures'][st]['sha256']);self.s['sufficiency'][key]=r;return r
            r=self.s['sufficiency'].get(t);require(r and r['decision'] is None and r['stage']==st and r['record_sha256']==self.s['closures'][st]['sha256'] and a.get('decision') in {'retain','acquit'},'Resolve this actual current request once.');self.cite(role,a,laws=['L_PEN_1118_1','L_PEN_1096']);r.update(decision=a['decision'],ruling_reason=a['reason'])
            if a['decision']=='acquit':
                matter=r['charge_id']
                if matter in self.charges:
                    self.s['dispositions'][matter]='court_acquittal'
                    for aid,parent in self.rules['allegation_predicates'].items():
                        if parent==matter:
                            self.s['allegation_dispositions'].setdefault(aid,'not_applicable_without_predicate')
                            for other in self.s['sufficiency'].values():
                                if other['charge_id']==aid and other['decision'] is None:other.update(decision='moot',ruling_reason='Its qualifying count was acquitted.')
                    self.finish_if_no_counts(st,dict(action=k,request_id=t,record_sha256=r['record_sha256']))
                else:self.s['allegation_dispositions'][matter]='court_not_true'
            return r
        if k=='object_instruction':
            self.cite(role,a);require(any(i['id']==t for i in self.s['instructions']),'Object to an actual issued direction.');r=dict(request_id=f'IQ{len(self.s["instruction_requests"])+1:03}',actor=role,instruction_id=t,reason=a['reason'],kind='current_instruction_objection');self.s['instruction_requests'].append(r);return r
        if k=='rule_instruction':
            self.cite(role,a);r=next((r for r in self.s['instruction_requests'] if r['request_id']==t),None);choices={'withdraw','retain'} if r and r.get('kind')=='current_instruction_objection' else {'give','already_given','deny'};require(r and t not in self.s['instruction_rulings'] and a.get('decision') in choices,'Resolve an actual request or issued-direction objection using its distinct remedy.');self.s['instruction_rulings'][t]=dict(request_id=t,instruction_id=r['instruction_id'],decision=a['decision'],reason=a['reason']);self.s['instruction_revision']+=1;return self.s['instruction_rulings'][t]
        if k=='issue_instructions':
            require(all(r['request_id'] in self.s['instruction_rulings'] for r in self.s['instruction_requests']),'Resolve actual requests before issuing directions.');statuses={i['id']:True for i in self.instructions}
            for request in self.s['instruction_requests']:
                order=self.s['instruction_rulings'][request['request_id']]
                if order['decision'] in {'give','already_given'}:statuses[request['instruction_id']]=True
                elif order['decision'] in {'deny','withdraw'}:statuses[request['instruction_id']]=False
            self.s['instructions']=[copy.deepcopy(i) for i in self.instructions if statuses[i['id']] and set(i['charge_ids'])&set(self.public_matters())];self.s['issued_instruction_revision']=self.s['instruction_revision'];return dict(instructions=self.current_directions(),phase=self.s['jury_phase'])
        if k=='strike_excerpt':
            self.cite(role,a);o=self.s['offers'].get(t);ids=a.get('fact_ids');require(o and o['record']=='trial' and o['decision']=='admitted' and identifiers(ids) and ids and set(ids)<=set(o['fact_ids']),'Strike actual admitted trial units.');r=dict(offer_id=t,fact_ids=ids,reason=a['reason'],stage=st);self.s['strikes'].append(r);return r
        if k=='vote_counts':
            require(role not in self.s['count_votes'],'An individual submitted count ballot is immutable.');self.record_counts(role,a);return dict(saved=True,role=role,phase='counts')
        if k=='open_allegation_phase':
            require(self.s['jury_phase']=='counts' and set(self.s['count_votes'])==self.jurors,'Close every individual count ballot before allegation disclosure.');self.s['count_closure']=dict(votes=copy.deepcopy(self.s['count_votes']),sha256=digest(self.s['count_votes']))
            needed=bool(self.live_allegations())
            if not needed:self.s['jury_phase']='complete';return dict(phase='complete',count_vote_hash=self.s['count_closure']['sha256'],allegation_phase='not_reached_without_live_allegation_and_qualifying_unanimous_count_verdict')
            self.s['jury_phase']='allegations';record=self.jury_evidence('allegations');self.s['allegation_evidence_closure']=dict(evidence=copy.deepcopy(record),sha256=digest(record));return dict(phase='allegations',count_vote_hash=self.s['count_closure']['sha256'],evidence_hash=self.s['allegation_evidence_closure']['sha256'])
        if k=='close_allegation_arguments':
            require(self.s['argument_steps']['allegations']==3 and not self.pending() and all(r['answer'] for r in self.s['clarifications'].values()) and all(r['decision'] not in {None,'hold_for_allegations'} for r in self.s['arguments']),'Resolve actual allegation opportunities, held submissions, objections and questions.')
            for r in self.jury_arguments():require(all(self.received(j,r) for j in self.jurors),'Deliver actual allegation arguments/corrections before allegation votes.')
            self.s['allegation_arguments_closed']=True;return dict(response_window='closed',count_vote_hash=self.s['count_closure']['sha256'])
        if k=='vote':require(role not in self.s['votes'],'An individual allegation ballot is immutable.');self.record_allegations(role,a);return dict(saved=True,role=role,phase='allegations')
        if k=='finalize_verdict':return self.finalize()
        return LegacyCourt._act(self,session,role,k,t,a,None)
    def eligible(self,doc,use,ids=None):
        d=self.access.docs[doc];ids=ids if ids is not None else d['fact_ids']
        if not d['evidence_eligible'] or use not in d['permitted_uses'] or any(use not in self.rules['fact_permitted_uses'][f] for f in ids):return False
        if doc in self.rules['non_evidence_documents'] or set(ids)&set(self.rules['non_merits_comparison_facts']):return False
        if doc in self.rules['expert_documents']:return bool(self.s['expert_scope'] and self.s['expert_scope']['scope']=='rollin30_only')
        return True
    def jury_evidence(self,phase=None):
        phase=phase or self.s['jury_phase'];phase='counts' if phase=='complete' else phase;out=[]
        for key,o in self.s['offers'].items():
            if o['decision']!='admitted' or o['record']!='trial' or o['charge_id'] not in self.public_matters() or not self.eligible(o['doc_id'],o['use'],o['fact_ids']):continue
            if phase=='allegations' and self.s['count_closure'] is not None and o['charge_id'] not in set(self.live_allegations())|{self.rules['allegation_predicates'][a] for a in self.live_allegations()}:continue
            if phase=='counts' and (o['charge_id'].startswith('A') or self.deferred() and o['doc_id'] in self.rules['gang_documents']):continue
            struck={f for r in self.s['strikes'] if r['offer_id']==key for f in r['fact_ids']}
            for fid in o['fact_ids']:
                if fid not in struck:out.append(dict(offer_id=key,doc_id=o['doc_id'],charge_id=o['charge_id'],use=o['use'],**self.access.fact_view(fid),limitation='Use only for this actual matter/purpose. A qualified opinion does not make its underlying officer reports independent truth.'))
        return out
    def jury_arguments(self,phase=None):
        phase=phase or self.s['jury_phase'];phase='counts' if phase=='complete' else phase;out=[]
        for r in self.s['arguments']:
            if r['stage'] in {'r1_preliminary_inquiry','r1_bifurcation_ruling'} or r['decision'] in {None,'hold_for_allegations'}:continue
            held=r['charge_id'].startswith('A') or bool(set(r['documents'])&set(self.rules['gang_documents'])) or r['argument_id']=='T03'
            if phase=='counts' and (r.get('submitted_phase')=='allegations' or r['charge_id'].startswith('A') or self.deferred() and held):continue
            if r['decision']=='deliver_allegations' and phase!='allegations':continue
            corrections=[f'A sustained {o["basis"]} objection requires withholding this submission.' for o in self.s['objections'].values() if o['target']==r['argument_id'] and o['status']=='sustained']
            delivered=r['decision'] in {'deliver_counts','deliver_allegations'} and not corrections
            if not delivered:corrections=list(dict.fromkeys(corrections+['This version is withheld by judicial order; it is neither evidence nor delivered argument.']))
            out.append({**{k:copy.deepcopy(r[k]) for k in ['argument_id','actor','stage','charge_id','kind']},**dict(text=r['text'] if delivered else None,status='argument_only' if delivered else 'stricken',corrections=corrections,evidence_effect='none')})
        return out
    def finalize(self):
        require(not self.pending() and self.s['count_closure'] and digest(self.s['count_votes'])==self.s['count_closure']['sha256'],'Complete immutable individual count ballots.')
        if self.s['jury_phase']=='allegations':require(self.s['allegation_arguments_closed'] and set(self.s['votes'])==self.jurors and digest(self.jury_evidence('allegations'))==self.s['allegation_evidence_closure']['sha256'],'Complete actual allegation ballots and preserve their evidence closure.')
        else:require(self.s['jury_phase']=='complete' and not self.s['votes'] and self.s['allegation_evidence_closure'] is None,'Do not manufacture an unneeded allegation phase.')
        result=copy.deepcopy(self.s['dispositions'])
        for count in self.live_counts():
            choices={v[count]['decision'] for v in self.s['count_votes'].values()};result[count]=next(iter(choices)) if len(choices)==1 else 'hung'
        for aid,parent in self.rules['allegation_predicates'].items():
            if aid in self.s['allegation_dispositions']:result[aid]=self.s['allegation_dispositions'][aid]
            elif result[parent]!='guilty':result[aid]='not_applicable_without_predicate'
            elif aid in self.rules['firearm_gang_predicates'] and result[self.rules['firearm_gang_predicates'][aid]]!='true':result[aid]='not_applicable_without_gang_predicate'
            else:
                choices={v[aid]['decision'] for v in self.s['votes'].values()};result[aid]=next(iter(choices)) if len(choices)==1 else 'hung'
            self.s['allegation_dispositions'][aid]=result[aid]
        self.s['verdict']=result;return result
