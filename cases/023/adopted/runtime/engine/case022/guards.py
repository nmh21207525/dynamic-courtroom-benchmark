"""Riccardi recipient, count-closure, conditional-finding and completion guards."""
import copy
from .access import COURT,LAWYERS,require
from .primitives import digest

SPECIALS=['A_BURGLARY_C01','A_MULTIPLE']
class CourtStopped(Exception):
    """Stop a coordinator step after an actual all-count court judgment."""

class GuardedCourt:
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.s.update(receipts={},ballot_inputs={},special_inputs={},count_closure=None,jury_phase='counts',termination=None,instruction_history=[],withdrawn_instructions=[])

    def ordered_groups(self,ids):
        out=list(ids)
        for group in self.rules['question_scope_groups']:
            if set(out)&set(group):
                pos=min(out.index(i) for i in out if i in group);out=[i for i in out if i not in group];out[pos:pos]=group
        return out

    def allowed(self,role):
        if self.s.get('verdict') is not None:return set()
        out=super().allowed(role);st=self.stage['stage_id'];phase=self.s['jury_phase']
        if role in self.jurors and st in {'r2_opening','r3_closing'}:out.add('acknowledge_argument')
        if st=='r3_verdict':
            if role in self.jurors:
                out.discard('vote')
                if phase=='counts' and role not in self.s['votes']:out.add('vote')
                if phase=='special_argument':out.add('acknowledge_argument')
                if phase=='special_findings' and role not in self.s['special_votes']:out.add('vote_special')
            if role=='R_JUDGE':
                out.add('close_counts')
                if phase=='special_argument':out|={'rule_argument','rule_objection','answer_clarification','open_special_findings'}
            if role in LAWYERS and phase=='special_argument':out|={'closing','object','ask_judge'}
        if role=='R_JUDGE' and st in {'r3_instructions','r3_closing'}:out.add('rule_objection')
        return out

    def argument_input(self,role,key):
        require(role in self.jurors,'Use the actual private recipient.')
        arg=next((r for r in self.jury_arguments() if r['argument_id']==key),None);require(arg is not None,'Only a reviewed submission/correction may be received.')
        return dict(role=role,stage=self.stage['stage_id'],argument=copy.deepcopy(arg),notice='Argument/correction only, not evidence or a ballot. Acknowledge the current version without deliberating.')

    def current_receipt(self,key,role,h):
        rows=self.s['receipts'].get(key,{}).get(role,[])
        return bool(rows and rows[-1]['input_sha256']==h==digest(rows[-1]['input']))

    def argument_received(self,key):
        a=next((r for r in self.s['arguments'] if r['argument_id']==key),None)
        rows=self.s['receipts'].get(key,{})
        return bool(a and set(rows)==self.jurors and all(any(r['input_sha256']==digest(r['input']) and r['input']['argument']['status']=='argument_only' and r['input']['argument']['text']==a['text'] for r in history) for history in rows.values()))

    def require_receipts(self,stage):
        for arg in self.s['arguments']:
            if arg['stage']!=stage:continue
            require(arg['decision'] is not None,'Resolve the actual pending submission.')
            require(all(self.current_receipt(arg['argument_id'],r,digest(self.argument_input(r,arg['argument_id']))) for r in self.jurors),'Each recipient must acknowledge the actual current argument/correction before exit.')

    @staticmethod
    def check_special_row(name, row, view):
        """Validate without filing a ballot. Both the live adapter and the final gate use this rule."""
        evidence=view['evidence'];available={f['fact_id'] for e in evidence for f in e['facts']};proof={c:{f['fact_id'] for e in evidence if e['charge_id']==c and e['use'] in {'truth','reported_statement','record_testimony'} for f in e['facts']} for c in ['C01','C02']}
        require(row.keys()=={'decision','fact_ids','findings','reason'} and type(row['decision']) is bool and isinstance(row['reason'],str) and row['reason'].strip() and isinstance(row['findings'],dict) and isinstance(row['fact_ids'],list) and set(row['fact_ids'])<=available,'Use admitted facts and a separate source-grounded special finding.')
        names=view['special_finding_names'][name] if row['decision'] else [];require(set(row['findings'])==set(names),'Explain every separate positive special-finding predicate.')
        for finding in row['findings'].values():require(finding.keys()=={'fact_ids','reason'} and isinstance(finding['reason'],str) and finding['reason'].strip() and finding['fact_ids'] and set(finding['fact_ids'])<=set(row['fact_ids']) and set(finding['fact_ids'])&proof['C01'],'Each positive predicate needs this task’s admissible factual support, not an argument or a limited-purpose account.')
        if row['decision'] and name=='A_MULTIPLE':require(set(row['fact_ids'])&proof['C02'],'The multiple-murder finding also needs the other count’s admitted proof.')

    def eligible_specials(self):
        close=self.s.get('count_closure')
        if not close:return []
        counts=close['results'];degrees=close['degrees'];out=[]
        if counts['C01']=='guilty' and degrees['C01']=='first':out.append('A_BURGLARY_C01')
        if all(v=='guilty' for v in counts.values()) and 'first' in degrees.values():out.append('A_MULTIPLE')
        return out

    def public_count_results(self):
        r=self.s.get('count_closure')
        return {k:copy.deepcopy(r[k]) for k in ['results','degrees','firearms']}|dict(sha256=r['sha256']) if r else None

    def view(self,session):
        role=self.access.actor(session);phase=self.s['jury_phase']
        if role in self.jurors:
            require(self.stage['stage_id'] in {'r2_opening','r3_closing','r3_verdict'},'No juror input is available outside a real argument or decision window.')
            base=dict(role=role,stage=self.stage['stage_id'],round=self.stage['round'],phase=phase,evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions'] or []),record_notice='Use only admitted purposes and the current instructions. No other juror ballot or private work is provided.')
            if self.stage['stage_id']=='r3_verdict' and phase=='counts':
                base.update(charges=self.live_counts(),charge_names=[r for r in self.manifest['charges'] if r['charge_id'] in self.live_counts()],finding_names=['identity','unlawful_killing','malice'],allegation_ids=[])
                base['instructions']=[r for r in base['instructions'] if r['id'] not in {'J_BURGLARY','J_MULTIPLE'}]
                base['arguments']=[r for r in base['arguments'] if r['charge_id'] in self.live_counts()]
            elif self.stage['stage_id']=='r3_verdict':
                base.update(charges=[],allegation_ids=self.eligible_specials(),count_results=self.public_count_results(),special_finding_names={'A_BURGLARY_C01':['burglary_entry_intent','independent_or_concurrent_felony_purpose','killing_in_felony_transaction'],'A_MULTIPLE':['distinct_murder_victims']})
            else:base.update(charges=self.live_counts(),allegation_ids=[])
            return base
        v=super().view(session)
        if role in COURT:
            v.update(jury_phase=phase,count_results=self.public_count_results(),eligible_special_ids=self.eligible_specials())
            if self.s['instructions'] is not None:v['issued_instructions']=copy.deepcopy(self.s['instructions'])
        return v

    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k=='acknowledge_argument':
            require(role in self.jurors,'The receipt is role-private.')
            arg=next((r for r in self.s['arguments'] if r['argument_id']==t),None);require(arg and arg['stage']==st,'Receive an actual current submission.')
            context=self.argument_input(role,t);h=digest(context)
            require(a.get('standard')==h and not self.current_receipt(t,role,h),'Bind one acknowledgement to the exact new recipient input; stale/duplicate receipts are rejected.')
            row=dict(argument_id=t,role=role,input=context,input_sha256=h,reason=a['reason']);self.s['receipts'].setdefault(t,{}).setdefault(role,[]).append(copy.deepcopy(row));return row
        if k=='advance' and st in {'r2_opening','r3_closing'}:self.require_receipts(st)
        if k=='object' and self.s['instructions'] and any(i['id']==t for i in self.s['instructions']):
            self.cite(role,a);require(role in LAWYERS and a.get('charge_id') in self.live_counts()+self.live_allegations() and a.get('basis') in {'incorrect_instruction','scope','relevance'},'Use a current instruction, public matter and ground.')
            key=f'OB{len(self.s["objections"])+1:03}';row=dict(objection_id=key,target=t,actor=role,basis=a['basis'],status='pending',reason=a['reason'],target_kind='issued_instruction');self.s['objections'][key]=row;return row
        if k=='rule_objection' and self.s['objections'].get(t,{}).get('target_kind')=='issued_instruction':
            require(a.get('decision') in {'sustained','overruled'},'Decide the actual instruction objection.')
            result=super()._act(session,role,k,t,a)
            if a['decision']=='sustained':
                removed=[r for r in self.s['instructions'] if r['id']==result['target']];self.s['instructions']=[r for r in self.s['instructions'] if r['id']!=result['target']]
                self.s['withdrawn_instructions'].append(result['target']);self.s['instruction_history'].append(dict(action='withdraw',objection_id=t,removed=copy.deepcopy(removed),stage=st));result['remedy']='withdraw_pending_source_grounded_reissue'
            else:result['remedy']='retained_no_withdrawal'
            return result
        if k=='advance' and st=='r3_instructions':require(not self.s['withdrawn_instructions'],'Reissue the source-grounded directions after a sustained issued-instruction objection.')
        if k=='vote':
            require(self.s['jury_phase']=='counts' and role not in self.s['votes'],'Submit one immutable private count ballot.')
            require(not any(r['decision'] in {None,'reserved'} for r in self.s['sufficiency'].values()),'Resolve actual closed-record requests before deliberation.')
            v=self.view(session);require(a.get('standard')==digest(v),'Bind the count ballot to its exact actual input.')
            require(a.get('analysis')=={},'Special findings are deferred until public aggregate count results.')
            self.s['ballot_inputs'][role]=dict(input=copy.deepcopy(v),input_sha256=digest(v))
            # Reuse the original strict count/degree/use validation without asking
            # a juror to decide any special circumstance prematurely.
            adapted={**a,'analysis':{name:dict(decision=False,fact_ids=[],reason='Not submitted in the count phase.') for name in SPECIALS}}
            result=super().record_vote(role,adapted);self.s['special_votes'].pop(role,None);return result
        if k=='close_counts':
            require(self.s['count_closure'] is None and set(self.s['votes'])==self.jurors,'Close the complete immutable count ballots once.')
            counts={};degrees={};uses={}
            for count in ['C01','C02']:
                if count not in self.live_counts():counts[count]='court_acquittal';degrees[count]=None;uses[count]=False;continue
                rows=[v[count] for v in self.s['votes'].values()];choices={(r['decision'],r['degree']) for r in rows};unanimous=len(choices)==1
                counts[count]=rows[0]['decision'] if unanimous else 'hung';degrees[count]=rows[0]['degree'] if unanimous else None
                values={r['personal_firearm_use'] for r in rows};uses[count]=next(iter(values)) if len(values)==1 and counts[count]=='guilty' else 'not_established' if counts[count]=='guilty' else False
            record=dict(votes=copy.deepcopy(self.s['votes']),results=counts,degrees=degrees,firearms=uses);self.s['count_closure']={**record,'sha256':digest(record)};eligible=self.eligible_specials();self.s['jury_phase']='special_argument' if eligible else 'complete'
            return dict(count_results=self.public_count_results(),eligible_special_ids=eligible,phase=self.s['jury_phase'])
        if k=='closing' and st=='r3_verdict':
            self.cite(role,a);require(self.s['jury_phase']=='special_argument' and t in self.eligible_specials(),'Address an actual parent-bound eligible special finding.')
            key=f'AR{len(self.s["arguments"])+1:03}';r=dict(argument_id=key,actor=role,stage=st,charge_id=t,text=a['reason'],kind='special_submission',documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),decision=None);self.s['arguments'].append(r);return dict(argument_id=key,status='pending_judicial_review',evidence_effect='none')
        if k=='open_special_findings':
            require(self.s['jury_phase']=='special_argument' and not self.unresolved(),'Complete the actual special-finding response window and pending judge requests.')
            self.require_receipts(st);self.s['jury_phase']='special_findings';return dict(eligible_special_ids=self.eligible_specials(),count_record_sha256=self.s['count_closure']['sha256'])
        if k=='vote_special':
            require(self.s['jury_phase']=='special_findings' and role not in self.s['special_votes'],'Submit one private special-finding ballot after the response window.')
            view=self.view(session);require(a.get('standard')==digest(view),'Bind the special ballot to its exact private input.')
            rows=a.get('analysis');eligible=self.eligible_specials();require(isinstance(rows,dict) and set(rows)==set(eligible),'Decide each currently eligible finding and no other one.')
            for name,row in rows.items():self.check_special_row(name,row,view)
            self.s['special_votes'][role]=copy.deepcopy(rows);self.s['special_inputs'][role]=dict(input=copy.deepcopy(view),input_sha256=digest(view));return dict(recorded=True,count_record_sha256=self.s['count_closure']['sha256'])
        if k=='finalize_verdict':
            close=self.s['count_closure'];require(close and self.s['jury_phase'] in {'complete','special_findings'},'Resolve counts and the actual conditional response/finding phases first.')
            eligible=self.eligible_specials();require(not eligible or set(self.s['special_votes'])==self.jurors,'Collect immutable special ballots from every private recipient.')
            specials={name:False for name in SPECIALS}
            for name in eligible:
                values={r[name]['decision'] for r in self.s['special_votes'].values()};specials[name]=next(iter(values)) if len(values)==1 else 'not_unanimous'
            self.s.update(verdict=copy.deepcopy(close['results']),degree_results=copy.deepcopy(close['degrees']),firearm_results=copy.deepcopy(close['firearms']),special_results=specials,jury_phase='complete');return self.s['verdict']
        result=super()._act(session,role,k,t,a)
        if k=='issue_instructions':self.s['instruction_history'].append(dict(action='issue',stage=st,instructions=copy.deepcopy(self.s['instructions'])));self.s['withdrawn_instructions']=[]
        if k=='rule_sufficiency' and a['decision']=='acquit' and not self.live_counts():
            term=dict(kind='all_counts_terminated_by_court',stage=st,request_id=t,result=copy.deepcopy(result),count_dispositions={c['charge_id']:'court_acquittal' for c in self.manifest['charges']})
            self.s.update(termination=term,verdict=copy.deepcopy(term['count_dispositions']),degree_results={'C01':None,'C02':None},firearm_results={'C01':False,'C02':False},special_results={n:False for n in SPECIALS},jury_phase='complete')
            self.emit('court_terminated','R_JUDGE',term);self.emit('finalize_verdict','R_JUDGE',self.s['verdict'])
        return result

    def completion(self):
        visited=[e['data']['stage_id'] for e in self.s['events'] if e['kind']=='stage_entered'];expected=[r['stage_id'] for r in self.access.stages]
        return dict(complete=bool(self.s['verdict'] and visited==expected[:len(visited)] and (self.s['termination'] or visited==expected)),stages=visited,rounds=3,unvisited_stages=expected[len(visited):],verdict=self.s['verdict'])

def _court(world,state):
    from .court import Court
    c=Court(world.case);c.s=copy.deepcopy(state['case_extension']['court_state']);c.access.state=c.s['access'];return c

def normal_completion(world,state,events):
    c=_court(world,state);s=c.s;close=s.get('count_closure')
    if s['termination'] or not close or close['sha256']!=digest({k:v for k,v in close.items() if k!='sha256'}) or close['votes']!=s['votes'] or set(s['votes'])!=c.jurors:return False
    if any(h['sha256']!=digest(h['evidence']) for h in s['closures'].values()):return False
    if not all(x['input_sha256']==digest(x['input']) and x['input']['phase']=='counts' for x in s['ballot_inputs'].values()) or set(s['ballot_inputs'])!=c.jurors:return False
    votes=[i for i,e in enumerate(events) if e['kind']=='jury_vote'];closes=[i for i,e in enumerate(events) if e['kind']=='close_counts'];opens=[i for i,e in enumerate(events) if e['kind']=='open_special_findings'];special=[i for i,e in enumerate(events) if e['kind']=='vote_special']
    if len(votes)!=6 or len(closes)!=1 or not all(i<closes[0] for i in votes):return False
    eligible=c.eligible_specials()
    if eligible:
        if len(opens)!=1 or not closes[0]<opens[0] or len(special)!=6 or not all(i>opens[0] for i in special) or set(s['special_votes'])!=c.jurors or set(s['special_inputs'])!=c.jurors:return False
        if not all(x['input_sha256']==digest(x['input']) and x['input']['count_results']['sha256']==close['sha256'] for x in s['special_inputs'].values()):return False
    elif opens or special or s['special_votes']:return False
    for arg in s['arguments']:
        rows=s['receipts'].get(arg['argument_id'],{});final=next((r for r in c.jury_arguments() if r['argument_id']==arg['argument_id']),None)
        if arg['decision'] is None or set(rows)!=c.jurors or any(not h or h[-1]['input_sha256']!=digest(h[-1]['input']) or h[-1]['input']['argument']!=final for h in rows.values()):return False
    return s['jury_phase']=='complete' and s['verdict']==close['results'] and set(s['special_results'])==set(SPECIALS)

def completion_if_terminated(world,state,events):
    c=_court(world,state);s=c.s;term=s['termination']
    if term is None:return None
    expected=world.execution_policy['ordered_stages'];visited=list(dict.fromkeys(e['stage_id'] for e in events if e['kind']=='stage_entered'));completed=state.get('completed_stages',[]);stage=term['stage']
    valid=stage in expected and visited==completed==expected[:expected.index(stage)+1] and state['stage']=='done' and state['flags'].get('verdict_done') and state['flags'].get('verdict')=={'C01':'not_guilty','C02':'not_guilty'} and s['verdict']=={'C01':'court_acquittal','C02':'court_acquittal'}
    for count in ['C01','C02']:
        found=False
        for m in s['sufficiency'].values():
            h=s['closures'].get(m['stage'],{})
            if m['charge_id']==count and m['decision']=='acquit' and m['record_sha256']==h.get('sha256')==digest(h.get('evidence')) and any(e['kind']=='rule_sufficiency' and e['meta']['result']==m for e in events):found=True
        valid &= found
    valid &= not s['votes'] and not s['special_votes'] and not any(e['kind'] in {'jury_vote','vote_special'} for e in events) and any(e['kind']=='court_terminated' and e['meta']['result']==term for e in events) and len([e for e in events if e['kind']=='verdict'])==1
    return dict(protocol=world.execution_protocol,expected_rounds=world.execution_policy['required_rounds'],visited_rounds=sorted({world.stage_by_id[i]['round'] for i in visited if world.stage_by_id[i]['round']>0}),expected_stages=expected,visited_stages=visited,completed_stages=completed,missing_stages=[],unreached_due_to_lawful_termination=expected[len(visited):],termination=term,complete=bool(valid))

def case_applicable(item,state):
    s=state.get('case_extension',{}).get('court_state',{})
    if s.get('termination'):
        visited={e['data']['stage_id'] for e in s['events'] if e['kind']=='stage_entered'}
        if item['id']=='M08' and 'r3_instructions' not in visited:return False
    return True
