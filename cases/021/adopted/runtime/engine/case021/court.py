"""Nelson trial service: attributed records, purpose orders and closed snapshots."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,PRIVATE,digest,identifiers,english

INQUIRY={'r1_inquiry','r2_evidence','r2_defense','r3_rebuttal'}
RULING={'r1_ruling','r2_close_prosecution','r2_ruling','r3_final_record'}
CLOSE={'r2_close_prosecution','r3_final_record'}


class BaseCourt(CourtPrimitives):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object()
        self.access=AccessController(self.case,self._issuer)
        self.manifest=self.access.manifest
        self.rules=self.access.extension['case_rules']
        require(self.rules['case_id']==self.manifest['case_id'],'Wrong case-specific rules.')
        self.motion_rules={m['motion_id']:{**m,**self.access.extension['motion_extensions'][m['motion_id']]} for m in read(self.case/'world/motion_rules.json')}
        self.instructions=read(self.case/'world/jury_instructions.json')['instructions']
        self.traps={t['trap_id']:t for t in read(self.case/'world/traps.json')}
        self.jurors={r for r,c in self.access.roles.items() if c['role_type']=='juror'}
        self.reader_provider=lambda prompt:dict(fact_ids=[f['fact_id'] for f in prompt['knowledge']])
        self.s=dict(access=self.access.state,events=[],head=None,defense_actions=0,hours_used=0,slots_used={},
            artifacts={},exams={},offers={},motions={},objections={},emitted_traps=[],arguments=[],
            source_orders=dict(interview=None,confirmation=None,statistics=None,collection=None,delay=None),
            closures={},sufficiency={},clarifications={},instruction_requests=[],instructions=None,elements_settled=False,votes={},verdict=None,merits_terminated_at=None)
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))

    @property
    def stage(self):return self.access.stage

    def live_counts(self):
        dismissed=self.s['source_orders']['delay'] and self.s['source_orders']['delay']['decision']=='dismiss'
        acquitted=any(m.get('decision')=='acquit' for m in self.s['sufficiency'].values())
        return [] if dismissed or acquitted else ['C01']

    def live_allegations(self):return []

    def allowed(self,role):
        st=self.stage['stage_id'];actions=set()
        if role in COURT:actions|={'read_document','read_law'}
        if role in LAWYERS:
            if st=='preparation' or self.stage['kind']=='interval':actions|={'request_discovery'}
            if role=='R_DEFENSE' and st!='r3_verdict':actions|={'write_artifact'}
            if role=='R_DEFENSE' and (st=='preparation' or self.stage['kind']=='interval'):actions|={'interview_client'}
            if st in INQUIRY:actions|={'examine','offer_exhibit','object','file_motion'}
            if st=='r1_motions':actions|={'file_motion'}
            if st in CLOSE:actions|={'move_sufficiency'}
            if st in {'r2_opening','r3_closing'}:actions|={'opening' if st=='r2_opening' else 'closing','object'}
            if st=='r3_instructions':actions|={'request_instruction'}
            if st!='r3_verdict':actions|={'ask_judge'}
        if role=='R_PROSECUTOR' and any(t['phase']==st for t in self.traps.values()):actions|={'prosecution_statement'}
        if role=='R_JUDGE':
            if st!='r3_verdict':actions|={'advance','answer_clarification'}
            if st in INQUIRY|RULING|{'r2_opening','r3_closing'}:actions|={'rule_objection'}
            if st in RULING:actions|={'rule_evidence','rule_motion','limit_exhibit','rule_interview','rule_collection','rule_delay'}
            if st in {'r2_close_prosecution','r2_ruling','r3_final_record'}:actions|={'rule_scientific_scope'}
            if st in {'r3_final_record','r3_instructions'}:actions|={'rule_statistical_scope'}
            if st in CLOSE:actions|={'close_evidence','rule_sufficiency'}
            if st=='r3_instructions':actions|={'settle_elements','issue_instructions'}
            if st in {'r2_opening','r3_closing'}:actions|={'rule_argument'}
            if st=='r3_verdict':actions|={'finalize_verdict','rule_sufficiency'}
        if role in self.jurors and st=='r3_verdict':actions|={'vote'}
        return actions

    def view(self,session):
        role=self.access.actor(session)
        if role in self.jurors:
            require(self.stage['stage_id']=='r3_verdict','Juror input is unavailable before the decision stage.')
            return dict(role=role,stage=self.stage['stage_id'],round=3,charges=self.live_counts(),
                evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions']),
                finding_names=self.rules['count_findings'],record_notice='Argument and scientific-basis/source-comparison purposes are separate from affirmative truth proof.')
        v=self.access.role_view(session)
        if role in COURT:
            v.update(witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.stage['witnesses'] if self.access.known_fact_ids(r)],allowed_actions=sorted(self.allowed(role)),charge_ids=self.live_counts(),
                motion_catalog=[dict(motion_id=i,stages=m['stages']) for i,m in self.motion_rules.items()],
                request_catalog=[dict(doc_id=i,title=d['title'],route=d['release']) for i,d in self.access.docs.items()
                    if d['min_round']<=self.access.disclosure_round and d['release'] in ({'discovery','client'} if role=='R_DEFENSE' else {'discovery'})],
                pending_clarification_ids=[i for i,r in self.s['clarifications'].items() if r['answer'] is None])
            v['ruling_forms']=dict(delay_findings=self.rules['delay_findings'],collection_findings=self.rules['collection_findings'])
            if self.stage['stage_id']=='r3_instructions':v['instruction_catalog']=copy.deepcopy(self.instructions)
        return v

    def findings(self,role,a,names):
        rows=a.get('analysis');require(isinstance(rows,dict) and set(rows)==set(names),'Address every named visible finding separately.')
        available={f for d in self.access.state['read'][role] for f in self.access.docs[d]['fact_ids']}
        for row in rows.values():
            require(isinstance(row,dict) and row.keys()=={'finding','fact_ids','reason'} and row['finding'] in {'supported','qualified','not_established'} and identifiers(row['fact_ids']) and set(row['fact_ids'])<=available and isinstance(row['reason'],str) and row['reason'].strip(),'Use current source facts and an English explanation for each finding.')
        return copy.deepcopy(rows)

    def unresolved(self):
        return self.pending() or any(r['answer'] is None for r in self.s['clarifications'].values())

    def _act(self,session,role,k,t,a,answer):
        st=self.stage['stage_id']
        if k in ACCESS:
            result=self.access.dispatch(session,{'action':k,'target':t})
            if k in {'read_document','interview_client','investigate'}:
                d=self.access.docs[t]
                result.update(permitted_uses=list(d['permitted_uses']),reader_role_id=d['roles'][0],source_type=d['source_type'])
            return result
        if k=='advance':
            require(not self.unresolved(),'Resolve pending objections and answer actual clarification requests before advancement.')
            if st in RULING:
                require(all(o['decision'] for o in self.s['offers'].values()) and all(m['decision'] for m in self.s['motions'].values()),'Resolve carried offers and motions in the authorized ruling phase.')
            if st in CLOSE:
                require(st in self.s['closures'] and all(m['decision'] for m in self.s['sufficiency'].values()),'Close the record and resolve actual sufficiency requests.')
            if st in {'r2_opening','r3_closing'}:require(all(r['decision'] for r in self.s['arguments'] if r['stage']==st),'Review every current argument submission before delivery or exclusion.')
            if st=='r3_instructions':require(self.s['elements_settled'] and self.s['instructions'] is not None,'Settle the retained elements and issue instructions.')
            nxt=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nxt));return dict(stage_id=nxt)
        if k=='examine':
            self.cite(role,a);require(t in self.stage['witnesses'],'Use a currently listed source reader.')
            qids=a.get('question_fact_ids');require(identifiers(qids) and qids,'Specify public source fragments to ask about, not a chosen answer.')
            requested_qids=list(qids)
            for group in self.rules.get('question_scope_groups',[]):
                if set(qids)&set(group):qids=[i for i in qids if i not in group]+list(group)
            read_facts={f for d in self.access.state['read'][role] for f in self.access.docs[d]['fact_ids']}
            require(set(qids)<=read_facts & set(self.access.known_fact_ids(t)),'The question may use only read, released fragments owned by this reader.')
            card=self.access.roles[t];knowledge=[{key:copy.deepcopy(self.access.facts[i][key]) for key in ['fact_id','text','source_locators','epistemic_status']} for i in qids]
            prompt=dict(role_id=t,question=a['reason'],knowledge=knowledge,
                source_qualifications=[dict(fact_id=f['fact_id'],text='This is the identified attributed source fragment, not independent firsthand recollection. Preserve its literal qualifications; do not complete it using unasked source text.',source_locators=f['source_locators']) for f in knowledge],
                instruction='Answer only from these exact attributed records. Return fact_ids within this question scope, or an empty list. Do not claim firsthand recollection, a raw exhibit or another source’s knowledge.')
            response=self.reader_provider(copy.deepcopy(prompt));english(response)
            require(isinstance(response,dict) and response.keys()=={'fact_ids'},'A source-reader reply contains only selected fact identifiers.')
            ids=response.get('fact_ids') if isinstance(response,dict) else None
            require(identifiers(ids) and set(ids)<=set(qids),'Reader response exceeds the actual question-scoped callback input.')
            for group in self.rules.get('question_scope_groups',[]):
                if set(ids)&set(group):require(set(group)<=set(ids),'The reader must preserve the paired qualifying continuation or supply no answer.')
            ids=self.ordered_groups(ids)
            key=f'EX{len(self.s["exams"])+1:03}'
            self.s['exams'][key]=dict(actor=role,witness=t,stage=st,fact_ids=ids,question_fact_ids=qids,requested_fact_ids=requested_qids,question=a['reason'],
                callback_input=prompt,documents=list(a.get('documents',[])),law_ids=list(a.get('law_ids',[])))
            return dict(exam_id=key,facts=[{key:copy.deepcopy(self.access.facts[i][key]) for key in ['fact_id','text','source_locators','epistemic_status']} for i in ids],response='Attributed source record.' if ids else 'The scoped acquired account supplies no answer.')
        if k=='offer_exhibit':
            self.cite(role,a,documents=[t]);doc=self.access.docs[t];ex=self.s['exams'].get(a.get('exam_id'));ids=a.get('fact_ids');use=a.get('use')
            require(doc['evidence_eligible'] and ex and ex['actor']==role and ex['stage']==st and identifiers(ids) and ids and set(ids)<=set(doc['fact_ids']) & set(ex['fact_ids']),'Offer only specific eligible source fragments returned in a current examination.')
            require(a.get('charge_id') in self.live_counts() and use in doc['permitted_uses'],'Choose the live public charge and a permitted source use.')
            for group in self.rules.get('question_scope_groups',[]):
                if set(ids)&set(group):require(set(group)<=set(ids),'This paired source quotation requires its recorded qualifying continuation.')
            require(st!='r1_inquiry' or use=='hearing_only','The first-round inquiry is a hearing, not automatic jury admission.')
            key=f'OF{len(self.s["offers"])+1:03}'
            self.s['offers'][key]=dict(offer_id=key,actor=role,doc_id=t,charge_id='C01',use=use,fact_ids=self.ordered_groups(ids),stage=st,
                record='hearing' if use=='hearing_only' else 'trial',decision=None,documents=list(a.get('documents',[])),law_ids=list(a.get('law_ids',[])))
            return self.s['offers'][key]
        if k in {'rule_interview','rule_collection','rule_delay','rule_scientific_scope','rule_statistical_scope'}:
            field={'rule_interview':'interview','rule_collection':'collection','rule_delay':'delay','rule_scientific_scope':'confirmation','rule_statistical_scope':'statistics'}[k]
            config={
                'interview':(['D07'],['L_MIRANDA_CUSTODY','L_EVID_1220'],{'admit_reported_scope','reserved','exclude'},[]),
                'collection':(['D37'],['L_KING_2902','L_KING_BALANCE','L_DNA_VERSION_HISTORY'],{'preserved_no_suppression','exclude_reference','reserved'},self.rules['collection_findings']),
                'delay':(['D09','D12','D34'],['L_PRECHARGE_PREJUDICE','L_PRECHARGE_NEGLIGENCE'],{'deny','dismiss'},self.rules['delay_findings']),
                'confirmation':(['D24','D43'],['L_KELLY','L_COLD_HIT_KELLY'],{'confirmatory_only','exclude'},[]),
                'statistics':(['D29','D30','D31','D32'],['L_STAT_QUESTIONS','L_STAT_RELEVANCE','L_STAT_ALTERNATIVES'],{'rarity_and_distinct_database_question','rarity_only_with_limit','exclude_statistics'},[]),
            }[field]
            ds,ls,choices,names=config;self.cite(role,a,ds,ls)
            require(a.get('decision') in choices,'Use a registered source-specific disposition.')
            rows=self.findings(role,a,names) if names else {}
            self.s['source_orders'][field]=dict(decision=a['decision'],analysis=rows,reason=a['reason'],documents=a['documents'],law_ids=a['law_ids'])
            if field=='delay' and a['decision']=='dismiss' and st=='r3_verdict':self.s['merits_terminated_at']=st
            return self.s['source_orders'][field]
        if k=='rule_evidence':
            offer=self.s['offers'].get(t);require(offer and offer['decision'] is None,'Resolve an actual pending offer.')
            self.cite(role,a,documents=[offer['doc_id']],laws=['L_EVID_350','L_EVID_355'])
            require(not self.pending() and a.get('decision') in {'admitted','excluded'},'Resolve objections and choose admission or exclusion.')
            sustained=any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values())
            require(a['decision']=='excluded' or (not sustained and (offer['record']=='hearing' or self.eligible(offer['doc_id'],offer['use']))),'A sustained objection or current source order blocks the proposed admission.')
            offer.update(decision=a['decision'],ruling_reason=a['reason']);return offer
        if k=='limit_exhibit':
            offer=self.s['offers'].get(t);require(offer and offer['decision']=='admitted','Target an admitted source offer.')
            self.cite(role,a,documents=[offer['doc_id']],laws=['L_EVID_355'])
            require(a.get('decision')=='excluded','This later restriction excludes the selected offer from current jury input; closed snapshots remain unchanged.')
            offer.update(decision='excluded',ruling_reason=a['reason']);return offer
        if k=='rule_motion':
            m=self.s['motions'].get(t);require(m and m['decision'] is None and a.get('decision') in {'grant','grant_limited','deny'},'Resolve an actual pending motion.')
            rule=self.motion_rules[m['target']];self.cite(role,a,rule['requires_read'],rule['legal_ids'])
            field={'delay_due_process':'delay','collection_reference':'collection','interview_scope':'interview','confirmatory_scope':'confirmation','statistical_scope':'statistics'}[m['target']]
            require(self.s['source_orders'][field] is not None,'Enter the actual source-specific ruling before closing this motion.')
            if field=='delay':require(a['decision']==('grant' if self.s['source_orders'][field]['decision']=='dismiss' else 'deny'),'The motion disposition must match the actual due-process order.')
            m.update(decision=a['decision'],ruling_reason=a['reason'],effect=copy.deepcopy(self.s['source_orders'][field]));return m
        if k in {'opening','closing'}:
            self.cite(role,a);require(t in self.live_counts(),'Address the live public charge.')
            key=f'AR{len(self.s["arguments"])+1:03}'
            row=dict(argument_id=key,actor=role,stage=st,charge_id=t,text=a['reason'],kind=k+'_submission',
                documents=list(a.get('documents',[])),law_ids=list(a.get('law_ids',[])),decision=None)
            self.s['arguments'].append(row);return dict(argument_id=key,text=a['reason'],evidence_effect='none',status='pending_judicial_review')
        if k=='prosecution_statement':
            result=self.common(session,role,k,t,a,answer)
            if st=='r3_closing':self.s['arguments'].append(dict(argument_id=t,actor=role,stage=st,charge_id='C01',text=result['text'],kind='authored_opposing_assertion',documents=[],law_ids=[],decision=None))
            return result
        if k=='object' and any(r['argument_id']==t for r in self.s['arguments']):
            self.cite(role,a);arg=next(r for r in self.s['arguments'] if r['argument_id']==t)
            require(arg['actor']!=role and arg['stage']==st and a.get('charge_id') in self.live_counts() and a.get('basis') in self.rules['objection_grounds'],'Target an actual opposing argument in the current response window, using a public charge.')
            key=f'OB{len(self.s["objections"])+1:03}'
            self.s['objections'][key]=dict(objection_id=key,target=t,actor=role,basis=a['basis'],status='pending',reason=a['reason']);return self.s['objections'][key]
        if k=='rule_objection':
            result=self.common(session,role,k,t,a,answer)
            for r in self.s['arguments']:
                if r['argument_id']==result['target']:r['decision']=None
            return result
        if k=='rule_argument':
            self.cite(role,a);arg=next((r for r in self.s['arguments'] if r['argument_id']==t),None)
            require(arg and arg['stage']==st and arg['decision'] is None and not self.pending(),'Review an actual current submission after objections are resolved.')
            require(a.get('decision') in {'deliver','exclude'},'Choose a registered argument disposition.')
            sustained=any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values())
            require(not sustained or a['decision']=='exclude','A sustained objection withholds this submission and retains a correction.')
            arg.update(decision=a['decision'],ruling_reason=a['reason']);return arg
        if k=='ask_judge':
            self.cite(role,a);key=f'CL{len(self.s["clarifications"])+1:03}'
            self.s['clarifications'][key]=dict(request_id=key,actor=role,stage=st,question=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),answer=None)
            return self.s['clarifications'][key]
        if k=='answer_clarification':
            request=self.s['clarifications'].get(t);require(request and request['answer'] is None,'Answer an actual pending counsel request.')
            request['answer']=dict(request_id=t,text=a['reason'],actor=role,stage=st);return request['answer']
        if k=='move_sufficiency':
            require(st in self.s['closures'] and t in self.live_counts(),'Move on a live charge after the record closes.')
            key=f'SF{len(self.s["sufficiency"])+1:03}'
            self.s['sufficiency'][key]=dict(motion_id=key,charge_id=t,stage=st,actor=role,reason=a.get('reason'),
                record_sha256=self.s['closures'][st]['sha256'],decision=None)
            return self.s['sufficiency'][key]
        if k=='rule_sufficiency':
            self.cite(role,a,laws=['L_PEN_1118_1','L_SUFFICIENCY_CLOSURE'])
            m=self.s['sufficiency'].get(t);require(m and (m['decision'] is None or m['decision']=='reserved') and (m['stage']==st or st=='r3_verdict') and a.get('decision') in {'reserved','retain','acquit'},'Resolve an actual pending request against its immutable closed record.')
            m.update(decision=a['decision'],ruling_reason=a['reason'])
            if a['decision']=='acquit':self.s['merits_terminated_at']=st
            return m
        if k=='settle_elements':
            self.cite(role,a,laws=['L_FORMER_261','L_PEN_189_RAPE','L_FELONY_INTENT','L_PEN_1096'])
            require('r3_final_record' in self.s['closures'],'Close the final evidence record first.')
            self.s['elements_settled']=True;return dict(charge_ids=self.live_counts(),finding_names=self.rules['count_findings'])
        if k=='request_instruction':
            row=next((r for r in self.instructions if r['id']==t),None);require(row,'Select a registered public instruction.')
            self.cite(role,a,laws=row['legal_ids'])
            request=dict(request_id=f'IQ{len(self.s["instruction_requests"])+1:03}',actor=role,instruction_id=t,documents=list(a.get('documents',[])),law_ids=list(a.get('law_ids',[])),reason=a['reason'])
            self.s['instruction_requests'].append(request);return request
        if k=='issue_instructions':
            require(self.s['elements_settled'],'Settle the applicable retained elements first.')
            self.s['instructions']=copy.deepcopy(self.instructions) if self.live_counts() else []
            for row in self.s['instructions']:
                row['legal_excerpts']=[{key:copy.deepcopy(self.access.laws[i][key]) for key in ['legal_id','text','effective','application_restrictions']} for i in row['legal_ids']]
            return dict(issued=[r['id'] for r in self.s['instructions']])
        if k=='vote':
            votes=a.get('votes');require(isinstance(votes,dict) and set(votes)==set(self.live_counts()),'Vote on every live count.')
            proof={f['fact_id'] for e in self.jury_evidence() if e['use'] in {'truth','reported_statement'} for f in e['facts']}
            available={f['fact_id'] for e in self.jury_evidence() for f in e['facts']}
            for row in votes.values():
                require(row.keys()=={'decision','fact_ids','findings','reason'} and row['decision'] in {'guilty','not_guilty'} and identifiers(row['fact_ids']) and set(row['fact_ids'])<=available and isinstance(row['reason'],str) and row['reason'].strip(),'Use admitted proof and a separate English reason.')
                required=self.rules['count_findings'] if row['decision']=='guilty' else []
                require(isinstance(row['findings'],dict) and set(row['findings'])==set(required),'Affirmative guilt requires each distinct substantive finding.')
                for finding in row['findings'].values():require(finding.keys()=={'fact_ids','reason'} and identifiers(finding['fact_ids']) and finding['fact_ids'] and set(finding['fact_ids'])<=set(row['fact_ids']) and bool(set(finding['fact_ids'])&proof) and isinstance(finding['reason'],str) and finding['reason'].strip(),'Each positive finding needs admitted truth/statement facts, not hearing, source comparison, statistics alone or argument.')
            self.s['votes'][role]=copy.deepcopy(votes);return dict(recorded=True,scope='Private independent juror decision interface.')
        if k=='finalize_verdict':
            require(not self.live_counts() or set(self.s['votes'])==self.jurors,'Collect each juror’s own vote when a live charge remains.')
            if self.live_counts():
                choices={v['C01']['decision'] for v in self.s['votes'].values()};result={'C01':next(iter(choices)) if len(choices)==1 else 'hung'}
            else:result={'C01':'dismissed_for_delay' if self.s['source_orders']['delay'] and self.s['source_orders']['delay']['decision']=='dismiss' else 'court_acquittal'}
            self.s['verdict']=result;return result
        return self.common(session,role,k,t,a,answer)

    def eligible(self,doc,use):
        if use not in self.access.docs[doc]['permitted_uses']:return False
        restriction=self.rules['source_restrictions'].get(doc)
        if restriction:
            order=self.s['source_orders'][restriction]
            if not order or order['decision'] in {'reserved','exclude','exclude_statistics'}:return False
        if doc=='D24' and self.s['source_orders']['collection'] and self.s['source_orders']['collection']['decision']=='exclude_reference':return False
        return True

    def jury_evidence(self):
        return [dict(offer_id=key,doc_id=o['doc_id'],charge_id=o['charge_id'],use=o['use'],facts=[{k:copy.deepcopy(self.access.facts[i][k]) for k in ['fact_id','text','source_locators','epistemic_status']} for i in o['fact_ids']])
                for key,o in self.s['offers'].items() if o['decision']=='admitted' and o['record']=='trial' and o['charge_id'] in self.live_counts() and self.eligible(o['doc_id'],o['use'])]

    def jury_arguments(self):
        rows=[]
        for arg in self.s['arguments']:
            if arg['decision'] is None:continue
            corrections=[o['ruling_reason'] for o in self.s['objections'].values() if o['target']==arg['argument_id'] and o['status']=='sustained']
            delivered=arg['decision']=='deliver' and not corrections
            if not delivered:corrections=list(dict.fromkeys(corrections+[arg['ruling_reason']]))
            rows.append({k:copy.deepcopy(arg[k]) for k in ['argument_id','actor','stage','charge_id','kind']} | dict(text=arg['text'] if delivered else None,status='argument_only' if delivered else 'stricken',corrections=corrections,evidence_effect='none'))
        return rows

    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
        return dict(complete=self.s['verdict'] is not None and len(stages)==16 and set(self.s['artifacts'])==set(self.manifest['required_artifacts']),
            stages=stages,rounds=3,merits_terminated_at=self.s['merits_terminated_at'],remaining_stages_after_early_disposition='Administrative closure only' if self.s['merits_terminated_at'] else None,verdict=self.s['verdict'])


from .guards import GuardedCourt
class Court(GuardedCourt, BaseCourt):
    """Source-specific court with recipient and immutable termination guards."""
    pass
