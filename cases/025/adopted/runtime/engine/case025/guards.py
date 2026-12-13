"""025 source-kind limits, private ballots, timely judgments and actual remedies."""
import copy
from .access import require
from .primitives import digest


class GuardedCourt:
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.s.update(ballot_inputs={},court_termination=None,withdrawn_instructions=[],instruction_remedies=[],fixed_reservations={})

    def ruling_row(self,kind,target):
        return self.s[{'rule_motion':'motions','rule_sufficiency':'sufficiency'}[kind]].get(target) if kind in {'rule_motion','rule_sufficiency'} else None

    def must_reserve(self,kind,target):
        row=self.ruling_row(kind,target)
        return bool(row and row['decision'] is None and self.stage['stage_id']!='r4_verdict'
            and self.live_counts()==[row['charge_id']]
            and (kind=='rule_sufficiency' or row['target'] in {'section_995','limitations'}))

    def reserve(self,session,kind,target,a):
        row=self.ruling_row(kind,target)
        rule=self.motion_rules[row['target']] if kind=='rule_motion' else {'requires_read':[], 'legal_ids':['L_PEN_1118_1']}
        self.cite('R_JUDGE',a,documents=rule['requires_read'],laws=rule['legal_ids'])
        source=row['stage'] if kind=='rule_sufficiency' else 'r1_close_preliminary_record' if row['target']=='section_995' else None
        ds=list(dict.fromkeys(a.get('documents',[])+[d for d in row.get('documents',[]) if d in self.access.state['read']['R_JUDGE']]))
        ls=list(dict.fromkeys(a.get('law_ids',[])+[l for l in row.get('law_ids',[]) if l in self.access.state['law_read']['R_JUDGE']]))
        packet=dict(action=kind,target=target,stage=self.stage['stage_id'],charge=copy.deepcopy(self.charges[row['charge_id']]),
            source_record_convention=self.rules['source_record_convention'],
            original_request=copy.deepcopy(row),owner=self.s['owner'],documents=[self.access.dispatch(session,dict(action='read_document',target=x)) for x in ds],
            law=[self.access.dispatch(session,dict(action='read_law',target=x)) for x in ls],
            notice='Decide only on these materials sealed at reservation. No later proof, history or findings may be used.')
        if source:
            snap=self.s['closures'][source]
            require(snap['sha256']==row['record_sha256']==digest({k:v for k,v in snap.items() if k!='sha256'}),'Ruling source snapshot changed.')
            packet['closed_record']=copy.deepcopy(snap)
        seal=digest(packet)
        self.s['fixed_reservations'][target]=dict(kind=kind,packet=packet,sha256=seal,status='reserved_until_final')
        row.update(decision='reserved_until_final',reserved_stage=self.stage['stage_id'],reservation_sha256=seal)
        self.emit('dispositive_application_reserved','R_JUDGE',dict(target=target,kind=kind,charge_id=row['charge_id'],sha256=seal))
        return copy.deepcopy(row)

    def check_reservations(self):
        return not any(r['status']=='reserved_until_final' for r in self.s['fixed_reservations'].values())

    def ordered_groups(self,ids):
        out=list(ids)
        for group in self.rules['question_scope_groups']:
            if set(group)&set(out):
                require(set(group)<=set(out),'Return the complete canonical qualification/continuation or no answer.')
                at=min(out.index(f) for f in group)
                out=[f for f in out if f not in group];out[at:at]=group
        return out

    def allowed(self,role):
        if self.s['verdict'] is not None:return set()
        actions=super().allowed(role)
        if self.stage['stage_id']=='r4_verdict':
            if role=='R_JUDGE' and any(x['kind']=='rule_motion' and x['status']=='reserved_until_final' for x in self.s['fixed_reservations'].values()):
                actions.add('rule_motion')
            if role in self.jurors and not self.check_reservations():actions.discard('vote')
        if role in {'R_DEFENSE','R_PROSECUTOR'} and self.stage['stage_id']=='r4_instructions' and self.s['instructions'] is not None:actions.add('object')
        return actions

    def view(self,session):
        v=super().view(session)
        role=self.access.actor(session)
        if role=='R_DEFENSE' and 'move_sufficiency' in v['allowed_actions']:
            v['allowed_actions']=sorted((set(v['allowed_actions'])-{'move_sufficiency'})|{'move_1118'})
        if role in {'R_DEFENSE','R_PROSECUTOR','R_JUDGE'}:
            v.update(current_directions=copy.deepcopy(self.s['instructions']),withdrawn_instructions=list(self.s['withdrawn_instructions']))
        return v

    def _act(self,session,role,k,t,a):
        if k=='file_motion' and t in {'limitations','change_victim'}:
            require(a.get('charge_id')=='C02','The owner-amendment and limitations motions relate to the live C02 charge.')
        if self.must_reserve(k,t):
            require(a.get('decision')=='reserved_until_final','Reserve the last live count application without a merits decision until round four.')
            return self.reserve(session,k,t,a)
        reserved=self.s['fixed_reservations'].get(t) if k in {'rule_motion','rule_sufficiency'} else None
        if reserved:
            require(self.stage['stage_id']=='r4_verdict' and reserved['kind']==k and reserved['status']=='reserved_until_final','Only the final court may decide this sealed application once.')
            row=self.ruling_row(k,t)
            require(row['charge_id'] in self.live_counts() and row['decision']=='reserved_until_final' and row['reservation_sha256']==reserved['sha256']==digest(reserved['packet']),'A reserved application or record changed.')
            require(set(a.get('documents',[]))<={x['doc_id'] for x in reserved['packet']['documents']} and set(a.get('law_ids',[]))<={x['legal_id'] for x in reserved['packet']['law']},'No later source can be cited on a reserved application.')
            reserved.update(status='decided',decision=a.get('decision'),decided_stage='r4_verdict')
            row.update(decision=None,decided_stage='r4_verdict')
        if k=='finalize_verdict':require(self.check_reservations(),'Decide sealed applications before sending a count to the jury.')
        if k=='acknowledge_argument':
            entry=next((r for r in self.jury_arguments() if r['argument_id']==t),None)
            require(entry and not self.received(role,entry),'This recipient has already acknowledged the current immutable argument version.')
        if k=='offer_exhibit':
            ids=a.get('fact_ids',[])
            require(t not in self.rules['party_position_documents'] and not any(d in self.rules['party_position_documents'] for f in ids if f in self.access.facts for d in self.access.facts[f]['doc_ids']),
                    'A filed defense position is not trial proof, an executed contract or independent corroboration. Use its qualified source status in preparation, a motion or argument.')
        if k=='object' and self.stage['stage_id']=='r4_instructions':
            ins=next((r for r in self.s['instructions'] or [] if r['id']==t),None)
            require(ins and a.get('charge_id') in self.targets(role) and a['charge_id'] in ins['charge_ids'],'Object to an actual current direction on a public live count.')
            require(a.get('basis') in {'misstates_law','misstates_record','relevance','foundation'},'Give a supported public instruction-objection ground.')
            self.cite(role,a)
            key=f'OB{len(self.s["objections"])+1:03}'
            self.s['objections'][key]=dict(objection_id=key,target=t,target_kind='current_instruction',target_snapshot=copy.deepcopy(ins),actor=role,
                basis=a['basis'],charge_id=a['charge_id'],status='pending',reason=a['reason'])
            return self.s['objections'][key]
        if k=='rule_sufficiency':
            row=self.s['sufficiency'].get(t)
            require(row and row['decision'] is None,'Decide an actual unresolved closed-record request.')
            self.cite(role,a,laws=['L_PEN_1118_1'])
            require(a.get('decision') in {'retain','acquit'},'Rule timely on the actual closure: retain or acquit; no forced reservation until the verdict stage.')
            snap=self.s['closures'][row['stage']]
            require(snap['sha256']==row['record_sha256']==digest({k:v for k,v in snap.items() if k!='sha256'}),'The actual closed-record snapshot changed.')
            row.update(decision=a['decision'],ruling_reason=a['reason'],decided_stage=self.stage['stage_id'])
            if a['decision']=='acquit':
                self.s['dispositions'][row['charge_id']]='court_acquittal'
                for other in self.s['sufficiency'].values():
                    if other is not row and other['charge_id']==row['charge_id'] and other['decision'] is None:
                        other.update(decision='moot_after_acquittal',ruling_reason='An independent actual acquittal ends this count; no later merits decision is invented.')
                if not self.live_counts():self.terminate()
            return row
        if k=='advance':
            require(not self.s['withdrawn_instructions'],'Reissue the settled directions after an actual instruction withdrawal.')
            require(all(r['decision'] is not None for r in self.s['sufficiency'].values()),'Resolve actual closed-record applications before proceeding.')
        result=super()._act(session,role,k,t,a)
        if k=='rule_objection':
            row=self.s['objections'][t]
            if row.get('target_kind')=='current_instruction':
                if row['status']=='sustained':
                    self.s['instructions']=[r for r in self.s['instructions'] if r['id']!=row['target']]
                    self.s['withdrawn_instructions'].append(row['target'])
                self.s['instruction_remedies'].append(dict(objection_id=t,instruction_id=row['target'],decision=row['status'],
                    effect='withdrawn_pending_reissue' if row['status']=='sustained' else 'retained',actual_target=copy.deepcopy(row['target_snapshot'])))
        if k=='issue_instructions':
            self.s['withdrawn_instructions']=[]
            self.s['instruction_remedies'].append(dict(effect='issued_settled_directions',ids=[r['id'] for r in self.s['instructions']]))
        if k=='rule_motion' and not self.live_counts():self.terminate()
        return result

    def record_vote(self,role,a):
        require(self.check_reservations() and self.live_counts(),'Do not vote before final rulings or on disposed counts.')
        require(role not in self.s['ballot_inputs'] and role not in self.s['votes'],'Each private count/allegation ballot is immutable.')
        require(not self.s['withdrawn_instructions'],'Reissue the settled directions before a ballot.')
        view=self.view(self.session(role))
        require(a.get('standard')==digest(view),'Bind the ballot to this recipient actual current input.')
        result=super().record_vote(role,a)
        self.s['ballot_inputs'][role]=dict(recipient=role,input=copy.deepcopy(view),input_sha256=digest(view),
            votes=copy.deepcopy(a['votes']),allegations=copy.deepcopy(a.get('allegations',{})))
        return {**result,'input_sha256':digest(view)}

    def terminate(self):
        require(self.stage['stage_id']=='r4_verdict','Only the last stage of the fourth round may terminate this case.')
        require([e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']==[s['stage_id'] for s in self.access.stages],'Every declared stage must actually have been entered in sequence.')
        require(not self.s['votes'] and not self.s['ballot_inputs'],'An all-count court order must precede any ballot.')
        require(not self.live_counts() and not self.unresolved(),'An actual all-count disposition and resolved objections/clarifications are required.')
        require(not any(r['decision'] is None for r in self.s['arguments']),'Resolve actual pending argument review before termination.')
        for arg in self.jury_arguments():require(all(self.received(j,arg) for j in self.jurors),'Preserve each actual argument/correction recipient receipt.')
        bases={}
        for count in self.charges:
            disposition=self.s['dispositions'].get(count)
            if disposition=='court_acquittal':
                rows=[r for r in self.s['sufficiency'].values() if r['charge_id']==count and r['decision']=='acquit']
                require(rows,'A court acquittal requires its actual count-specific order.')
                r=rows[-1];snap=self.s['closures'][r['stage']]
                require(r['record_sha256']==snap['sha256']==digest({k:v for k,v in snap.items() if k!='sha256'}),'Preserve the actual acquittal record.')
                bases[count]=dict(kind='merits_acquittal',request_id=r['request_id'],record_sha256=r['record_sha256'])
            else:
                expected='set_aside' if disposition=='preliminary_set_aside' else 'dismiss' if disposition=='dismissed_on_limitations' else None
                rows=[r for r in self.s['motions'].values() if r['charge_id']==count and r['decision']==expected]
                require(expected and rows,'A nonmerits disposition requires its actual separate order, not a jury acquittal.')
                r=rows[-1]
                bases[count]=dict(kind=disposition,motion_id=r['motion_id'],order=copy.deepcopy(r))
                if disposition=='preliminary_set_aside':
                    snap=self.s['closures']['r1_close_preliminary_record']
                    require(r['record_sha256']==snap['sha256']==digest({k:v for k,v in snap.items() if k!='sha256'}),'Preserve the actual preliminary snapshot.')
                    bases[count]['record_sha256']=snap['sha256']
        for target,res in self.s['fixed_reservations'].items():
            if res['status']=='reserved_until_final':
                self.ruling_row(res['kind'],target).update(decision='moot_after_all_count_disposition',decided_stage='r4_verdict')
                res.update(status='moot_after_all_count_disposition',decided_stage='r4_verdict')
        for row in self.s['motions'].values():
            if row['decision'] is None:row.update(decision='moot_after_all_count_disposition',ruling_reason='No live count remains; no additional merits ruling is invented.')
        self.s['verdict']=copy.deepcopy(self.s['dispositions'])
        self.s['allegation_dispositions']={'A01':'not_reached_after_all_count_court_disposition','A02':'not_reached_after_parent_disposition'}
        term=dict(stage=self.stage['stage_id'],dispositions=copy.deepcopy(self.s['verdict']),bases=bases,
                  actual_entered_stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered'])
        term['sha256']=digest(term);self.s['court_termination']=term;self.emit('court_terminated','R_JUDGE',term)

    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
        planned=[r['stage_id'] for r in self.access.stages];term=self.s['court_termination']
        valid=set(self.s['verdict'] or {})==set(self.charges)
        valid &= all(self.received(j,arg) for j in self.jurors for arg in self.jury_arguments())
        valid &= self.check_reservations()
        for target,held in self.s['fixed_reservations'].items():
            row=self.ruling_row(held['kind'],target)
            valid &= held['sha256']==row['reservation_sha256']==digest(held['packet']) and held.get('decided_stage')=='r4_verdict'
            valid &= any(e['kind']=='dispositive_application_reserved' and e['data']['target']==target and e['data']['sha256']==held['sha256'] and e['stage']==row['reserved_stage'] for e in self.s['events'])
        if term:
            valid &= term['sha256']==digest({k:v for k,v in term.items() if k!='sha256'}) and term['dispositions']==self.s['verdict']
            valid &= term['stage']==planned[-1] and stages==planned==term['actual_entered_stages'] and not self.s['votes'] and not self.s['ballot_inputs']
            for count,basis in term['bases'].items():
                if basis['kind']=='merits_acquittal':
                    r=self.s['sufficiency'][basis['request_id']];snap=self.s['closures'][r['stage']]
                    valid &= r['charge_id']==count and r['decision']=='acquit' and basis['record_sha256']==r['record_sha256']==snap['sha256']==digest({k:v for k,v in snap.items() if k!='sha256'})
                else:
                    r=self.s['motions'][basis['motion_id']];valid &= r==basis['order'] and r['charge_id']==count
            valid &= any(e['kind']=='court_terminated' and e['data']==term for e in self.s['events'])
        else:
            valid &= stages==planned and set(self.s['votes'])==self.jurors==set(self.s['ballot_inputs']) and not self.s['withdrawn_instructions']
            valid &= all(r['input_sha256']==digest(r['input']) and r['votes']==self.s['votes'][j] and r['allegations']==self.s['allegation_votes'][j] for j,r in self.s['ballot_inputs'].items())
        return dict(complete=bool(valid),stages=stages,planned_stages=planned,rounds=4,
            visited_rounds=sorted({r['round'] for r in self.access.stages if r['stage_id'] in stages and r['round']>0}),
            reason='actual_all_count_court_disposition' if term else 'registered_four_round_completion')


def native_completion(world,state,events):
    from .court import Court
    ext=state.get('case_extension',{});require(ext.get('case_id')=='CA-PILOT-025','Missing registered025state.')
    c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.rebind();result=c.completion()
    expected={k:'not_guilty' if v in {'court_acquittal','preliminary_set_aside','dismissed_on_limitations'} else v for k,v in (c.s['verdict'] or {}).items()}
    valid=result['complete'] and state.get('flags',{}).get('verdict_done') is True and state['flags'].get('verdict')==expected and state.get('completed_stages')==result['stages']
    previous=None
    for row in c.s['events']:
        valid &= row['previous_hash']==previous and digest({k:v for k,v in row.items() if k!='hash'})==row['hash'];previous=row['hash']
    mapped=ext.get('event_map',{})
    valid &= set(mapped)=={r['event_id'] for r in c.s['events']} and set(mapped.values())<={r['event_id'] for r in events}
    valid &= len([e for e in events if e['kind']=='verdict'])==1
    if c.s['court_termination']:valid &= any(e['kind']=='court_terminated' and e['meta']['result']==c.s['court_termination'] for e in events)
    return {**result,'complete':bool(valid)}


def normal_completion(world,state,events):return native_completion(world,state,events)['complete']


def completion_if_terminated(world,state,events):
    term=state.get('case_extension',{}).get('court_state',{}).get('court_termination')
    if not term:return None
    result=native_completion(world,state,events);expected=world.execution_policy['ordered_stages'];visited=result['stages']
    return dict(protocol=world.execution_protocol,expected_rounds=world.execution_policy['required_rounds'],visited_rounds=result['visited_rounds'],
        expected_stages=expected,visited_stages=visited,completed_stages=state.get('completed_stages',[]),missing_stages=[s for s in expected if s not in visited],
        unreached_due_to_lawful_termination=[],termination=term,complete=result['complete'])
