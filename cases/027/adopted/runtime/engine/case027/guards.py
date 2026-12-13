"""Case-specific common-runtime guards for the existing Chiu proceedings."""
from copy import deepcopy

from .access import require
from .primitives import digest


def verify_hash(row):
    return row['sha256'] == digest({key:value for key,value in row.items() if key!='sha256'})


class GuardedCourt:
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.s.update(ballot_inputs={}, court_termination=None,
                      withdrawn_instructions=[], instruction_remedies=[])

    def complete_units(self,ids):
        ordered=list(ids)
        for group in self.rules['question_scope_groups']:
            if set(group).intersection(ordered):
                require(set(group)<=set(ordered),'Return or offer the complete authorized source unit.')
                insert=min(ordered.index(fid) for fid in group)
                ordered=[fid for fid in ordered if fid not in group]
                ordered[insert:insert]=group
        return ordered

    def allowed(self,role):
        actions=super().allowed(role)
        if (self.s['verdict'] is None and role in {'R_DEFENSE','R_PROSECUTOR'}
                and self.stage['stage_id']=='r4_instructions' and self.s['instructions'] is not None):
            actions.add('object')
        return actions

    def view(self,session):
        view=super().view(session)
        role=self.access.actor(session)
        if role in {'R_DEFENSE','R_PROSECUTOR','R_JUDGE'}:
            view['current_directions']=deepcopy(self.s['instructions'])
            view['withdrawn_instructions']=list(self.s['withdrawn_instructions'])
        if role=='R_DEFENSE' and 'move_sufficiency' in view['allowed_actions']:
            view['allowed_actions']=sorted((set(view['allowed_actions'])-{'move_sufficiency'})|{'move_1118'})
        return view

    def _act(self,session,role,kind,target,action):
        if kind=='acknowledge_argument':
            entry=next((r for r in self.jury_arguments() if r['argument_id']==target),None)
            require(entry and not self.received(role,entry),'This recipient already acknowledged the current argument version.')
        if kind=='advance':
            require(not self.s['withdrawn_instructions'],'Reissue the current directions after an actual withdrawal.')
        if kind=='object' and self.stage['stage_id']=='r4_instructions':
            instruction=next((row for row in self.s['instructions'] or [] if row['id']==target),None)
            require(instruction and action.get('charge_id') in self.live_counts()+self.live_allegations()
                    and action['charge_id'] in instruction['charge_ids'],'Object to an actual current direction on a live matter.')
            require(action.get('basis') in {'misstates_law','misstates_record','relevance','foundation'},'Use a public instruction objection ground.')
            self.cite(role,action)
            key=f'OB{len(self.s["objections"])+1:03}'
            self.s['objections'][key]=dict(objection_id=key,target=target,target_kind='current_instruction',
                target_snapshot=deepcopy(instruction),actor=role,basis=action['basis'],charge_id=action['charge_id'],
                status='pending',reason=action['reason'])
            return self.s['objections'][key]

        if kind=='rule_sufficiency':
            row=self.s['sufficiency'].get(target)
            require(row and row['decision'] is None and row['stage']==self.stage['stage_id'],
                    'Resolve the actual pending application in its closed-record phase.')
            record=self.s['closures'][row['stage']]
            require(row['record_sha256']==record['sha256'] and verify_hash(record),'Use the unchanged bound closure.')
            self.cite(role,action,laws=['L_PEN_1118_1'])
            result=super()._act(session,role,kind,target,action)
            result['decided_stage']=self.stage['stage_id']
            if result['decision']=='acquit' and result['charge_id']=='C01':
                self.terminate(result)
            elif result['decision']=='acquit':
                for other in self.s['sufficiency'].values():
                    if other['charge_id']=='A03' and other['decision'] is None:
                        other.update(decision='moot_after_allegation_order',ruling_reason='The separate arming application already has its current disposition.')
            return result

        result=super()._act(session,role,kind,target,action)
        if kind=='rule_objection' and result.get('target_kind')=='current_instruction':
            effect='retained'
            if result['status']=='sustained':
                self.s['instructions']=[row for row in self.s['instructions'] if row['id']!=result['target']]
                if result['target'] not in self.s['withdrawn_instructions']:
                    self.s['withdrawn_instructions'].append(result['target'])
                effect='withdrawn_pending_reissue'
            self.s['instruction_remedies'].append(dict(objection_id=target,instruction_id=result['target'],
                decision=result['status'],effect=effect,actual_target=deepcopy(result['target_snapshot'])))
        if kind=='issue_instructions':
            require(not self.pending(),'Resolve objections to current directions before issuance.')
            self.s['withdrawn_instructions']=[]
            self.s['instruction_remedies'].append(dict(effect='issued_settled_directions',ids=[r['id'] for r in self.s['instructions']]))
        return result

    def vote(self,role,action):
        require(role not in self.s['ballot_inputs'] and not self.s['withdrawn_instructions'],
                'Use one private immutable ballot after current directions are settled.')
        view=self.view(self.session(role))
        require(action.get('standard')==digest(view),'Bind this ballot to the actual current recipient input.')
        result=super().vote(role,action)
        self.s['ballot_inputs'][role]=dict(recipient=role,input=deepcopy(view),input_sha256=digest(view),
                                          votes=deepcopy(action['votes']),allegations=deepcopy(action['allegations']))
        return {**result,'input_sha256':digest(view)}

    def terminate(self,ruling):
        require(self.stage['round'] == self.manifest['simulation_round_count'],
                'Only the fourth-round closure can end the case.')
        require(not self.live_counts() and not self.pending(),'Terminate only after an actual all-count judgment and resolved objections.')
        require(all(row['answer'] is not None for row in self.s['clarifications'].values()),'Answer pending counsel requests before ending the case.')
        require(all(row['decision'] is not None for row in self.s['arguments']),'Resolve pending argument review before ending the case.')
        require(all(self.received(role,entry) for role in self.jurors for entry in self.jury_arguments()),
                'Preserve each earlier argument recipient receipt.')
        for other in self.s['sufficiency'].values():
            if other['decision'] is None:
                other.update(decision='moot_after_parent_acquittal',ruling_reason='The actual C01 acquittal ends the remaining application.')
        self.s['verdict']=deepcopy(self.s['dispositions'])
        self.s['degree_dispositions']={}
        term=dict(stage=self.stage['stage_id'],dispositions=deepcopy(self.s['verdict']),
                  allegations=deepcopy(self.s['allegation_dispositions']),
                  request_id=ruling['request_id'],record_sha256=ruling['record_sha256'],
                  actual_entered_stages=[event['data']['stage_id'] for event in self.s['events'] if event['kind']=='stage_entered'])
        term['sha256']=digest(term)
        self.s['court_termination']=term
        self.emit('court_terminated','R_JUDGE',term)


def native_completion(world,state,events):
    from .court import Court

    extension=state.get('case_extension',{})
    if extension.get('case_id')!='CA-PILOT-027':
        return False
    court=Court(world.case)
    court.s=deepcopy(extension['court_state'])
    court.rebind()
    raw=court.s
    stages=[event['data']['stage_id'] for event in raw['events'] if event['kind']=='stage_entered']
    planned=world.execution_policy['ordered_stages']
    flags=state['flags']
    declared = world.manifest['simulation_round_count']
    stage_rounds = {row['stage_id']: row['round'] for row in world.procedure}
    required_rounds = set(range(1, declared + 1))
    visited_rounds = {stage_rounds.get(stage) for stage in stages}
    if not required_rounds <= visited_rounds:
        return False
    verdict=raw['verdict'] or {}
    valid=(set(verdict)=={'C01'} and flags.get('verdict_done') is True and stages==state['completed_stages']
           and flags['allegation_dispositions']==raw['allegation_dispositions'] and flags['verdict_dispositions']==verdict
           and flags['degree_dispositions']==raw['degree_dispositions'] and set(raw['allegation_dispositions'])=={'A01','A02','A03'})
    valid &= all(court.received(role,arg) for role in court.jurors for arg in court.jury_arguments())
    prev=None
    for event in raw['events']:
        valid &= event['previous_hash']==prev and event['hash']==digest({k:v for k,v in event.items() if k!='hash'})
        prev=event['hash']
    mapped=extension['event_map']
    valid &= set(mapped)=={event['event_id'] for event in raw['events']} and set(mapped.values())<={event['event_id'] for event in events}
    valid &= len([event for event in events if event['kind']=='verdict'])==1 and raw['head']==prev
    terminal=raw['court_termination']
    if terminal:
        order=raw['sufficiency'][terminal['request_id']]
        closure=raw['closures'][order['stage']]
        valid &= (verify_hash(terminal) and terminal['dispositions']==verdict=={'C01':'court_acquittal'}
                  and terminal['allegations']==raw['allegation_dispositions'] and terminal['stage']==order['stage']==stages[-1]
                  and stage_rounds.get(terminal['stage'])==declared
                  and stages==planned[:len(stages)]==terminal['actual_entered_stages']
                  and not raw['votes'] and not raw['ballot_inputs'] and not raw['allegation_votes']
                  and flags['verdict']=={'C01':'not_guilty'} and order['charge_id']=='C01' and order['decision']=='acquit'
                  and terminal['record_sha256']==order['record_sha256']==closure['sha256'] and verify_hash(closure)
                  and any(row['kind']=='rule_sufficiency' and row['actor']=='R_JUDGE' and row['data']==order for row in raw['events'])
                  and any(row['kind']=='court_terminated' and row['meta']['result']==terminal for row in events))
    else:
        valid &= (stages==planned and flags['verdict']==verdict and set(raw['votes'])==court.jurors==set(raw['ballot_inputs'])
                  and not raw['withdrawn_instructions'] and all(
                      data['input_sha256']==digest(data['input']) and data['recipient']==juror
                      and data['votes']==raw['votes'][juror] and data['allegations']==raw['allegation_votes'][juror]
                      for juror,data in raw['ballot_inputs'].items()))
    return bool(valid)


def completion_if_terminated(world,state,events):
    terminal=state.get('case_extension',{}).get('court_state',{}).get('court_termination')
    if terminal is None:
        return None
    visited=terminal['actual_entered_stages']
    expected=world.execution_policy['ordered_stages']
    rounds=sorted({world.stage_by_id[s]['round'] for s in visited if world.stage_by_id[s]['round']>0})
    return dict(protocol=world.execution_protocol,expected_rounds=4,visited_rounds=rounds,
                expected_stages=expected,visited_stages=visited,completed_stages=state['completed_stages'],missing_stages=[],
                unreached_due_to_lawful_termination=expected[len(visited):],termination=terminal,
                complete=native_completion(world,state,events))
