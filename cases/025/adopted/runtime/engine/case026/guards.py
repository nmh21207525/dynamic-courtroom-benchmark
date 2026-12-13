"""026 private ballots, timely count judgments and actual instruction remedies."""
import copy
from .access import require
from .primitives import digest


FINAL = 'r4_verdict'
RESERVED = 'reserved_until_final'
RESERVATION = ('This exercise reserves the last live count to the fourth-round final stage. '
               'The timely motion and its original closed-record snapshot stand; no merits ruling is made now.')

class GuardedCourt:
    def needs_reservation(self,target):
        row=self.s['sufficiency'].get(target)
        return bool(row and row['decision'] is None and self.stage['stage_id']!=FINAL
                    and self.live_counts()==[row['charge_id']])

    def reserved_requests(self):
        return [key for key,row in self.s['sufficiency'].items() if row['decision']==RESERVED]

    def complete_stage_sequence(self):
        return ([e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
                == [s['stage_id'] for s in self.access.stages] and self.stage['stage_id']==FINAL)
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.s.update(ballot_inputs={},court_termination=None,withdrawn_instructions=[],instruction_remedies=[])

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
        if self.stage['stage_id']==FINAL and self.reserved_requests():
            if role=='R_JUDGE':
                actions.discard('finalize_verdict');actions.add('rule_sufficiency')
            if role in self.jurors:actions.discard('vote')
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
        if k=='acknowledge_argument':
            entry=next((r for r in self.jury_arguments() if r['argument_id']==t),None)
            require(entry and not self.received(role,entry),'This recipient has already acknowledged the current immutable argument version.')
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
            st=self.stage['stage_id']
            require(row and row['charge_id'] in self.live_counts(), 'The motion must concern a live count.')
            require((row['decision'] is None and st==row['stage']) or
                    (row['decision']==RESERVED and self.complete_stage_sequence()),
                    'Only the original window or a reserved motion at the true final stage may be heard.')
            if row['decision']==RESERVED:
                require(not a.get('documents') and a.get('law_ids')==['L_PEN_1118_1'],
                        'A reserved request cannot introduce new documents or legal inputs at disposition.')
            self.cite(role,a,laws=['L_PEN_1118_1'])
            snap=self.s['closures'][row['stage']]
            require(snap['sha256']==row['record_sha256']==digest({k:v for k,v in snap.items() if k!='sha256'}),'The actual closed-record snapshot changed.')
            if self.needs_reservation(t):
                require(a.get('decision')=='reserve','Reserve this sole-live-count application; do not adjudicate its merits before the terminal stage.')
                row.update(decision=RESERVED,reserved_stage=st,reservation_reason=RESERVATION)
                return row
            require(a.get('decision') in {'retain','acquit'},'Rule on this specific motion and its immutable original record.')
            row.update(decision=a['decision'],ruling_reason=a['reason'],decided_stage=st)
            if a['decision']=='acquit':
                self.s['dispositions'][row['charge_id']]='court_acquittal'
                for other in self.s['sufficiency'].values():
                    if other is not row and other['charge_id']==row['charge_id'] and other['decision'] in {None,RESERVED}:
                        other.update(decision='moot_after_acquittal',mooted_by=t,decided_stage=st,ruling_reason='An independent actual acquittal ends this count; no later merits decision is invented.')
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

    def finalize(self):
        require(self.complete_stage_sequence() and not self.reserved_requests() and self.live_counts(),
                'Final jury result requires the full schedule, disposition of all reserved motions and a live count.')
        return super().finalize()

    def record_vote(self,role,a):
        require(self.complete_stage_sequence() and not self.reserved_requests() and self.live_counts(),
                'No ballot until all reserved motions have been decided at the actual final stage.')
        require(role not in self.s['ballot_inputs'] and role not in self.s['votes'],'Each private count/allegation ballot is immutable.')
        require(not self.s['withdrawn_instructions'],'Reissue the settled directions before a ballot.')
        view=self.view(self.session(role))
        require(a.get('standard')==digest(view),'Bind the ballot to this recipient actual current input.')
        result=super().record_vote(role,a)
        self.s['ballot_inputs'][role]=dict(recipient=role,input=copy.deepcopy(view),input_sha256=digest(view),
            votes=copy.deepcopy(a['votes']),allegations=copy.deepcopy(a.get('allegations',{})))
        return {**result,'input_sha256':digest(view)}

    def terminate(self):
        require(self.complete_stage_sequence() and not self.s['votes'] and not self.s['ballot_inputs'],
                'A court-only result is entered only after the full four-round schedule, without ballots.')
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
            else:require(False,'Only an actual count-specific merits acquittal can terminate this registered exercise.')
        for row in self.s['motions'].values():
            if row['decision'] is None:row.update(decision='moot_after_all_count_disposition',ruling_reason='No live count remains; no additional merits ruling is invented.')
        self.s['verdict']=copy.deepcopy(self.s['dispositions'])
        self.s['allegation_dispositions']={'A01':'not_reached_after_parent_disposition','A02':'not_reached_after_parent_disposition','A03':'reserved_separate_proceeding'}
        term=dict(stage=self.stage['stage_id'],dispositions=copy.deepcopy(self.s['verdict']),bases=bases,
                  actual_entered_stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered'])
        term['sha256']=digest(term);self.s['court_termination']=term;self.emit('court_terminated','R_JUDGE',term)

    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
        planned=[r['stage_id'] for r in self.access.stages];term=self.s['court_termination']
        valid=set(self.s['verdict'] or {})==set(self.charges) and self.complete_stage_sequence() and not self.reserved_requests()
        valid &= all(d.get('decided_stage')==FINAL for d in self.s['sufficiency'].values() if d.get('reserved_stage'))
        valid &= all(self.received(j,arg) for j in self.jurors for arg in self.jury_arguments())
        if term:
            valid &= term['sha256']==digest({k:v for k,v in term.items() if k!='sha256'}) and term['dispositions']==self.s['verdict']
            valid &= stages==planned==term['actual_entered_stages'] and term['stage']==FINAL and set(term['bases'])==set(self.charges) and not self.s['votes'] and not self.s['ballot_inputs']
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
            reason='fourth_round_all_count_court_disposition' if term else 'fixed_four_round_completion')


def native_completion(world,state,events):
    from .court import Court
    ext=state.get('case_extension',{});require(ext.get('case_id')=='CA-PILOT-026','Missing registered026state.')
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
        expected_stages=expected,visited_stages=visited,completed_stages=state.get('completed_stages',[]),missing_stages=[k for k in expected if k not in visited],
        unreached_due_to_lawful_termination=[],termination=term,complete=result['complete'])
