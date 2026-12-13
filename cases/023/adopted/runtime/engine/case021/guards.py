"""Fingerprint-bound Nelson service guards; no change to original source words."""
import copy
from .access import require
from .primitives import digest

class GuardedCourt:
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.s.update(receipts={},ballot_inputs={},termination=None)

    def ordered_groups(self,ids):
        result=list(ids)
        for group in self.rules.get('question_scope_groups',[]):
            if set(result)&set(group):
                pos=min(result.index(i) for i in result if i in group)
                result=[i for i in result if i not in group]
                result[pos:pos]=group
        return result

    def allowed(self,role):
        if self.s.get('verdict') is not None:return set()
        actions=super().allowed(role)
        if role in self.jurors and self.stage['stage_id'] in {'r2_opening','r3_closing'}:actions.add('acknowledge_argument')
        if role in self.jurors and role in self.s.get('votes',{}):actions.discard('vote')
        return actions

    def argument_input(self,role,key):
        require(role in self.jurors,'Use a private authorized juror.')
        row=next((a for a in self.jury_arguments() if a['argument_id']==key),None)
        require(row is not None,'Only a judicially reviewed submission has a recipient input.')
        return dict(role=role,stage=self.stage['stage_id'],argument=copy.deepcopy(row),notice='This is argument or a correction, never affirmative evidence. Acknowledge receipt only; do not deliberate or infer new facts.')

    def current_receipt(self,key,role,h):
        rows=self.s.get('receipts',{}).get(key,{}).get(role,[])
        return bool(rows and rows[-1]['input_sha256']==h and digest(rows[-1]['input'])==h)

    def argument_received(self,key):
        a=next((a for a in self.s['arguments'] if a['argument_id']==key),None)
        if not a:return False
        rows=self.s.get('receipts',{}).get(key,{})
        return set(rows)==self.jurors and all(any(r['input_sha256']==digest(r['input']) and r['input']['argument']['status']=='argument_only' and r['input']['argument']['text']==a['text'] for r in history) for history in rows.values())

    def view(self,session):
        role=self.access.actor(session)
        if role in self.jurors:
            require(self.stage['stage_id'] in {'r2_opening','r3_closing','r3_verdict'},'A juror receives only an actual argument/correction or final decision record.')
            return dict(role=role,stage=self.stage['stage_id'],round=self.stage['round'],charges=self.live_counts(),evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions']),finding_names=self.rules['count_findings'],record_notice='Only current admitted source purposes apply. Argument is not evidence. Other juror ballots are private.')
        return super().view(session)

    def _act(self,session,role,k,t,a,answer):
        if k=='acknowledge_argument':
            require(role in self.jurors,'Receipt is private to the actual recipient.')
            arg=next((r for r in self.s['arguments'] if r['argument_id']==t),None)
            require(arg and arg['stage']==self.stage['stage_id'],'A receipt belongs to the current submission window.')
            context=self.argument_input(role,t);h=digest(context)
            require(a.get('standard')==h and not self.current_receipt(t,role,h),'Acknowledge the exact new input once; stale or duplicate receipts are rejected.')
            receipt=dict(argument_id=t,role=role,input=copy.deepcopy(context),input_sha256=h,reason=a['reason'])
            self.s.setdefault('receipts',{}).setdefault(t,{}).setdefault(role,[]).append(receipt)
            return receipt
        if k=='advance' and self.stage['stage_id'] in {'r2_opening','r3_closing'}:
            for arg in self.s['arguments']:
                if arg['stage']!=self.stage['stage_id']:continue
                require(arg['decision'] is not None,'Pending submissions block advancement.')
                require(all(self.current_receipt(arg['argument_id'],r,digest(self.argument_input(r,arg['argument_id']))) for r in self.jurors),'Every actual recipient must receive the current submission/correction before exit.')
        if k=='close_evidence':require(self.stage['stage_id'] not in self.s['closures'],'A closed record is immutable; a later record has its own stage.')
        if k=='vote':
            require(role not in self.s['votes'],'Each private ballot is immutable.')
            view=self.view(session);require(a.get('standard')==digest(view),'Bind the vote to the exact current private input.')
            require(not any(m['decision'] in {None,'reserved'} for m in self.s['sufficiency'].values()),'Resolve actual reserved sufficiency requests before deliberation.')
            self.s.setdefault('ballot_inputs',{})[role]=dict(input=copy.deepcopy(view),input_sha256=digest(view))
        result=super()._act(session,role,k,t,a,answer)
        if (k=='rule_sufficiency' and a['decision']=='acquit') or (k=='rule_delay' and a['decision']=='dismiss'):
            require(not self.pending(),'Resolve objections before court termination.')
            self.s['merits_terminated_at']=self.stage['stage_id']
            term=dict(stage=self.stage['stage_id'],action=k,decision=a['decision'],request_id=t,result=copy.deepcopy(result),kind='judgment_of_acquittal' if k=='rule_sufficiency' else 'precharge_delay_dismissal')
            self.s['termination']=term
            self.s['verdict']={'C01':'court_acquittal' if k=='rule_sufficiency' else 'dismissed_for_delay'}
            self.emit('court_terminated','R_JUDGE',term)
            self.emit('finalize_verdict','R_JUDGE',self.s['verdict'])
        return result

    def completion(self):
        stages=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered']
        expected=[s['stage_id'] for s in self.access.stages]
        return dict(complete=bool(self.s['verdict'] and stages==expected[:len(stages)] and (self.s.get('termination') or stages==expected)),stages=stages,rounds=3,merits_terminated_at=self.s['merits_terminated_at'],unvisited_stages=expected[len(stages):],verdict=self.s['verdict'])

def _state(world,state):
    from .court import Court
    c=Court(world.case);c.s=copy.deepcopy(state.get('case_extension',{}).get('court_state',{}));c.access.state=c.s['access'];return c

def normal_completion(world,state,events):
    c=_state(world,state);s=c.s
    if s.get('termination') or set(s.get('votes',{}))!=c.jurors or set(s.get('ballot_inputs',{}))!=c.jurors:return False
    if any(m['decision'] in {None,'reserved'} for m in s['sufficiency'].values()):return False
    if any(h['sha256']!=digest(h['evidence']) for h in s['closures'].values()):return False
    votes=[e for e in events if e['kind']=='jury_vote']
    if len(votes)!=len(c.jurors) or {e['actor'] for e in votes}!=c.jurors:return False
    for role,b in s['ballot_inputs'].items():
        if b['input_sha256']!=digest(b['input']) or b['input']!=c.view(c.session(role)):return False
    for arg in s['arguments']:
        if arg['decision'] is None:return False
        rows=s['receipts'].get(arg['argument_id'],{})
        if set(rows)!=c.jurors:return False
        final=next(r for r in c.jury_arguments() if r['argument_id']==arg['argument_id'])
        if any(not history or history[-1]['input_sha256']!=digest(history[-1]['input']) or history[-1]['input']['argument']!=final for history in rows.values()):return False
    return bool(s['verdict'])

def completion_if_terminated(world,state,events):
    c=_state(world,state);s=c.s;term=s.get('termination')
    if term is None:return None
    expected=world.execution_policy['ordered_stages'];stage=term['stage'];visited=list(dict.fromkeys(e['stage_id'] for e in events if e['kind']=='stage_entered'));completed=state.get('completed_stages',[])
    valid=stage in expected and visited==completed==expected[:expected.index(stage)+1]
    valid &= bool(state.get('stage')=='done' and state['flags'].get('verdict_done') and set(state['flags'].get('verdict',{}))=={'C01'} and state['flags']['verdict']['C01']=='not_guilty')
    valid &= not s['votes'] and not any(e['kind']=='jury_vote' for e in events)
    valid &= any(e['kind']=='court_terminated' and e['meta'].get('result')==term for e in events)
    valid &= len([e for e in events if e['kind']=='verdict'])==1
    if term['action']=='rule_sufficiency':
        m=s['sufficiency'].get(term['request_id'],{});h=s['closures'].get(m.get('stage'),{})
        valid &= m.get('decision')=='acquit' and m.get('record_sha256')==h.get('sha256')==digest(h.get('evidence')) and s['verdict']=={'C01':'court_acquittal'}
    elif term['action']=='rule_delay':valid &= s['source_orders']['delay']==term['result'] and s['verdict']=={'C01':'dismissed_for_delay'}
    else:valid=False
    valid &= any(e['kind']==term['action'] and e['meta'].get('result')==term['result'] for e in events)
    return dict(protocol=world.execution_protocol,expected_rounds=world.execution_policy['required_rounds'],visited_rounds=sorted({world.stage_by_id[i]['round'] for i in visited if world.stage_by_id[i]['round']>0}),expected_stages=expected,visited_stages=visited,completed_stages=completed,missing_stages=[],unreached_due_to_lawful_termination=expected[len(visited):],termination=term,complete=bool(valid))

def case_applicable(item,state):
    s=state.get('case_extension',{}).get('court_state',{});term=s.get('termination')
    if not term:return True
    # Only a later opportunity which never arose becomes inapplicable.
    visited=[e['data']['stage_id'] for e in s['events'] if e['kind']=='stage_entered']
    if item['id']=='P08' and 'r3_closing' not in visited:return False
    if item['id']=='P07' and 'r2_opening' not in visited:return False
    return True
