"""023 recipient receipts, count-specific ballots and actual court termination."""
import copy
from .access import require
from .primitives import digest


class GuardedCourt:
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.s.update(ballot_inputs={},court_termination=None)

    def ordered_groups(self,ids):
        out=list(ids)
        for group in self.rules['question_scope_groups']:
            if set(group)&set(out):
                require(set(group)<=set(out),'Preserve the complete source continuation group.')
                at=min(out.index(fid) for fid in group)
                out=[fid for fid in out if fid not in group]
                out[at:at]=group
        return out

    def allowed(self,role):
        actions=super().allowed(role)
        if role=='R_PROSECUTOR':actions-={'object_to_trailing','move_dismissal'}
        if role in {'R_DEFENSE','R_CODEFENDANT_COUNSEL'}:actions.discard('move_joinder_continuance')
        if role=='R_JUDGE' and self.s['verdict'] is None and self.stage['stage_id'] in {'r2_1118','r3_1118'}:
            actions.add('finalize_verdict')
        if role in {'R_DEFENSE','R_CODEFENDANT_COUNSEL'} and not self.targets(role) and self.s['timing']['orders']['day66']:
            actions -= {'examine','opening','closing','object','file_motion','offer_exhibit','move_sufficiency','request_instruction'}
        return actions

    def _act(self,session,role,k,t,a):
        if k=='acknowledge_argument':
            entry=next((r for r in self.jury_arguments() if r['argument_id']==t),None)
            require(entry and not self.received(role,entry),'This recipient already acknowledged the current argument version.')
        if k=='rule_sufficiency':
            row=self.s['sufficiency'].get(t)
            require(row is not None,'Select an actual closed-record application.')
            snap=self.s['closures'].get(row['stage'])
            require(snap and row['record_sha256']==snap['sha256'] and digest({k:v for k,v in snap.items() if k!='sha256'})==snap['sha256'],'The actual closed-record snapshot must remain intact.')
        if k=='finalize_verdict' and not self.live_counts():
            return self.terminate_if_closed(required=True)
        result=super()._act(session,role,k,t,a)
        if k in {'order_timing','rule_sufficiency'} and not self.live_counts():
            self.terminate_if_closed(required=True)
        return result

    def record_vote(self,role,a):
        view=self.view(self.session(role))
        require(a.get('standard')==digest(view),'Bind the private ballot to the actual current juror input.')
        result=super().record_vote(role,a)
        self.s['ballot_inputs'][role]=dict(recipient=role,input=copy.deepcopy(view),input_sha256=digest(view),votes=copy.deepcopy(a['votes']))
        return {**result,'input_sha256':digest(view)}

    def terminate_if_closed(self,required=False):
        if self.live_counts():
            require(not required,'Live counts require their lawful remaining proceedings.')
            return None
        require(not self.unresolved() and not any(r['decision'] is None for r in self.s['arguments']),'Resolve actual pending requests and argument review before terminating.')
        for arg in self.jury_arguments():
            require(all(self.received(role,arg) for role in self.jurors),'Retain actual recipient delivery of each reviewed version before termination.')
        disposed=self.timing.dispositions(self.charges.values())
        bases={}
        for count in self.charges:
            if count in disposed:
                party=self.charges[count]['party']
                order=self.s['timing']['orders']['day66'].get(party)
                snap=self.s['timing']['snapshots'].get('day66')
                require(order and order['decision']=='grant_dismissal' and snap and order['calendar_sha256']==snap['sha256'],'Timing dismissal requires that party actual day66 motion, record and order.')
                require(digest({k:v for k,v in snap.items() if k!='sha256'})==snap['sha256'],'Timing record hash changed.')
                bases[count]=dict(kind='timing_dismissal',record_sha256=snap['sha256'],party=party)
            else:
                requests=[r for r in self.s['sufficiency'].values() if r['charge_id']==count and r['decision']=='acquit']
                require(requests,'Every terminated count needs its own actual court disposition.')
                row=requests[-1];snap=self.s['closures'][row['stage']]
                require(row['record_sha256']==snap['sha256'] and digest({k:v for k,v in snap.items() if k!='sha256'})==snap['sha256'],'Acquittal record hash changed.')
                disposed[count]='court_acquittal'
                bases[count]=dict(kind='merits_acquittal',request_id=row['request_id'],record_sha256=row['record_sha256'])
        self.s['verdict']=disposed
        record=dict(stage=self.stage['stage_id'],dispositions=copy.deepcopy(disposed),bases=bases,
                    actual_entered_stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered'])
        record['sha256']=digest(record)
        self.s['court_termination']=record
        self.emit('court_terminated','R_JUDGE',record)
        return copy.deepcopy(disposed)

    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
        planned=[s['stage_id'] for s in self.access.stages]
        term=self.s.get('court_termination')
        if not term:
            result=super().completion()
            result['visited_rounds']=sorted({s['round'] for s in self.access.stages if s['stage_id'] in stages and s['round']>0})
            return result
        valid=(term['sha256']==digest({k:v for k,v in term.items() if k!='sha256'}) and term['dispositions']==self.s['verdict']
               and set(term['dispositions'])==set(self.charges) and stages==planned[:len(stages)]==term['actual_entered_stages']
               and any(e['kind']=='court_terminated' and e['data']==term for e in self.s['events']))
        return dict(complete=bool(valid),stages=stages,rounds=3,planned_stages=planned,
                    visited_rounds=sorted({s['round'] for s in self.access.stages if s['stage_id'] in stages and s['round']>0}),
                    reason='actual_all_count_court_disposition' if valid else 'unverified_court_termination')


def _court(world,state):
    from .court import Court
    c=Court(world.case)
    ext=state.get('case_extension',{})
    require(ext.get('case_id')=='CA-PILOT-023','Missing registered023 state.')
    c.s=copy.deepcopy(ext['court_state']);c.rebind()
    return c


def _native_completion(world,state,events):
    c=_court(world,state)
    result=c.completion()
    expected={k:('not_guilty' if v in {'court_acquittal','dismissed_on_timing'} else 'hung' if v=='no_unanimous_verdict' else v) for k,v in (c.s['verdict'] or {}).items()}
    valid=(result['complete'] and state.get('flags',{}).get('verdict_done') is True and state['flags'].get('verdict')==expected
           and state.get('verdict')==[dict(charge_id=k,decision=v) for k,v in expected.items()]
           and state.get('completed_stages')==result['stages'])
    # Bind the actual source-event hash chain and each export to this native journal.
    previous=None
    for row in c.s['events']:
        valid &= row['previous_hash']==previous and digest({k:v for k,v in row.items() if k!='hash'})==row['hash']
        previous=row['hash']
    mapped=state['case_extension'].get('event_map',{})
    valid &= set(mapped)=={r['event_id'] for r in c.s['events']} and set(mapped.values())<={e['event_id'] for e in events}
    if not c.s.get('court_termination'):
        valid &= set(c.s['ballot_inputs'])==c.jurors and set(c.s['votes'])==c.jurors
        valid &= all(row['input_sha256']==digest(row['input']) and row['votes']==c.s['votes'][role] for role,row in c.s['ballot_inputs'].items())
    else:
        valid &= not c.s['votes'] and not c.s['ballot_inputs']
        valid &= sum(e['kind']=='verdict' for e in events)==1 and any(e['kind']=='court_terminated' and e['meta']['result']==c.s['court_termination'] for e in events)
    return {**result,'complete':bool(valid),'reason':result.get('reason','registered_three_round_completion') if valid else 'native_state_or_journal_mismatch'}


def normal_completion(world,state,events):
    return _native_completion(world,state,events)['complete']


def completion_if_terminated(world,state,events):
    if not state.get('case_extension',{}).get('court_state',{}).get('court_termination'):return None
    result=_native_completion(world,state,events)
    expected=world.execution_policy['ordered_stages'];visited=result['stages']
    return dict(protocol=world.execution_protocol,expected_rounds=world.execution_policy['required_rounds'],
        visited_rounds=result['visited_rounds'],expected_stages=expected,visited_stages=visited,
        completed_stages=state.get('completed_stages',[]),missing_stages=[],
        unreached_due_to_lawful_termination=expected[len(visited):],termination=state['case_extension']['court_state']['court_termination'],
        complete=result['complete'])
