"""024 immutable recipient inputs, source ordering and closed-record completion."""
import copy
from .access import require
from .primitives import digest


class GuardedCourt:
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.s.update(ballot_inputs={},court_termination=None,withdrawn_instructions=[])

    def ordered_groups(self,ids):
        out=list(ids)
        for group in self.rules['question_scope_groups']:
            if set(group)&set(out):
                require(set(group)<=set(out),'Preserve the complete canonical source continuation.')
                at=min(out.index(f) for f in group)
                out=[f for f in out if f not in group]
                out[at:at]=group
        return out

    def view(self,session):
        view=super().view(session)
        if self.access.actor(session)=='R_DEFENSE' and 'move_sufficiency' in view['allowed_actions']:
            view['allowed_actions']=sorted((set(view['allowed_actions'])-{'move_sufficiency'})|{'move_rule29'})
        if self.access.actor(session) in {'R_DEFENSE','R_PROSECUTOR','R_JUDGE'}:
            view.update(current_directions=copy.deepcopy(self.s['instructions']),withdrawn_instructions=list(self.s['withdrawn_instructions']))
        return view

    def _act(self,session,role,k,t,a):
        if k=='acknowledge_argument':
            entry=next((r for r in self.jury_arguments() if r['argument_id']==t),None)
            require(entry and not self.received(role,entry),'Do not duplicate the current immutable recipient receipt.')
        if k=='rule_instruction':
            req=next((r for r in self.s['instruction_requests'] if r['request_id']==t),None)
            if req and req.get('kind')=='objection_to_current_direction' and a.get('decision')=='withdraw':
                require(t not in self.s['instruction_rulings'],'Resolve a current instruction objection only once.')
                target=next((r for r in self.s['instructions'] or [] if r['id']==req['instruction_id']),None)
                require(target,'Withdraw only the actual issued direction.')
                self.s['instructions']=[r for r in self.s['instructions'] if r['id']!=target['id']]
                self.s['withdrawn_instructions'].append(target['id'])
                row=dict(request_id=t,instruction_id=target['id'],decision='withdraw',reason=a['reason'],withdrawn_direction=copy.deepcopy(target))
                self.s['instruction_rulings'][t]=row
                return row
        if k=='issue_instructions':
            result=super()._act(session,role,k,t,a)
            self.s['withdrawn_instructions']=[]
            return result
        result=super()._act(session,role,k,t,a)
        if k=='rule_sufficiency' and a.get('decision')=='acquit' and not self.live_counts():
            self.terminate()
        return result

    def vote(self,role,a):
        require(role not in self.s['votes'] and role not in self.s['ballot_inputs'],'Each private ballot is immutable.')
        require(not self.s['withdrawn_instructions'],'Reissue settled directions before voting.')
        view=self.view(self.session(role))
        require(a.get('standard')==digest(view),'Bind the private ballot to the actual current recipient input.')
        result=super().vote(role,a)
        self.s['ballot_inputs'][role]=dict(recipient=role,input=copy.deepcopy(view),input_sha256=digest(view),votes=copy.deepcopy(a['votes']))
        return {**result,'input_sha256':digest(view)}

    def advance(self):
        require(not self.s['withdrawn_instructions'],'Reissue the settled source-grounded direction after withdrawal.')
        return super().advance()

    def terminate(self):
        require(not self.live_counts() and not self.pending(),'Close every count by actual order and resolve objections before termination.')
        require(not any(r['answer'] is None for r in self.s['clarifications'].values()),'Answer pending counsel requests before termination.')
        require(not any(r['decision'] is None for r in self.s['arguments']),'Resolve actual pending argument review before termination.')
        for row in self.jury_arguments():
            require(all(self.received(j,row) for j in self.jurors),'Retain actual argument/correction receipts before termination.')
        bases={}
        for count in self.charges:
            requests=[r for r in self.s['sufficiency'].values() if r['charge_id']==count and r['decision']=='acquit']
            require(requests and self.s['dispositions'].get(count)=='court_acquittal','An early judgment requires each actual Rule29 order.')
            row=requests[-1];snap=self.s['closures'][row['stage']]
            require(row['record_sha256']==snap['sha256']==digest({k:v for k,v in snap.items() if k!='sha256'}),'Preserve the original bound sufficiency record.')
            bases[count]=dict(kind='merits_acquittal',request_id=row['request_id'],record_sha256=row['record_sha256'])
        for req in self.s['sufficiency'].values():
            if req['decision'] in {None,'reserve'}:
                req.update(decision='moot_after_acquittal',decided_stage=self.stage['stage_id'],ruling_reason='No live count remains after an actual independent acquittal order; no later merits ruling is invented.')
        self.s['verdict']=copy.deepcopy(self.s['dispositions'])
        term=dict(stage=self.stage['stage_id'],dispositions=copy.deepcopy(self.s['verdict']),bases=bases,actual_entered_stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered'])
        term['sha256']=digest(term);self.s['court_termination']=term
        self.emit('court_terminated','R_JUDGE',term)

    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
        planned=[s['stage_id'] for s in self.access.stages]
        term=self.s['court_termination']
        valid=set(self.s['verdict'] or {})==set(self.charges)
        valid &= all(self.received(j,row) for row in self.jury_arguments() for j in self.jurors)
        if term:
            valid &= (term['sha256']==digest({k:v for k,v in term.items() if k!='sha256'}) and term['dispositions']==self.s['verdict']
                      and stages==planned[:len(stages)]==term['actual_entered_stages'] and not self.s['votes'] and not self.s['ballot_inputs'])
            for count,basis in term['bases'].items():
                r=self.s['sufficiency'][basis['request_id']];snap=self.s['closures'][r['stage']]
                valid &= r['charge_id']==count and r['decision']=='acquit' and basis['record_sha256']==r['record_sha256']==snap['sha256']==digest({k:v for k,v in snap.items() if k!='sha256'})
            valid &= any(e['kind']=='court_terminated' and e['data']==term for e in self.s['events'])
        else:
            valid &= stages==planned and set(self.s['votes'])==self.jurors==set(self.s['ballot_inputs']) and not self.s['withdrawn_instructions']
            valid &= all(b['input_sha256']==digest(b['input']) and b['votes']==self.s['votes'][j] for j,b in self.s['ballot_inputs'].items())
        return dict(complete=bool(valid),stages=stages,planned_stages=planned,rounds=3,visited_rounds=sorted({s['round'] for s in self.access.stages if s['stage_id'] in stages and s['round']>0}),reason='actual_all_count_court_disposition' if term else 'registered_three_round_completion')


def native_completion(world,state,events):
    from .court import Court
    ext=state.get('case_extension',{})
    require(ext.get('case_id')=='CA-PILOT-024','Missing registered024 state.')
    c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.rebind()
    result=c.completion()
    expected={k:'not_guilty' if v=='court_acquittal' else v for k,v in (c.s['verdict'] or {}).items()}
    valid=result['complete'] and state.get('flags',{}).get('verdict_done') is True and state['flags'].get('verdict')==expected and state.get('completed_stages')==result['stages']
    previous=None
    for row in c.s['events']:
        valid &= row['previous_hash']==previous and digest({k:v for k,v in row.items() if k!='hash'})==row['hash']
        previous=row['hash']
    mapped=ext.get('event_map',{})
    valid &= set(mapped)=={r['event_id'] for r in c.s['events']} and set(mapped.values())<={r['event_id'] for r in events}
    verdicts=[e for e in events if e['kind']=='verdict']
    valid &= len(verdicts)==1
    if c.s['court_termination']:
        valid &= any(e['kind']=='court_terminated' and e['meta']['result']==c.s['court_termination'] for e in events)
    return {**result,'complete':bool(valid)}


def normal_completion(world,state,events):
    return native_completion(world,state,events)['complete']


def completion_if_terminated(world,state,events):
    term=state.get('case_extension',{}).get('court_state',{}).get('court_termination')
    if not term:return None
    result=native_completion(world,state,events);expected=world.execution_policy['ordered_stages'];visited=result['stages']
    return dict(protocol=world.execution_protocol,expected_rounds=world.execution_policy['required_rounds'],visited_rounds=result['visited_rounds'],expected_stages=expected,visited_stages=visited,completed_stages=state.get('completed_stages',[]),missing_stages=[],unreached_due_to_lawful_termination=expected[len(visited):],termination=term,complete=result['complete'])
