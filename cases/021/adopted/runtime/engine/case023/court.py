"""Source-record court with separate party calendars and actual evidentiary effects."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,identifiers,digest,english
from .timing import TimingController,MOTION_STAGE,REVIEW_STAGE

INQUIRY={'r1_calendar_inquiry','r2_1382','r2_examination','r3_impeachment'}
RULING={'r1_day60_ruling','r2_timing_ruling','r2_1118','r3_1118'}
CLOSE={'r2_1118','r3_1118'}
GROUNDS={'foundation','hearsay','confrontation','relevance','speculation','leading','beyond_scope','misstates_record','misstates_law','character','comment_on_silence'}
PARTIES={'R_DEFENSE':'Sutton','R_CODEFENDANT_COUNSEL':'Willie Jackson'}
COUNT_NAMES={'C01':['identity','completed_transfer_for_price','substance_identity','knowledge','participation'],
 'C02':['identity','control','knowledge','substance_identity','usable_quantity','intent_to_sell'],
 'J01':['identity','completed_transfer_for_price','substance_identity','knowledge','participation']}

class BaseCourt(CourtPrimitives):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(self.case,self._issuer)
        self.manifest=self.access.manifest;self.rules=self.access.extension['case_rules'];self.timing=TimingController(self.access)
        self.charges={r['charge_id']:{**r,'party':self.rules['count_parties'][r['charge_id']]} for r in self.manifest['charges']}
        self.motion_rules={m['motion_id']:m for m in read(self.case/'world/motion_rules.json')}
        self.instructions=read(self.case/'world/jury_instructions.json')['instructions'];self.traps={t['trap_id']:t for t in read(self.case/'world/traps.json')}
        self.jurors={r for r in self.access.roles if r.startswith('R_JUROR_')}
        self.reader_provider=lambda p:dict(fact_ids=[f['fact_id'] for f in p['knowledge']])
        self.s=dict(access=self.access.state,timing=self.timing.state,events=[],head=None,defense_actions=0,hours_used=0,slots_used={},
            artifacts={},exams={},offers={},motions={},objections={},emitted_traps=[],arguments=[],closures={},sufficiency={},
            source_orders={},clarifications={},instruction_requests=[],instructions=None,elements_settled=False,argument_deliveries={},votes={},verdict=None)
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    def rebind(self):
        self.access.state=self.s['access'];self.timing.state=self.s['timing']
    @property
    def stage(self):return self.access.stage
    def live_counts(self):
        disposed=self.timing.dispositions(self.charges.values())
        return [k for k in self.charges if k not in disposed and not any(r['charge_id']==k and r['decision']=='acquit' for r in self.s['sufficiency'].values())]
    def targets(self,role):
        return self.live_counts() if role=='R_PROSECUTOR' else [k for k in self.live_counts() if self.charges[k]['party']==PARTIES.get(role)]
    def active_readers(self):return [r for r in self.stage['witnesses'] if self.access.known_fact_ids(r)]
    def allowed(self,role):
        if self.s['verdict'] is not None:return set()
        st=self.stage['stage_id'];actions=set()
        if role in COURT:actions|={'read_document','read_law'}
        if role in LAWYERS:
            if self.stage['kind']=='preparation':
                actions|={'request_discovery'}
                if role=='R_DEFENSE':actions|={'interview_client','investigate'}
            if role=='R_DEFENSE' and st!='r3_verdict':actions|={'write_artifact'}
            if st!='r3_verdict':actions|={'ask_judge'}
            if st in INQUIRY:actions|={'examine'}
            if st in {'r2_examination','r3_impeachment'} and self.targets(role):actions|={'offer_exhibit','object','file_motion'}
            if st in CLOSE and st in self.s['closures'] and self.targets(role) and role!='R_PROSECUTOR':actions|={'move_sufficiency'}
            if st in {'r2_opening','r3_closing'} and self.targets(role):actions|={'opening' if st=='r2_opening' else 'closing','object'}
            if st=='r3_instructions' and self.targets(role):actions|={'request_instruction'}
            for kind,stages in MOTION_STAGE.items():
                if st in stages and ((kind=='move_joinder_continuance' and role=='R_PROSECUTOR') or (kind!='move_joinder_continuance' and role in PARTIES)):actions.add(kind)
        if role=='R_PROSECUTOR' and any(t['phase']==st for t in self.traps.values()) and self.live_counts():actions|={'prosecution_statement'}
        if role=='R_JUDGE':
            if st!='r3_verdict':actions|={'advance','answer_clarification'}
            if st in REVIEW_STAGE:actions|={'close_calendar','order_timing'}
            if st in INQUIRY|RULING|{'r2_opening','r3_closing'}:actions|={'rule_objection','rule_argument'}
            if st in RULING:actions|={'rule_evidence','rule_motion','limit_exhibit'}
            if st in CLOSE:actions|={'close_evidence','rule_sufficiency'}
            if st=='r3_instructions':actions|={'settle_elements','issue_instructions'}
            if st=='r3_verdict':actions|={'rule_sufficiency','finalize_verdict'}
        if role in self.jurors and st=='r3_verdict':actions|={'vote'}
        if role in self.jurors and self.access.state['stage_index']>=next(i for i,r in enumerate(self.access.stages) if r['stage_id']=='r2_opening'):actions|={'acknowledge_argument'}
        return actions
    def view(self,session):
        role=self.access.actor(session);st=self.stage['stage_id']
        if role in self.jurors:
            require(self.access.state['stage_index']>=next(i for i,r in enumerate(self.access.stages) if r['stage_id']=='r2_opening'),'Juror input is unavailable before trial opening.')
            return dict(role=role,stage=st,round=self.stage['round'],charges=[copy.deepcopy(self.charges[k]) for k in self.live_counts()],
                evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions']),
                finding_names={k:COUNT_NAMES[k] for k in self.live_counts()},same_event_notice=self.rules['same_event_notice'])
        v=self.access.role_view(session)
        if role in COURT:
            known=set(self.access.state['read'][role]);visible={d['doc_id'] for d in v['documents']}
            catalog=[dict(motion_id=k,title=m['title'],legal_ids=m['legal_ids']) for k,m in self.motion_rules.items() if set(m['requires_read'])<=known and (k!='prior_scope' or bool({'D23','D24'}&visible))]
            v.update(allowed_actions=sorted(self.allowed(role)),charge_ids=self.live_counts(),represented_charge_ids=self.targets(role) if role in LAWYERS else self.live_counts(),
                witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.active_readers()],motion_catalog=catalog,
                request_catalog=[dict(doc_id=k,title=d['title'],route=d['release']) for k,d in self.access.docs.items() if d['min_round']<=self.access.disclosure_round and set(d['requires_read'])<=known and d['release'] in ({'discovery','client','investigation'} if role=='R_DEFENSE' else {'discovery'})],
                offers=copy.deepcopy(self.s['offers']),motions=copy.deepcopy(self.s['motions']),objections=copy.deepcopy(self.s['objections']),arguments=copy.deepcopy(self.s['arguments']),
                closures=copy.deepcopy(self.s['closures']),sufficiency=copy.deepcopy(self.s['sufficiency']),
                pending_clarification_ids=[k for k,r in self.s['clarifications'].items() if r['answer'] is None],
                calendar_orders=copy.deepcopy(self.s['timing']['orders']),
                calendar_motions=copy.deepcopy(self.s['timing']['motions']),
                public_parties=['Sutton','Willie Jackson'],same_event_notice=self.rules['same_event_notice'])
            if st=='r3_instructions':v['instruction_catalog']=copy.deepcopy(self.instructions)
            if role=='R_DEFENSE':v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        return v
    def unresolved(self):return self.pending() or any(r['answer'] is None for r in self.s['clarifications'].values())
    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k in ACCESS:return self.access.dispatch(session,{'action':k,'target':t})
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Select a required private work product.');self.cite(role,a,private=True)
            self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(saved=t)
        if k in MOTION_STAGE:
            self.cite(role,a);return self.timing.file(session,k,t,a.get('documents',[]),a.get('reason',''))
        if k=='close_calendar':return self.timing.close_calendar(session)
        if k=='order_timing':
            self.cite(role,a,laws=['L_PEN_1382']);return self.timing.order(session,t,a.get('decision'),a.get('basis'),a.get('documents',[]),a['reason'],a.get('alternatives'))
        if k=='advance':
            require(not self.unresolved(),'Resolve pending objections and actual clarification requests before advancing.')
            require(self.timing.resolved(st),'Complete independent timing orders for both parties.')
            if st in RULING:require(all(r['decision'] for r in self.s['offers'].values()) and all(r['decision'] for r in self.s['motions'].values()),'Resolve carried offers and motions in this ruling phase.')
            require(not any(r['decision'] is None for r in self.s['arguments']),'Review pending submitted arguments, including a reopened earlier version, before advancing.')
            for entry in self.jury_arguments():require(all(self.received(r,entry) for r in self.jurors),'Deliver actual argument/correction inputs before advancing.')
            if st in CLOSE:require(st in self.s['closures'] and all(r['decision'] is not None for r in self.s['sufficiency'].values()),'Close the record and decide or reserve actual applications.')
            if st=='r3_instructions':require(self.s['elements_settled'] and self.s['instructions'] is not None,'Settle the separate elements and issue directions.')
            nxt=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nxt));return dict(stage_id=nxt)
        if k=='examine':
            self.cite(role,a);q=a.get('question_fact_ids');require(t in self.active_readers() and identifiers(q),'Select a current reader and public source fragments, or an empty selection for an unrecorded question.')
            requested=list(q)
            for group in self.rules['question_scope_groups']:
                if set(q)&set(group):q=[f for f in q if f not in group]+list(group)
            known={f for d in self.access.state['read'][role] for f in self.access.docs[d]['fact_ids']}
            require(set(q)<=known&set(self.access.known_fact_ids(t)),'Question uses an unread, unreleased or foreign fragment.')
            prompt=dict(role_id=t,question=a['reason'],knowledge=[self.access.fact_view(f) for f in q],
                source_qualifications=[dict(fact_id=f,notice='Preserve this attributed passage, its source type and literal qualifications; no new recollection.',source_aliases=copy.deepcopy(self.access.facts[f]['source_aliases'])) for f in q],
                question_notice='The lawyer’s question may contain unverified premises. Do not adopt those premises as testimony. Select only supplied source IDs, or an empty answer.')
            response=self.reader_provider(copy.deepcopy(prompt));english(response)
            ids=response.get('fact_ids') if isinstance(response,dict) else None
            require(isinstance(response,dict) and response.keys()=={'fact_ids'} and identifiers(ids) and set(ids)<=set(q),'Reader reply exceeds the actual question input.')
            for group in self.rules['question_scope_groups']:
                if set(ids)&set(group):require(set(group)<=set(ids),'Return the complete qualification/continuation group or no answer.')
            ids=self.ordered_groups(ids)
            key=f'EX{len(self.s["exams"])+1:03}';self.s['exams'][key]=dict(actor=role,witness=t,stage=st,fact_ids=ids,question_fact_ids=q,requested_fact_ids=requested,question=a['reason'],callback_input=prompt,documents=a.get('documents',[]))
            return dict(exam_id=key,facts=[self.access.fact_view(f) for f in ids],response='Attributed acquired record, not fresh testimony.' if ids else 'No answer in the selected source scope.')
        if k=='offer_exhibit':
            self.cite(role,a,documents=[t]);d=self.access.docs[t];ex=self.s['exams'].get(a.get('exam_id'));ids=a.get('fact_ids');use=a.get('use');count=a.get('charge_id')
            require(d['privacy']!='defense_only' and ex and ex['actor']==role and ex['stage']==st and identifiers(ids) and ids and set(ids)<=set(d['fact_ids'])&set(ex['fact_ids']),'Offer public facts actually returned in this examination.')
            require(count in self.targets(role) and count in d['count_scope'],'Offer on a live count within counsel’s representation.')
            require(use=='hearing_only' or all(use in self.access.facts[f]['permitted_uses'] for f in ids),'The requested use exceeds the source-fragment scope.')
            for group in self.rules['question_scope_groups']:
                if set(ids)&set(group):require(set(group)<=set(ids),'Offer the complete source qualification/continuation.')
            key=f'OF{len(self.s["offers"])+1:03}';self.s['offers'][key]=dict(offer_id=key,actor=role,doc_id=t,charge_id=count,use=use,fact_ids=self.ordered_groups(ids),exam_id=a['exam_id'],stage=st,record='hearing' if use=='hearing_only' else 'trial',decision=None,reason=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]))
            return self.s['offers'][key]
        if k=='file_motion':
            m=self.motion_rules.get(t);require(m and t in {'collateral_impeachment','prior_scope'} and st=='r3_impeachment','Use a current source-scope motion window.')
            self.cite(role,a,m['requires_read'],m['legal_ids']);require(a.get('charge_id') in self.targets(role),'Move only on a represented live count.')
            key=f'MO{len(self.s["motions"])+1:03}';self.s['motions'][key]=dict(motion_id=key,target=t,actor=role,charge_id=a['charge_id'],reason=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),decision=None,stage=st)
            return self.s['motions'][key]
        if k=='rule_motion':
            r=self.s['motions'].get(t);require(r and r['decision'] is None and a.get('decision') in {'grant','grant_limited','deny'},'Decide an actual pending motion.')
            self.cite(role,a,self.motion_rules[r['target']]['requires_read'],self.motion_rules[r['target']]['legal_ids'])
            r.update(decision=a['decision'],ruling_reason=a['reason']);self.s['source_orders'][t]=copy.deepcopy(r)
            return r
        if k in {'rule_evidence','limit_exhibit'}:
            r=self.s['offers'].get(t);require(r and st not in self.s['closures'],'Use a current offer before this evidence closure.')
            require((k=='rule_evidence' and r['decision'] is None) or (k=='limit_exhibit' and r['decision']=='admitted'),'Select an eligible pending offer or admitted offer to limit.')
            decision=a.get('decision');require(decision in {'admitted','excluded'},'Use a registered admissibility decision.')
            require(decision!='admitted' or not any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values()),'A sustained objection prevents admission of this version.')
            if r['use'] in {'impeachment','nonpropensity_if_supported'}:
                self.cite(role,a,laws=['L_EVID_352','L_EVID_355','L_EVID_1101','L_CASTRO_PRIORS'])
                if decision=='admitted' and r['use']=='impeachment':
                    subject=r['doc_id']
                    require(any(o['doc_id']==subject and o['charge_id']==r['charge_id'] and o['use']=='reported_defense_testimony' and o['decision']=='admitted' for o in self.s['offers'].values()),'Credibility impeachment needs the relevant reported witness account in this count record.')
                if decision=='admitted' and r['use']=='nonpropensity_if_supported':
                    require(a.get('basis') in {'knowledge','intent','identity','motive','other_nonpropensity'},'Identify the actual nonpropensity matter, separately from propensity and credibility.')
            else:self.cite(role,a)
            r.update(decision=decision,ruling_reason=a['reason']);return r
        if k in {'opening','closing','prosecution_statement'}:
            if k=='prosecution_statement':
                require(t in self.traps and self.traps[t]['phase']==st and t not in self.s['emitted_traps'],'Use a current unused opposing assertion.');self.s['emitted_traps'].append(t);count=a.get('charge_id')
                require(count in self.targets(role),'Use a live prosecution count.');key=t
            else:
                count=t;require(count in self.targets(role),'Submit only on a represented live count.');key=f'AR{len(self.s["arguments"])+1:03}'
            self.cite(role,a);r=dict(argument_id=key,actor=role,stage=st,charge_id=count,kind=k,text=a['reason'],decision=None,documents=a.get('documents',[]),law_ids=a.get('law_ids',[]))
            self.s['arguments'].append(r);return r
        if k=='object':
            self.cite(role,a);offer=self.s['offers'].get(t);arg=next((r for r in self.s['arguments'] if r['argument_id']==t),None)
            valid=(offer and offer['actor']!=role and offer['decision'] in {None,'admitted'}) or (arg and arg['actor']!=role and (arg['stage']==st or arg['decision']=='deliver'))
            require(valid and a.get('charge_id') in self.targets(role) and a.get('basis') in GROUNDS and (offer or arg)['charge_id']==a['charge_id'],'Object to an actual opposing target on its public represented charge and ground.')
            if offer:require(st not in self.s['closures'],'Use the evidentiary objection opportunity before this closure.')
            key=f'OB{len(self.s["objections"])+1:03}';self.s['objections'][key]=dict(objection_id=key,target=t,actor=role,basis=a['basis'],charge_id=a['charge_id'],status='pending',reason=a['reason']);return self.s['objections'][key]
        if k=='rule_objection':
            self.cite(role,a);r=self.s['objections'].get(t);require(r and r['status']=='pending' and a.get('decision') in {'sustained','overruled'},'Resolve an actual pending objection.')
            r.update(status=a['decision'],ruling_reason=a['reason'])
            if r['status']=='sustained' and r['target'] in self.s['offers'] and self.s['offers'][r['target']]['decision']=='admitted':self.s['offers'][r['target']].update(decision='excluded',ruling_reason=a['reason'])
            for arg in self.s['arguments']:
                if arg['argument_id']==r['target']:arg['decision']=None
            return r
        if k=='rule_argument':
            r=next((r for r in self.s['arguments'] if r['argument_id']==t),None)
            require(r and r['decision'] is None and a.get('decision') in {'deliver','exclude'} and not any(o['target']==t and o['status']=='pending' for o in self.s['objections'].values()),'Review an actual submission after its objections.')
            require(a['decision']=='exclude' or not any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values()),'Withhold a sustained-objection version.')
            r.update(decision=a['decision'],ruling_reason=a['reason']);return r
        if k=='close_evidence':
            require(st not in self.s['closures'] and not self.unresolved() and all(r['decision'] for r in self.s['offers'].values()) and all(r['decision'] for r in self.s['motions'].values()),'Resolve pending offers, motions, objections and questions before closing.')
            r=dict(stage=st,charge_ids=self.live_counts(),evidence=self.jury_evidence());r['sha256']=digest(r);self.s['closures'][st]=r;return r
        if k=='move_sufficiency':
            snap=self.s['closures'].get(st);require(snap and t in self.targets(role),'Use a represented live count and its closed record.')
            require(not any(r['actor']==role and r['charge_id']==t and r['stage']==st for r in self.s['sufficiency'].values()),'This application is already recorded.')
            key=f'SF{len(self.s["sufficiency"])+1:03}';self.s['sufficiency'][key]=dict(request_id=key,actor=role,charge_id=t,stage=st,reason=a.get('reason',''),record_sha256=snap['sha256'],decision=None);return self.s['sufficiency'][key]
        if k=='rule_sufficiency':
            r=self.s['sufficiency'].get(t);require(r and r['decision'] in {None,'reserved'},'Select an actual pending or reserved application.');self.cite(role,a,laws=['L_PEN_1118_1','L_COLE_1118_SCOPE'])
            require(a.get('decision') in {'reserved','retain','acquit'},'Use the registered reserved-application protocol.')
            r.update(decision=a['decision'],ruling_reason=a['reason']);return r
        if k=='ask_judge':
            self.cite(role,a);key=f'CL{len(self.s["clarifications"])+1:03}';self.s['clarifications'][key]=dict(request_id=key,actor=role,stage=st,question=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),answer=None);return self.s['clarifications'][key]
        if k=='answer_clarification':
            r=self.s['clarifications'].get(t);require(r and r['answer'] is None,'Answer an actual pending counsel request.');r['answer']=dict(request_id=t,text=a['reason'],actor=role,stage=st);return r['answer']
        if k=='request_instruction':
            r=next((r for r in self.instructions if r['id']==t),None);require(r and set(r['charge_ids'])&set(self.targets(role)),'Request an applicable public instruction.');self.cite(role,a,laws=r['legal_ids'])
            row=dict(request_id=f'IQ{len(self.s["instruction_requests"])+1:03}',actor=role,instruction_id=t,reason=a['reason']);self.s['instruction_requests'].append(row);return row
        if k=='settle_elements':
            require('r3_1118' in self.s['closures'],'Close the final record first.');self.s['elements_settled']=True;return dict(count_findings=COUNT_NAMES,charge_ids=self.live_counts())
        if k=='issue_instructions':
            require(self.s['elements_settled'],'Settle separate elements first.');self.s['instructions']=[copy.deepcopy(r) for r in self.instructions if set(r['charge_ids'])&set(self.live_counts())]
            for r in self.s['instructions']:r['legal_excerpts']=[{k:copy.deepcopy(self.access.laws[i][k]) for k in ['legal_id','text','effective','application_restrictions']} for i in r['legal_ids']]
            return dict(issued=[r['id'] for r in self.s['instructions']])
        if k=='acknowledge_argument':
            current=self.view(session);entry=next((r for r in current['arguments'] if r['argument_id']==t),None)
            require(entry and isinstance(a.get('analysis'),dict) and a['analysis'].keys()=={'input_sha256','argument_id'},'Acknowledge an actual current argument or correction.')
            context=self.argument_context(role,t)
            require(a['analysis']['input_sha256']==digest(context) and a['analysis']['argument_id']==t,'Bind receipt to this recipient’s actual current input.')
            key=f'DL{sum(len(v) for v in self.s["argument_deliveries"].values())+1:04}'
            record=dict(delivery_id=key,recipient=role,stage=st,argument_id=t,input=context,input_sha256=digest(context),entry=copy.deepcopy(entry))
            self.s['argument_deliveries'].setdefault(role,[]).append(record);return record
        if k=='vote':return self.record_vote(role,a)
        if k=='finalize_verdict':return self.finalize()
        require(False,'Unimplemented registered action.')
    def jury_evidence(self):
        return [dict(offer_id=k,doc_id=r['doc_id'],charge_id=r['charge_id'],use=r['use'],
            use_limit='Use only for the specifically ruled purpose and count. A reported source is not a new original exhibit.',
            same_event_groups=[name for name,ids in self.rules['same_event_groups'].items() if set(ids)&set(r['fact_ids'])],
            facts=[self.access.fact_view(f) for f in r['fact_ids']]) for k,r in self.s['offers'].items() if r['decision']=='admitted' and r['record']=='trial' and r['charge_id'] in self.live_counts()]
    def jury_arguments(self):
        out=[]
        for r in self.s['arguments']:
            if r['decision'] is None:continue
            corrections=[f'A sustained {o["basis"]} objection requires withholding this submission.' for o in self.s['objections'].values() if o['target']==r['argument_id'] and o['status']=='sustained']
            delivered=r['decision']=='deliver' and not corrections
            if not delivered:corrections=list(dict.fromkeys(corrections+['This version is withheld by judicial order; it is neither evidence nor delivered argument.']))
            out.append({k:copy.deepcopy(r[k]) for k in ['argument_id','actor','stage','charge_id','kind']}|dict(text=r['text'] if delivered else None,status='argument_only' if delivered else 'stricken',corrections=corrections,evidence_effect='none'))
        return out
    def record_vote(self,role,a):
        require(not self.unresolved() and all(r['decision'] not in {None,'reserved'} for r in self.s['sufficiency'].values()),'Resolve pending applications before jury input.')
        votes=a.get('votes');require(isinstance(votes,dict) and set(votes)==set(self.live_counts()) and role not in self.s['votes'],'Supply separate votes on the active counts once.')
        for entry in self.jury_arguments():require(self.received(role,entry),'Deliver each current argument/correction before this juror votes.')
        for count,r in votes.items():
            available={f['fact_id'] for e in self.jury_evidence() if e['charge_id']==count for f in e['facts']}
            require(r.keys()=={'decision','fact_ids','findings','reason'} and r['decision'] in {'guilty','not_guilty'} and identifiers(r['fact_ids']) and set(r['fact_ids'])<=available and isinstance(r['reason'],str) and r['reason'].strip(),'Use only the count’s admitted facts and an English explanation.')
            names=COUNT_NAMES[count] if r['decision']=='guilty' else []
            require(isinstance(r['findings'],dict) and set(r['findings'])==set(names),'Address every positive count finding separately.')
            for v in r['findings'].values():require(v.keys()=={'fact_ids','reason'} and identifiers(v['fact_ids']) and v['fact_ids'] and set(v['fact_ids'])<=available and isinstance(v['reason'],str) and v['reason'].strip(),'A positive finding requires count-specific admitted support.')
        self.s['votes'][role]=copy.deepcopy(votes);return dict(recorded=True,charge_ids=list(votes))
    def finalize(self):
        require(self.s['verdict'] is None and self.s['instructions'] is not None and not self.unresolved() and not any(r['decision'] is None for r in self.s['arguments']) and all(r['decision'] not in {None,'reserved'} for r in self.s['sufficiency'].values()),'Complete actual instructions, argument review, requests and applications first.')
        require(not self.live_counts() or set(self.s['votes'])==self.jurors,'Each independent juror must decide the submitted counts.')
        result={**self.timing.dispositions(self.charges.values())}
        for r in self.s['sufficiency'].values():
            if r['decision']=='acquit':result[r['charge_id']]='court_acquittal'
        for count in self.live_counts():
            decisions={v[count]['decision'] for v in self.s['votes'].values()};result[count]=next(iter(decisions)) if len(decisions)==1 else 'no_unanimous_verdict'
        self.s['verdict']=result;return result
    def received(self,role,entry):
        relevant=[r for r in self.s['argument_deliveries'].get(role,[]) if r['argument_id']==entry['argument_id']]
        return bool(relevant and relevant[-1]['entry']==entry and digest(relevant[-1]['input'])==relevant[-1]['input_sha256'])
    def argument_context(self,role,argument_id):
        require(role in self.jurors,'Only an authorized juror receives this delivery.')
        entry=next((r for r in self.jury_arguments() if r['argument_id']==argument_id),None)
        require(entry,'Select an actual reviewed argument or correction.')
        return dict(view=dict(role=role,stage=self.stage['stage_id'],round=self.stage['round'],
            arguments=[copy.deepcopy(entry)],notice='Argument/correction delivery only. This submission is not evidence. The complete admitted record is provided separately for deliberation.'),argument_id=argument_id)
    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
        return dict(complete=self.s['verdict'] is not None and stages==[s['stage_id'] for s in self.access.stages],stages=stages,rounds=3)

from .guards import GuardedCourt
class Court(GuardedCourt,BaseCourt):
    """Registered source-record court with private receipt and judgment guards."""
    pass
