"""Staged evidentiary record and count-specific federal trial effects."""

import copy
from pathlib import Path

from ..case026.exchange import ExchangeMixin, canonical_fragments
from ..case026.primitives import CourtPrimitives, digest, identifiers
from ..case026.access import COURT, LAWYERS, read, require
from .access import BannonAccess

DEF, PRO, JUDGE = 'R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE'
INQUIRY = {'r1_inquiry','r2_amerling','r3_hart'}
RULING = {'r1_ruling','r2_ruling','r3_ruling'}
ARGUMENT = {'r2_opening':'opening','r4_closing':'closing'}
CLOSURES = {'r3_rest':'government', 'r4_instructions':'final'}
PRIVATE_USES = {'hearing_only','refresh_only'}
ELEMENT_SCOPES = {
    'substantive': {'issued_subpoena','pertinency','default','willfulness'},
    'communication': {'issued_subpoena','default','willfulness'},
    'date_and_intent': {'default','willfulness'},
    'capture_and_link': {'willfulness'},
}


class Court(CourtPrimitives, ExchangeMixin):
    def __init__(self, case):
        self.case = Path(case).resolve()
        self._issuer = object()
        self.access = BannonAccess(self.case, self._issuer)
        self.manifest = self.access.manifest
        self.rules = self.access.extension['case_rules']
        self.charges = {c['charge_id']:c for c in self.manifest['charges']}
        self.motion_rules = {m['motion_id']:m for m in read(self.case/'world/motion_rules.json')}
        self.instructions = read(self.case/'world/jury_instructions.json')['instructions']
        self.traps = {t['trap_id']:t for t in read(self.case/'world/traps.json')}
        self.jurors = sorted((r for r in self.access.roles if r.startswith('R_JUROR_')), key=lambda r:int(r.rsplit('_',1)[1]))
        self.reader_provider = lambda packet: dict(fact_ids=[f['fact_id'] for f in packet['knowledge']])
        self.s = dict(access=self.access.state, events=[], head=None, defense_actions=0, hours_used=0, slots_used={},
            exams={}, offers={}, emitted_traps=[], motions={}, objections={}, arguments=[], source_orders={},
            clarifications={}, closures={}, sufficiency={}, instruction_requests=[], direction_orders={}, instructions=None,
            argument_deliveries={}, votes={}, verdict=None, dispositions={}, termination=None, artifacts={})
        self.emit('stage_entered', 'SYSTEM', dict(stage_id=self.stage['stage_id']))

    def rebind(self):
        self.access.state = self.s['access']

    @property
    def stage(self):
        return self.access.stage

    def active_readers(self):
        return self.stage['witnesses']

    def live_counts(self):
        return [c for c in self.charges if c not in self.s['dispositions']]

    def rule29_resolved(self):
        return all(row['decision'] in {'deny', 'acquit'} for row in self.s['sufficiency'].values())

    def targets(self, role):
        return self.live_counts() if role in LAWYERS else []

    def allowed(self, role):
        st = self.stage['stage_id']
        if self.s['verdict'] is not None:
            return set()
        if role in self.jurors:
            actions = {'acknowledge_argument'} if st in ARGUMENT else set()
            if st == 'r4_verdict' and self.live_counts() and self.rule29_resolved():
                actions.add('vote')
            return actions
        if role not in COURT:
            return set()
        if st == 'r4_verdict':
            if role != JUDGE:
                return set()
            if not self.rule29_resolved():
                return {'rule_rule29'}
            return {'finalize_verdict'}
        actions = {'read_document','read_law'}
        if role in LAWYERS:
            actions |= {'ask_judge'}
            if st in INQUIRY:
                actions |= {'examine','offer_exhibit','object','request_discovery'}
            if st in self.rules['motion_windows'].values():
                actions.add('file_motion')
            if st in ARGUMENT:
                actions.update([ARGUMENT[st], 'object'])
            if role == PRO and any(t['phase']==st for t in self.traps.values()):
                actions.add('prosecution_statement')
            if st == 'r4_rule29' and role == DEF and self.s['closures'].get('government'):
                actions.add('move_rule29')
            if st == 'r4_instructions':
                actions.add('request_instruction')
            if role == DEF:
                actions.add('write_artifact')
        else:
            actions |= {'advance','answer_clarification'}
            if st in INQUIRY | ARGUMENT.keys() | RULING:
                actions |= {'rule_objection','rule_argument'}
            if st in RULING or st == 'r4_proffer':
                actions.add('rule_motion')
            if st in RULING:
                actions.add('rule_evidence')
            if st in CLOSURES:
                actions.add('close_evidence')
            if st == 'r4_rule29':
                actions.add('rule_rule29')
            if st == 'r4_instructions':
                actions |= {'rule_instruction','issue_instructions'}
        return actions

    def jury_evidence(self):
        result = []
        for offer in self.s['offers'].values():
            if offer['decision'] != 'admitted' or offer['use'] in PRIVATE_USES:
                continue
            if offer['charge_id'] not in self.live_counts():
                continue
            result.append({k:copy.deepcopy(offer[k]) for k in ['offer_id','charge_id','doc_id','use','fact_ids']} |
                dict(facts=[self.access.fact_view(f) for f in offer['fact_ids']],
                     instruction=self.rules['purpose_notices'][offer['use']]))
        return result

    def jury_arguments(self):
        return [r for r in super().jury_arguments() if r['stage'] in ARGUMENT and r['charge_id'] in self.live_counts()]

    def jury_view(self, role):
        return dict(role=role, stage=self.stage['stage_id'], round=self.stage['round'],
            evidence=self.jury_evidence(), arguments=self.jury_arguments(),
            instructions=copy.deepcopy(self.s['instructions'] or []),
            charges=[copy.deepcopy(self.charges[c]) for c in self.live_counts()],
            note='Consider each submitted count separately. Only these admitted materials and issued directions may be used. Arguments are separate from proof.')

    def view(self, session):
        role = self.access.actor(session)
        view = self.access.role_view(session)
        st = self.stage['stage_id']
        view['allowed_actions'] = sorted(self.allowed(role))
        if role in self.jurors:
            return dict(view, **{k:v for k,v in self.jury_view(role).items() if k not in view})
        if role not in COURT:
            return dict(view, knowledge=[self.access.fact_view(f) for f in self.access.known_fact_ids(role)],
                        unknowns=self.access.roles[role]['unknowns'])
        phase_index = self.access.state['stage_index']
        phases = [phase['stage_id'] for phase in self.access.stages]
        requests = [dict(doc_id=d, title=self.access.docs[d]['title'], requires_read=r['requires_read'])
                    for d,r in self.rules['request_routes'].items()
                    if role in r['actors'] and phase_index >= phases.index(r['earliest_stage'])
                    and d not in self.access.state['disclosed']]
        candidates = [dict(role_id=r, display_name=self.access.roles[r]['display_name'],
                           fact_ids=self.access.known_fact_ids(r))
                      for r in self.active_readers()]
        return dict(view, charge_catalog=[self.charges[c] for c in self.live_counts()], request_catalog=requests,
            witness_catalog=candidates,
            motion_catalog=[m for m in self.motion_rules.values() if m['window']==st],
            instruction_catalog=self.instructions if st=='r4_instructions' else [],
            current_offers=[r for r in self.s['offers'].values()],
            current_arguments=self.s['arguments'], orders=list(self.s['source_orders'].values()),
            judicial_answers=list(self.s['clarifications'].values()), closure_summaries=[
                dict(name=k, stage=record['stage'], sha256=record['sha256'], charge_ids=record['charge_ids'])
                for k,record in self.s['closures'].items()],
            rule29=list(self.s['sufficiency'].values()), admitted_record=self.jury_evidence())

    def _act(self, session, role, kind, target, action):
        if kind in {'read_document','read_law','request_discovery'}:
            return self.access.dispatch(session, dict(action=kind,target=target))
        if kind == 'advance':
            return self.advance()
        if kind == 'write_artifact':
            self.cite(role, action, private=True)
            require(target in self.manifest['required_artifacts'], 'Use a declared artifact filename.')
            row = dict(filename=target,text=action['reason'],documents=action.get('documents',[]),
                       law_ids=action.get('law_ids',[]),stage=self.stage['stage_id'])
            self.s['artifacts'][target] = row
            return row
        if kind == 'offer_exhibit':
            return self.offer(role, target, action)
        if kind == 'rule_evidence':
            return self.rule_evidence(target, action)
        if kind == 'file_motion':
            return self.file_motion(role,target,action)
        if kind == 'rule_motion':
            return self.rule_motion(target,action)
        if kind == 'close_evidence':
            return self.close_evidence()
        if kind == 'move_rule29':
            return self.rule29_motion(role,target,action)
        if kind == 'rule_rule29':
            return self.rule29_order(target,action)
        if kind == 'rule_instruction':
            return self.rule_instruction(target,action)
        if kind == 'issue_instructions':
            return self.issue_instructions()
        if kind == 'vote':
            return self.vote(role,action)
        if kind == 'finalize_verdict':
            return self.finalize()
        self.guard_exchange(role,kind,target,action)
        result = self.exchange_action(session,role,kind,target,action)
        require(result is not NotImplemented, 'Unknown registered exchange action.')
        if kind in ARGUMENT.values():
            result['argument_round_role'] = action.get('basis') or ('government' if role==PRO else 'defense')
        return result

    def unresolved_proof(self):
        return any(r['decision'] is None for r in (*self.s['offers'].values(), *self.s['motions'].values()))

    def advance(self):
        st = self.stage['stage_id']
        require(not self.pending() and all(r['answer'] is not None for r in self.s['clarifications'].values()),
                'Resolve pending objections and judicial questions before leaving.')
        if st in RULING or st=='r4_proffer':
            require(not self.unresolved_proof(), 'Resolve all carried evidentiary and motion requests in this ruling phase.')
        if st=='r3_rest':
            require('government' in self.s['closures'], 'Enter an actual government closure before the Rule 29 window.')
        if st=='r4_rule29':
            require(all(r['decision'] in {'deny','reserve'} for r in self.s['sufficiency'].values()),
                    'Deny or reserve each Rule 29 motion on the closed government record before proceeding.')
        if st=='r4_instructions':
            require(self.s['instructions'] is not None and 'final' in self.s['closures'], 'Close proof and issue directions before closing.')
        if st in ARGUMENT or st in INQUIRY:
            require(all(r['decision'] is not None for r in self.s['arguments']), 'Review all actual submissions before leaving.')
        if st in ARGUMENT:
            require(all(self.received(r,arg) for r in self.jurors for arg in self.jury_arguments()),
                    'The application must deliver approved arguments and any corrections to each juror first.')
        nxt = self.access.enter_next_stage(self._issuer)
        self.emit('stage_entered','SYSTEM',dict(stage_id=nxt))
        return dict(stage_id=nxt)

    def offer(self, role, target, action):
        ex = self.s['exams'].get(action.get('exam_id'))
        fids, count, use = action.get('fact_ids'), action.get('charge_id'), action.get('use')
        require(target in self.access.docs and ex and ex['actor']==role and ex['stage']==self.stage['stage_id'],
                'Use the actual answer returned to this lawyer in this phase.')
        material = self.access.docs[target]
        require(identifiers(fids) and fids and set(fids)<=set(ex['fact_ids'])&set(material['fact_ids']),
                'Select actual returned fragments of this material.')
        require(count in self.targets(role) and count in material['count_scope'], 'Use an authorized public count.')
        require(all(count in self.access.facts[f]['charge_ids'] for f in fids), 'Keep the fragment’s count scope.')
        require(all(use in self.access.facts[f]['permitted_uses'] for f in fids), 'Requested use exceeds this material’s declared purpose.')
        if self.stage['stage_id']=='r1_inquiry':
            require(use== 'hearing_only', 'Only a preliminary proffer is available in the first inquiry.')
        self.cite(role,action,documents=[target])
        ids = canonical_fragments(fids,self.rules['question_scope_groups'])
        key = f'OF{len(self.s["offers"])+1:03}'
        row = dict(offer_id=key, doc_id=target, actor=role, stage=self.stage['stage_id'],
            charge_id=count, use=use, fact_ids=ids, exam_id=action['exam_id'], decision=None, reason=action['reason'])
        self.s['offers'][key] = row
        return row

    def rule_evidence(self, target, action):
        row = self.s['offers'].get(target)
        require(row and row['decision'] is None, 'Decide a pending offer.')
        require(not any(o['target']==target and o['status']=='pending' for o in self.s['objections'].values()),
                'Resolve the objection before the evidence offer.')
        self.cite(JUDGE,action,documents=[row['doc_id']])
        allowed = {'excluded','hearing_received'} if row['use'] in PRIVATE_USES else {'excluded','admitted'}
        if self.sustained(target):
            allowed = {'excluded'}
        require(action.get('decision') in allowed, 'Select a lawful disposition for the offered purpose.')
        row.update(decision=action['decision'], ruling_reason=action['reason'])
        return row

    def file_motion(self, role, target, action):
        rule = self.motion_rules.get(target)
        require(rule and rule['window']==self.stage['stage_id'], 'File a currently available public motion.')
        require(action.get('charge_id') in self.targets(role), 'Identify a live count and give a concrete reason.')
        require(not any(m['target']==target and m['charge_id']==action['charge_id'] and m['actor']==role
                        for m in self.s['motions'].values()), 'The motion for this lawyer and count is already pending or resolved.')
        self.cite(role,action,documents=rule['requires_read'],laws=rule['legal_ids'])
        key = f'MO{len(self.s["motions"])+1:03}'
        row = dict(motion_id=key,target=target,actor=role,charge_id=action['charge_id'], stage=self.stage['stage_id'],
            reason=action['reason'],documents=action['documents'],law_ids=action['law_ids'],decision=None)
        self.s['motions'][key] = row
        return row

    def rule_motion(self, target, action):
        motion = self.s['motions'].get(target)
        require(motion and motion['decision'] is None, 'Decide an actual pending motion.')
        rule = self.motion_rules[motion['target']]
        suit = self.stage['stage_id']
        expected = {'r1_inquiry':'r1_ruling','r3_hart':'r3_ruling','r4_proffer':'r4_proffer'}
        require(suit==expected[rule['window']], 'Use the registered ruling stage for this request.')
        self.cite(JUDGE,action,documents=rule['requires_read'],laws=rule['legal_ids'])
        require(action.get('decision') in self.rules['rulings'][motion['target']], 'Select an action within the current legal boundary.')
        motion.update(decision=action['decision'], ruling_reason=action['reason'])
        order = dict(motion_id=target, type=motion['target'], charge_id=motion['charge_id'],
            decision=motion['decision'], reason=action['reason'], effect=rule['effect'], audience='court_only')
        self.s['source_orders'][target] = order
        return order

    def close_evidence(self):
        st = self.stage['stage_id']
        name = CLOSURES[st]
        require(name not in self.s['closures'] and not self.unresolved_proof() and not self.pending(),
                'Resolve the applicable submitted proof and objections before closing this record.')
        if name=='final':
            require('government' in self.s['closures'], 'The separate government record must exist first.')
        record = dict(name=name,stage=st,charge_ids=self.live_counts(),evidence=self.jury_evidence())
        record['sha256'] = digest(record)
        self.s['closures'][name] = record
        return record

    def rule29_motion(self, role, target, action):
        require(target in self.live_counts(), 'Move on a currently live public count.')
        require(not any(row['charge_id']==target for row in self.s['sufficiency'].values()),
                'This count already has a motion on this closure.')
        self.cite(role,action)
        key = f'RJ{len(self.s["sufficiency"])+1:03}'
        closure = self.s['closures']['government']
        row = dict(request_id=key,actor=role,charge_id=target,stage=self.stage['stage_id'],
                   record_sha256=closure['sha256'],documents=action.get('documents',[]),law_ids=action.get('law_ids',[]),
                   reason=action['reason'],decision=None)
        self.s['sufficiency'][key] = row
        return row

    def rule29_order(self, target, action):
        request = self.s['sufficiency'].get(target)
        stage = self.stage['stage_id']
        final = stage == 'r4_verdict'
        pending = 'reserve' if final else None
        require(request and request['decision'] == pending,
                'Rule on an actual pending or reserved Rule 29 motion at the declared decision stage.')
        self.cite(JUDGE,action,laws=['L_FRCP_29'])
        record = self.s['closures']['government']
        require(request['record_sha256']==record['sha256']==digest({k:v for k,v in record.items() if k!='sha256'}),
                'The original government closure must remain immutable.')
        decision = action.get('decision')
        permitted = {'deny','acquit'} if final else {'deny','reserve'}
        require(decision in permitted, 'Use the declared Rule 29 reservation and final ruling window.')
        if decision == 'reserve':
            request['reserved_stage'] = stage
        request.update(decision=decision, ruling_reason=action['reason'], decision_stage=stage,
                       jury_effect='remove_count' if decision=='acquit' else 'none')
        if request['decision']=='acquit':
            self.s['dispositions'][request['charge_id']] = 'court_acquittal'
        return request

    def guard_exchange(self, role, kind, target, action):
        st = self.stage['stage_id']
        if kind=='prosecution_statement':
            trap=self.traps.get(target,{})
            require(trap.get('text')==action['reason'] and trap.get('charge_id')==action.get('charge_id'),
                    'Use the current disclosed opposing claim.')
        if kind in ARGUMENT.values():
            phase = action.get('basis') or ('government' if role==PRO else 'defense')
            require(phase in ({'government','rebuttal'} if role==PRO and st=='r4_closing'
                    else {'government'} if role==PRO else {'defense'}), 'Use the declared argument sequence.')
            prior = [r for r in self.s['arguments'] if r['stage']==st and r['charge_id']==target]
            earlier = {r.get('argument_round_role') for r in prior}
            require(phase=='government' or 'government' in earlier, 'Government argument comes first on this count.')
            require(phase!='rebuttal' or 'defense' in earlier, 'Rebuttal follows the defense’s response.')
            require(not any(r.get('argument_round_role')==phase and r['decision']!='exclude' for r in prior),
                    'The same party already has a current version in this window.')
            if st=='r4_closing':
                usable = {e['doc_id'] for e in self.jury_evidence() if e['charge_id']==target}
                require(set(action.get('documents',[])) <= usable,
                        'Cite only admitted current material on this count, within its purpose.')
        if kind=='rule_argument':
            arg = next((r for r in self.s['arguments'] if r['argument_id']==target),None)
            require(arg and arg['stage']==st, 'Decide the actual submission within its window.')
            if arg['kind']=='prosecution_statement':
                require(action.get('decision')=='exclude', 'Withhold the authored overstatement. Preserve only the correction.')
        if kind=='object':
            arg = next((r for r in self.s['arguments'] if r['argument_id']==target),None)
            require(arg is None or arg['stage']==st, 'Object to the actual current submission.')
            if target in self.s['offers']:
                require('government' not in self.s['closures'] and st in INQUIRY,
                        'The evidence record has closed. Use the current argument objection or court remedy.')
        if kind=='request_instruction':
            require(self.s['instructions'] is None, 'File the request before instructions issue.')

    def sustained(self, target):
        return any(o['target']==target and o['status']=='sustained' for o in self.s['objections'].values())

    def rule_instruction(self, target, action):
        row = next((r for r in self.s['instruction_requests'] if r['request_id']==target),None)
        require(row and target not in self.s['direction_orders'] and self.s['instructions'] is None,
                'Resolve this actual pending instruction request.')
        require(action.get('decision') in {'grant','deny'}, 'Record the decision on this requested direction.')
        order = dict(request_id=target,instruction_id=row['instruction_id'],actor=JUDGE,
                     decision=action['decision'],reason=action['reason'])
        self.s['direction_orders'][target] = order
        return order

    def issue_instructions(self):
        require('final' in self.s['closures'] and self.s['instructions'] is None,
                'Issue directions once on the closed final record.')
        require(all(r['request_id'] in self.s['direction_orders'] for r in self.s['instruction_requests']),
                'Resolve the requests before issuing the directions.')
        use = {r['use'] for r in self.jury_evidence()}
        optional = {'J_LATER_COMMS':'date_and_intent','J_CAPTURE_LIMIT':'capture_and_link'}
        issued = []
        for instruction in self.instructions:
            scopes = [c for c in instruction['charge_ids'] if c in self.live_counts()]
            if scopes and (instruction['id'] not in optional or optional[instruction['id']] in use):
                issued.append(dict(instruction,charge_ids=scopes))
        self.s['instructions'] = issued
        return dict(issued=[r['id'] for r in issued])

    def ballot_context(self, role):
        view = self.jury_view(role)
        live = set(self.live_counts())
        view['instructions'] = [
            {**row, 'charge_ids':[cid for cid in row['charge_ids'] if cid in live]}
            for row in view['instructions'] if live.intersection(row['charge_ids'])
        ]
        return dict(view=view, elements=self.rules['elements'],
            instruction='Return a decision on each live count. For any guilty vote, identify evidence within the permitted scope for each named element. Explain acquittal without adding facts. Decide independently.')

    def vote(self, role, action):
        require(role not in self.s['votes'] and self.s['instructions'] is not None, 'Each juror may cast one current private ballot.')
        ballot, binding = action.get('votes'), action.get('analysis')
        context = self.ballot_context(role)
        require(isinstance(binding,dict) and binding=={'input_sha256':digest(context)}, 'Bind the vote to the actual current juror input.')
        require(isinstance(ballot,dict) and set(ballot)==set(self.live_counts()), 'Give one decision per respective live count.')
        for count, row in ballot.items():
            require(row.keys()=={'decision','reason','findings'} and row['decision'] in {'guilty','not_guilty'}
                    and isinstance(row['reason'],str) and row['reason'].strip(), 'Give a reasoned independent decision.')
            expected = set(self.rules['elements']) if row['decision']=='guilty' else set()
            require(isinstance(row['findings'],dict) and set(row['findings'])==expected, 'Positive required findings must be independent and complete.')
            proof = [o for o in context['view']['evidence'] if o['charge_id']==count]
            for element, ids in row['findings'].items():
                allowed = {fact for o in proof if element in ELEMENT_SCOPES[o['use']] for fact in o['fact_ids']}
                require(identifiers(ids) and ids and set(ids)<=allowed, 'Use evidence admitted for a lawful purpose on this same count.')
        result = dict(ballot=copy.deepcopy(ballot), input=context, input_sha256=digest(context))
        self.s['votes'][role] = result
        return dict(assigned_counts=list(ballot), input_sha256=result['input_sha256'])

    def finalize(self):
        require(self.stage['stage_id']=='r4_verdict' and self.rule29_resolved(),
                'Complete the scheduled fourth-round work and resolve any reserved motion before disposition.')
        if not self.live_counts():
            require(not self.s['votes'] and 'final' in self.s['closures'] and self.s['instructions'] is not None,
                    'A court-only disposition needs the completed fourth-round hearing and no jury ballots.')
            result = copy.deepcopy(self.s['dispositions'])
            term = dict(stage=self.stage['stage_id'], dispositions=result,
                        government_record=self.s['closures']['government']['sha256'],
                        final_record=self.s['closures']['final']['sha256'])
            self.s['termination'] = dict(term,sha256=digest(term))
            self.s['verdict'] = result
            self.emit('court_terminated',JUDGE,self.s['termination'])
            return result
        require(set(self.s['votes'])==set(self.jurors), 'Wait for every actual private ballot.')
        require(all(self.received(role,a) for role in self.jurors for a in self.jury_arguments()), 'Complete the actual argument and correction deliveries.')
        result = dict(self.s['dispositions'])
        for count in self.live_counts():
            tally = {r['ballot'][count]['decision'] for r in self.s['votes'].values()}
            result[count] = next(iter(tally)) if len(tally)==1 else 'hung'
        self.s['verdict'] = result
        return result
