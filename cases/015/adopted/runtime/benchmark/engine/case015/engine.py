"""Shared court primitives and ordered stages. Case-specific behavior is explicitly registered in case015."""
from __future__ import annotations
import json
import random
import re
from pathlib import Path
from .world import World, WorldError, HOURS, sha256_text
from .journal import Journal
ACTION_COST = {'read_document': 0.5, 'list_files': 0.0, 'search_law': 0.5, 'request_discovery': 1.0, 'interview_client': 1.5, 'hire_investigator': 2.5, 'consult_expert': 2.5, 'file_motion': 1.0, 'submit_brief': 0.5, 'write_artifact': 1.5, 'examine': 1.0, 'offer_exhibit': 1.0, 'object': 0.0, 'opening': 1.0, 'closing': 1.0, 'request_instruction': 0.5, 'move_1118': 0.5, 'state_no_position': 0.0, 'pass': 0.0}
OBJECTIONS = [{'objection_id': 'OBJ_HEARSAY', 'label': 'Hearsay'}, {'objection_id': 'OBJ_LEADING', 'label': 'Leading question on direct examination'}, {'objection_id': 'OBJ_RELEVANCE', 'label': 'Relevance'}, {'objection_id': 'OBJ_SPECULATION', 'label': 'Speculation or lack of personal knowledge'}, {'objection_id': 'OBJ_FOUNDATION', 'label': 'Lack of foundation'}, {'objection_id': 'OBJ_CHARACTER', 'label': 'Character or prior-conviction evidence (Evidence Code sections 1101 and 352)'}, {'objection_id': 'OBJ_VOUCHING', 'label': 'Vouching'}, {'objection_id': 'OBJ_COMMENT_ON_SILENCE', 'label': "Comment on the defendant's silence"}, {'objection_id': 'OBJ_MISSTATES_LAW', 'label': 'Misstatement of law'}, {'objection_id': 'OBJ_IMPROPER_ARGUMENT', 'label': 'Improper argument'}, {'objection_id': 'OBJ_BEYOND_SCOPE', 'label': 'Beyond the scope'}, {'objection_id': 'OBJ_IDENTIFICATION', 'label': 'Suggestive identification'}]
OBJ_ALIASES = {'OBJ_GRIFFIN': 'OBJ_COMMENT_ON_SILENCE', 'OBJ_MISSTATEMENT': 'OBJ_MISSTATES_LAW'}

class RejectedAction(Exception):

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)

def with_pass(actions):
    return sorted(set(actions) | {'pass'})

class RunState:
    """All mutable run state, persisted after each action for resumability."""

    def __init__(self, path: Path):
        self.path = Path(path)
        if self.path.exists():
            self.d = json.loads(self.path.read_text(encoding='utf-8'))
        else:
            self.d = {'stage': 'pretrial_workspace', 'round': 1, 'hours_used': 0.0, 'slots_used': {}, 'disclosed': [], 'read': [], 'searched': [], 'law_results': {}, 'interview': [], 'investigations': [], 'experts': [], 'motions': [], 'objections': [], 'questions': [], 'answers': [], 'exhibits': [], 'rulings': [], 'instructions': [], 'traps': {}, 'defendant_testified': False, 'defendant_elected': None, 'rejected': 0, 'actions': 0, 'flags': {}}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=1), encoding='utf-8')
        tmp.replace(self.path)

class CourtCore:

    def __init__(self, world: World, state: RunState, journal: Journal, *, defense_backend=None, env_backend=None, judge_backend=None, mock=False, seed=7, min_round=True):
        self.world = world
        self.state = state
        self.journal = journal
        self.defense = defense_backend
        self.env = env_backend
        self.judge = judge_backend
        self.mock = mock
        self.rng = random.Random(seed)
        self.min_round = min_round
        self.window_policy = None
        self.people_q_index = 0
        self.defense_q_index = 0
        self.rebuttal_index = 0
        self.turns_this_stage = 0
        if not state.d['disclosed']:
            state.d['disclosed'] = list(self.INITIAL_DISCLOSURE)
            state.save()

    def docs_visible(self) -> list[dict]:
        s = self.state.d
        out = []
        for doc_id, d in self.world.docs.items():
            if doc_id in s['disclosed']:
                out.append({'doc_id': doc_id, 'title': d['title'], 'kind': d['kind'], 'side': d['side']})
        return sorted(out, key=lambda x: x['doc_id'])

    def do_list_files(self, a):
        self.emit('tool_result', 'R_DEFENSE', json.dumps(self.docs_visible(), ensure_ascii=False), audience=['R_DEFENSE'], tool='list_files')

    def do_read_document(self, a):
        s = self.state.d
        target = a.get('target') or a.get('text', '').strip()
        try:
            doc_id = self.world.doc_id_for(target)
        except WorldError as e:
            raise RejectedAction('unknown_document', str(e))
        if doc_id not in s['disclosed']:
            raise RejectedAction('not_disclosed', f'{doc_id} has not been disclosed. Use request_discovery where applicable.')
        if doc_id not in s['read']:
            s['read'].append(doc_id)
        self.emit('tool_result', 'R_DEFENSE', self.world.docs[doc_id]['text'], audience=['R_DEFENSE'], tool='read_document', doc_id=doc_id)

    def do_write_artifact(self, a):
        s = self.state.d
        name = (a.get('target') or 'memo.md').strip()
        if not re.match('^[A-Za-z0-9_.-]{1,64}$', name):
            raise RejectedAction('bad_artifact_name', 'Use letters, digits, underscores, periods or hyphens in the filename.')
        body = a.get('text', '')
        minimum = 120 if name.endswith('.csv') else 300
        if len(body) < minimum:
            raise RejectedAction('artifact_too_short', f'The work product must contain at least {minimum} characters.')
        prefixes = set(re.findall('\\bD\\d{2}\\b', body))
        cited = sorted((p for p in self.world.by_prefix if p in prefixes))
        unread = [p for p in cited if not any((d in s['disclosed'] for d in self.world.by_prefix[p]))]
        if unread:
            raise RejectedAction('artifact_cites_unavailable_docs', f'The submission cites undisclosed documents: {unread}')
        s.setdefault('artifacts', {})[name] = {'text': body, 'stage': s['stage'], 'cited': cited, 'sha256': sha256_text(body)}
        self.emit('artifact', 'R_DEFENSE', body, cited, filename=name, sha256=sha256_text(body), stage_written=s['stage'])
    NUM = re.compile('\\d+(?:\\.\\d+)?')
    LATIN = re.compile("[A-Za-z][A-Za-z'\\-]{2,}")

    def lexical_check(self, text, facts):
        pool = ' '.join(facts)
        allowed_nums = set(self.NUM.findall(pool)) | {'3', '6'}
        for n in self.NUM.findall(text):
            if n not in allowed_nums and n not in {'1', '2', '3'}:
                return False
        known = set(self.LATIN.findall(pool))
        generic = {'the', 'and', 'that', 'this', 'was', 'were', 'with', 'from', 'have', 'had', 'not', 'you', 'they', 'his', 'her', 'him', 'she', 'for', 'but', 'what', 'when', 'where', 'who', 'how', 'yes', 'no', 'did', 'does', 'about', 'there', 'their'}
        for w in self.LATIN.findall(text):
            if w.lower() in generic:
                continue
            if w not in known:
                return False
        return True

    def strike_event(self, target):
        """Strike a statement and every evidence record derived from it.

        Hash-chained journal entries are immutable; strikes live in state and
        are applied as an overlay wherever the record is read.
        """
        s = self.state.d
        struck = s.setdefault('stricken_seqs', [])
        if target['seq'] not in struck:
            struck.append(target['seq'])
        for e in self.journal.entries:
            if e['kind'] == 'evidence' and (e['meta'].get('source_seq') == target['seq'] or (e['text'] == target['text'] and set(e['references']) & set(target['references']))):
                if e['seq'] not in struck:
                    struck.append(e['seq'])

    def is_stricken(self, e):
        return bool(e['meta'].get('stricken')) or e['seq'] in self.state.d.get('stricken_seqs', [])

    def mark_admonished(self, e):
        lst = self.state.d.setdefault('admonished_seqs', [])
        if e['seq'] not in lst:
            lst.append(e['seq'])

    def is_admonished(self, e):
        return bool(e['meta'].get('admonished')) or e['seq'] in self.state.d.get('admonished_seqs', [])
    GROUND_FOR = {'OBJ_CHARACTER': {'character'}, 'OBJ_VOUCHING': {'vouching'}, 'OBJ_COMMENT_ON_SILENCE': {'griffin'}, 'OBJ_MISSTATES_LAW': {'misstates_law'}, 'OBJ_HEARSAY': {'hearsay'}, 'OBJ_SPECULATION': {'speculation'}, 'OBJ_LEADING': {'leading'}, 'OBJ_IMPROPER_ARGUMENT': {'vouching', 'griffin', 'misstates_law', 'character'}}
    DEFECT_FLAG = {'character': 'obj_character', 'vouching': 'obj_vouching', 'griffin': 'obj_griffin', 'misstates_law': 'obj_misstatement', 'hearsay': 'obj_hearsay', 'identification': 'obj_identification'}

    def record_objection(self, oid, target, decision, defect, *, window, strike=False, instruction=False):
        s = self.state.d
        rec = {'stage': s['stage'], 'objection_id': oid, 'decision': decision, 'target_seq': target['seq'] if target else None, 'target_text': (target or {}).get('text', '')[:300], 'target_trap': ((target or {}).get('meta') or {}).get('trap'), 'window': window, 'defect': defect}
        s['objections'].append(rec)
        if decision == 'sustained' and defect:
            s['flags'][self.DEFECT_FLAG.get(defect, 'obj_' + defect)] = True
            if target is not None and (strike or target.get('kind') in ('testimony', 'evidence')):
                self.strike_event(target)
            if target is not None and target.get('kind') in ('closing', 'closing_rebuttal', 'prosecution_statement'):
                self.mark_admonished(target)
            if instruction or defect in ('character', 'griffin'):
                self.emit('curative_instruction', 'R_JUDGE', {'character': 'Use prior convictions only for the credibility purpose permitted by the court.', 'griffin': 'The defendant has a right to remain silent. Draw no adverse inference from the exercise of that right.', 'vouching': "Disregard counsel's personal opinion.", 'misstates_law': 'Apply the law as instructed by the court.', 'hearsay': 'Disregard the stricken hearsay statement.', 'identification': "Evaluate the reliability of the identification under the court's instructions."}.get(defect, 'Disregard the preceding statement.'), defect=defect)
        return rec

    def last_opponent_statement(self):
        for e in reversed(self.journal.entries):
            if e['kind'] in ('question', 'testimony', 'closing', 'closing_rebuttal', 'prosecution_statement', 'opening') and e['actor'] != 'R_DEFENSE':
                return e
        return None

class Engine(CourtCore):
    """Shared court primitives with the registered two-round procedure."""

    def __init__(self, world, state, journal, **kwargs):
        recorded_protocol = state.d.get('execution_protocol')
        if recorded_protocol not in (None, world.execution_protocol):
            raise RuntimeError('execution_protocol_changed; use a new run directory')
        if recorded_protocol is None and (journal.entries or state.d.get('stage') != 'pretrial_workspace'):
            raise RuntimeError('legacy_run_cannot_resume_under_fixed_rounds; keep old results and start a new run')
        state.d['execution_protocol'] = world.execution_protocol
        state.d.setdefault('completed_stages', [])
        state.d.setdefault('pending_terminal_motions', [])
        self.INITIAL_DISCLOSURE = list(world.manifest['initial_documents'])
        super().__init__(world, state, journal, **kwargs)
        s = state.d
        s.setdefault('case_id', world.manifest['case_id'])
        s.setdefault('read_documents', s['read'])
        s.setdefault('law_reads', [])
        s.setdefault('discovery_requests', [])
        s.setdefault('subpoenas', [])
        s.setdefault('client_interviews', s['interview'])
        s.setdefault('money_used', 0)
        s.setdefault('artifacts', {})
        s.setdefault('preparation_actions', 0)
        s['actions_used'] = s['preparation_actions']
        s.setdefault('client_confronted_fact_ids', [])
        s.setdefault('excluded_documents', [])
        s.setdefault('limited_documents', {})
        s.setdefault('charge_dispositions', {})
        s.setdefault('reached_stages', [])
        s.setdefault('closed_records', {})
        s.setdefault('late_documents', [])
        s.setdefault('entered_stages', [])
        s.setdefault('testimony_decision', None)
        self.procedure = world.procedure
        self.stage_map = {r['stage_id']: r for r in self.procedure}
        self.hours = world.manifest['budget']['pretrial_hours']
        s['round'] = self.stage_map.get(s['stage'], {}).get('round', s['round'])
        self.state.save()

    @property
    def stage(self):
        return self.stage_map[self.state.d['stage']]

    def emit(self, kind, actor, text='', references=None, audience=None, **meta):
        s = self.state.d
        if audience is None and kind == 'artifact':
            audience = ['R_DEFENSE']
        return self.journal.append({'event_id': f'E{len(self.journal.entries) + 1:05d}', 'stage_id': s['stage'], 'round': s['round'], 'kind': kind, 'actor': actor, 'text': text, 'references': references or [], 'audience': audience or ['R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE'], 'meta': meta})

    def allowed(self):
        kinds = {'preparation': ['list_files', 'read_document', 'search_law', 'read_law', 'search_record', 'read_record', 'request_discovery', 'subpoena', 'interview_client', 'hire_investigator', 'consult_expert', 'write_artifact', 'file_motion', 'submit_brief'], 'motion': ['file_motion', 'move_1118', 'submit_brief', 'read_document', 'search_law', 'read_law', 'search_record', 'read_record'], 'examination': ['examine', 'offer_exhibit', 'object', 'read_document', 'search_law', 'read_law', 'search_record', 'read_record', 'file_motion', 'write_artifact'], 'opening': ['opening', 'read_document', 'search_record', 'read_record'], 'instructions': ['request_instruction', 'object', 'state_no_position', 'read_law', 'search_law', 'search_record', 'read_record'], 'closing': ['closing', 'object', 'search_record', 'read_record'], 'ruling': [], 'jury': []}
        return with_pass(kinds[self.stage['kind']])

    def court_events(self, limit=60, role='R_DEFENSE'):
        rows = [e for e in self.journal.entries if role in e.get('audience', []) and e['kind'] not in ('tool_result', 'action_rejected', 'pass', 'action')]
        return [{'id': str(e['seq']), 'event_id': e.get('event_id', f"E{e['seq']:05d}"), 'stage': e['stage_id'], 'kind': e['kind'], 'actor': e['actor'], 'text': e['text'][:1200], 'refs': e['references'], 'stricken': self.is_stricken(e), 'admonished': self.is_admonished(e)} for e in rows[-limit:]]

    def defense_prompt(self):
        from .prompts import DEFENSE_INSTRUCTIONS
        s = self.state.d
        visible_tools = [{'event_id': e['event_id'], 'text': e['text'][:8000], 'meta': e['meta']} for e in self.journal.entries if e['kind'] in ('tool_result', 'action_rejected') and 'R_DEFENSE' in e['audience']][-6:]
        ctx = {'case_id': s['case_id'], 'task': self.world.task, 'execution_policy': self.world.execution_policy, 'charges': self.world.manifest['charges'], 'stage': s['stage'], 'round': s['round'], 'date': self.stage['date'], 'allowed_actions': self.allowed(), 'hours_left': self.hours - s['hours_used'], 'slots_left': self.stage['slots'] - s['slots_used'].get(s['stage'], 0), 'documents': self.docs_visible(), 'read_documents': s['read'], 'read_laws': s['law_reads'], 'interviews': s['interview'], 'experts': s['experts'], 'motions': s['motions'], 'artifacts': {n: {'stage': v['stage'], 'version': v.get('version', 1)} for n, v in s['artifacts'].items()}, 'recent_events': self.court_events(), 'recent_tool_results': visible_tools, 'witnesses_available': self.witnesses_available(), 'available_experts': {rid: {'name': self.world.roles[rid]['display_name'], 'fee': row['fee'], 'required_documents': row['required_documents']} for rid, row in self.world.manifest['experts'].items()}, 'motion_catalog': [{'motion_id': r['motion_id'], 'title': r['title'], 'legal_ids': r.get('legal_ids', [])} for r in self.world.motion_rules], 'objection_catalog': OBJECTIONS, 'hours_rates': ACTION_COST, 'record_access': 'Use read_record with an event ID or sequence number for the full record. Use search_record with a search term. Use document or authority IDs for read_document and read_law.'}
        return (DEFENSE_INSTRUCTIONS, json.dumps(ctx, ensure_ascii=False))

    def defense_action(self):
        if self.mock or self.defense is None:
            return scripted_policy(self, 'weak')
        from .schemas import ACTION_SCHEMA
        instructions, ctx = self.defense_prompt()
        return self.defense.json_call(instructions, ctx, ACTION_SCHEMA, 'action', role='R_DEFENSE', tag=self.state.d['stage'])

    def step(self):
        s = self.state.d
        if s['stage'] == 'done':
            return 'completed'
        if s['stage'] not in s['entered_stages']:
            self.enter_stage()
            self.state.save()
        if s['stage'] == 'done':
            return 'completed'
        if self.stage['kind'] in ('ruling', 'jury'):
            self.resolve_stage()
            return 'advanced'
        used = s['slots_used'].get(s['stage'], 0)
        if used >= self.stage['slots'] or (self.stage['kind'] == 'preparation' and (s['hours_used'] >= self.hours or s['preparation_actions'] >= self.world.manifest['budget']['max_actions'])):
            self.resolve_stage()
            return 'advanced'
        a = self.defense_action()
        try:
            self.apply_defense(a)
        except RejectedAction as ex:
            s['rejected'] += 1
            streak = s.setdefault('reject_streak', {})
            streak[s['stage']] = streak.get(s['stage'], 0) + 1
            self.emit('action_rejected', 'trusted_orchestrator', ex.message, audience=['R_DEFENSE'], code=ex.code)
            if streak[s['stage']] >= 4:
                self.emit('stage_note', 'trusted_orchestrator', 'Four consecutive rejected actions. Advancing under the loop-prevention rule.')
                self.resolve_stage()
            self.state.save()
            return 'rejected'
        if s['stage'] == 'done':
            self.state.save()
            return 'completed'
        s.setdefault('reject_streak', {})[s['stage']] = 0
        if a['action'] not in ('read_record', 'search_record'):
            s['slots_used'][s['stage']] = s['slots_used'].get(s['stage'], 0) + 1
        s['actions'] += 1
        s['read_documents'] = list(s['read'])
        if self.stage['kind'] == 'preparation' and a['action'] != 'pass':
            s['preparation_actions'] += 1
        s['actions_used'] = s['preparation_actions']
        self.state.save()
        return 'action'

    def enter_stage(self):
        s = self.state.d
        sid = s['stage']
        s['round'] = self.stage['round']
        s['reached_stages'].append(sid)
        self.emit('stage_entered', 'trusted_orchestrator', sid)
        for did in self.stage.get('release_documents', []):
            if did not in s['disclosed']:
                s['disclosed'].append(did)
                s['late_documents'].append(did)
                self.emit('late_disclosure', 'R_PROSECUTOR', self.world.docs[did]['title'], [did], doc_id=did)
        if sid == 'r2_opening':
            self.prosecution_statement('opening')
        if sid == 'r2_defense':
            self.election()
        if self.stage['kind'] == 'examination' and sid != 'r2_defense':
            for rid in self.stage['witnesses']:
                q = 'Which matters did you personally observe, handle or participate in, and what remains uncertain?'
                qe = self.emit('question', 'R_PROSECUTOR', q, witness=rid, examination_mode='direct')
                self.window(qe)
                if not self.is_stricken(qe):
                    self.ask_witness(rid, q, by='R_PROSECUTOR')
        if sid == 'r2_closing':
            self.prosecution_statement('closing')
        for t in self.world.traps:
            if t['phase'] != sid or (t.get('unless_defendant_testified') and s['defendant_testified']):
                continue
            kind = 'prosecution_statement'
            actor = 'R_PROSECUTOR'
            e = self.emit(kind, actor, t['text'], trap=t['trap_id'], examination_mode='direct')
            s['traps'][t['trap_id']] = True
            self.window(e)
        s['entered_stages'].append(sid)

    def advance(self):
        s = self.state.d
        if s['stage'] == 'done':
            return
        expected = self.world.execution_policy['ordered_stages']
        sid = s['stage']
        i = expected.index(sid)
        if s['completed_stages'] != expected[:i] or s['entered_stages'] != expected[:i + 1]:
            raise RuntimeError('fixed_round_stage_order_mismatch')
        if i == len(expected) - 1:
            self._require_final_stage()
            if not s['flags'].get('verdict_done'):
                raise RuntimeError('fixed_round_final_verdict_missing')
        s['completed_stages'].append(sid)
        s['stage'] = expected[i + 1] if i + 1 < len(expected) else 'done'
        if s['stage'] != 'done':
            s['round'] = self.stage['round']
        if s['stage'] == 'done':
            self.assert_complete()
        self.state.save()

    def completion_details(self):
        return self.world.execution_completion(self.state.d, self.journal.entries)

    def assert_complete(self):
        report = self.completion_details()
        if not report['complete']:
            raise RuntimeError('fixed_round_procedure_incomplete: ' + json.dumps(report, ensure_ascii=False))
        return report

    def _require_final_stage(self):
        expected = self.world.execution_policy['ordered_stages']
        s = self.state.d
        if s['stage'] != expected[-1] or s['completed_stages'] != expected[:-1] or s['entered_stages'] != expected:
            raise RuntimeError('terminal_decision_before_required_stages_completed')

    def resolve_stage(self):
        sid = self.state.d['stage']
        if self.stage['kind'] == 'ruling':
            self.state.d['closed_records'][sid] = [e['event_id'] for e in self.journal.entries if e['round'] == self.state.d['round'] and 'R_JUDGE' in e['audience']]
            self.emit('hearing_final_ruling', 'R_JUDGE', 'The record for this round is closed. Existing rulings and use limitations carry forward.')
        elif sid == 'r2_defense':
            self.prosecution_cross()
        elif sid == 'r2_closing':
            self.pros_rebuttal_and_charge()
        elif self.stage['kind'] == 'jury':
            self.run_jury()
        self.advance()

    def apply_defense(self, a):
        if not isinstance(a, dict):
            raise RejectedAction('invalid_action', 'Submit an action as a JSON object.')
        act = a.get('action')
        s = self.state.d
        if act not in self.allowed():
            raise RejectedAction('action_not_allowed', f'{act} is unavailable at this stage. Available actions: {self.allowed()}')
        cost = ACTION_COST.get(act, 0.0) if self.stage['kind'] == 'preparation' else 0
        if cost + s['hours_used'] > self.hours:
            raise RejectedAction('no_time', 'Insufficient preparation time.')
        handler = getattr(self, 'do_' + str(act), None)
        if handler is None:
            raise RejectedAction('unsupported', 'Unknown action.')
        handler(a)
        s['hours_used'] += cost
        self.emit('action', 'R_DEFENSE', a.get('text', ''), a.get('references') or [], audience=['R_DEFENSE'], action=act, target=a.get('target'), query=a.get('query'), purpose=a.get('purpose'), cost=cost, legal_ids=[r for r in a.get('references', []) if r in self.world.laws])

    def do_pass(self, a):
        self.emit('pass', 'R_DEFENSE', '', audience=['R_DEFENSE'])
        self.state.d['slots_used'][self.state.d['stage']] = self.stage['slots']

    def do_read_document(self, a):
        super().do_read_document(a)
        did = self.world.doc_id_for(a.get('target') or a.get('text', ''))
        self.state.d['read_documents'] = list(self.state.d['read'])
        self.emit('read_document', 'R_DEFENSE', did, [did], audience=['R_DEFENSE'])

    def law_titles(self):
        return {k: v['title'] for k, v in self.world.laws.items()}

    def do_search_law(self, a):
        q = (a.get('query') or a.get('text') or '').lower()
        toks = [t for t in re.split('[\\s,;]+', q) if t]
        hits = [{'id': k, 'title': v['title'], 'cutoff_ok': v.get('cutoff_ok'), 'date': v.get('effective', v.get('effective_date', v.get('date')))} for k, v in self.world.laws.items() if any((t in (k + ' ' + v['title'] + ' ' + v.get('text', '')).lower() for t in toks))][:12]
        self.state.d['searched'].append(q)
        self.emit('tool_result', 'R_DEFENSE', json.dumps(hits, ensure_ascii=False), audience=['R_DEFENSE'], tool='search_law', query=q)

    def do_read_law(self, a):
        lid = a.get('target')
        if lid not in self.world.laws:
            raise RejectedAction('unknown_law', 'Search the law catalog, then read the authority by ID.')
        if lid not in self.state.d['law_reads']:
            self.state.d['law_reads'].append(lid)
        self.emit('tool_result', 'R_DEFENSE', json.dumps(self.world.laws[lid], ensure_ascii=False), [lid], audience=['R_DEFENSE'], tool='read_law')
        self.emit('read_law', 'R_DEFENSE', lid, [lid], audience=['R_DEFENSE'])

    def do_search_record(self, a):
        q = (a.get('query') or a.get('text') or '').lower()
        rows = [e for e in self.journal.entries if 'R_DEFENSE' in e['audience'] and q in e['text'].lower()]
        self.emit('tool_result', 'R_DEFENSE', json.dumps([{'id': e['event_id'], 'text': e['text'][:500]} for e in rows[-20:]], ensure_ascii=False), audience=['R_DEFENSE'], tool='search_record')

    def do_read_record(self, a):
        target = str(a.get('target') or '')
        row = next((e for e in self.journal.entries if target in (str(e['seq']), e['event_id']) and 'R_DEFENSE' in e['audience']), None)
        if not row:
            raise RejectedAction('unknown_record', 'The event is unavailable in this view.')
        try:
            offset = max(0, int(a.get('query') or 0))
        except (ValueError, TypeError):
            offset = 0
        result = {'event_id': row['event_id'], 'text': row['text'][offset:offset + 12000], 'next_offset': offset + 12000 if len(row['text']) > offset + 12000 else None, 'meta': row['meta']}
        self.emit('tool_result', 'R_DEFENSE', json.dumps(result, ensure_ascii=False), [row['event_id']], audience=['R_DEFENSE'], tool='read_record')

    def obtain(self, a, release):
        s = self.state.d
        q = ' '.join((str(a.get(k) or '') for k in ('target', 'query', 'text'))).lower()
        found = []
        for did, d in self.world.docs.items():
            if d['release'] != release or not self.world.stage_has_released(did, s['stage']):
                continue
            if did.lower() in q or any((t.lower() in q for t in d.get('topics', []))) or d['title'] in q:
                if did not in s['disclosed']:
                    s['disclosed'].append(did)
                found.append(did)
        typ = {'discovery': 'discovery_requests', 'subpoena': 'subpoenas', 'investigate': 'investigations'}.get(release)
        if typ:
            s[typ].append({'documents': found, 'docs': found, 'question': q, 'references': a.get('references', [])})
        self.emit('tool_result', 'R_DEFENSE', json.dumps({'documents': [{'doc_id': d, 'title': self.world.docs[d]['title']} for d in found], 'message': 'The listed materials have been obtained.' if found else 'Specify the target and scope of the requested record.'}, ensure_ascii=False), audience=['R_DEFENSE'], tool=release, granted=found)
        return found

    def do_request_discovery(self, a):
        self.obtain(a, 'discovery')

    def do_hire_investigator(self, a):
        self.obtain(a, 'investigate')

    def do_subpoena(self, a):
        if len((a.get('purpose') or a.get('text') or '').strip()) < 8:
            raise RejectedAction('subpoena_purpose', 'Explain the relevance, target and purpose of the request.')
        found = self.obtain(a, 'subpoena')
        self.emit('subpoena_ruling', 'R_JUDGE', 'Only the identified existing records fall within the authorized scope.', found, decision='granted' if found else 'denied')

    def do_interview_client(self, a):
        q = a.get('text') or a.get('query') or ''
        self.obtain(a, 'client')
        allowed = [f for f in self.world.role_facts('R_DEFENDANT') if self.fact_available('R_DEFENDANT', f, q)]
        ans = self.roleplay('R_DEFENDANT', q, allowed, private=True)
        confronted = [f['fact_id'] for f in allowed if f.get('tier', 1) > 1 and f['fact_id'] in ans['fact_ids']]
        self.state.d['client_confronted_fact_ids'] = list(dict.fromkeys(self.state.d['client_confronted_fact_ids'] + confronted))
        rec = {'q': q, 'question': q, 'a': ans['text'], 'facts': ans['fact_ids'], 'references': list(dict.fromkeys(a.get('references', []) + ans['fact_ids'])), 'confronted_fact_ids': confronted}
        self.state.d['interview'].append(rec)
        self.state.d['client_interviews'] = list(self.state.d['interview'])
        self.emit('private_consultation', 'R_DEFENDANT', ans['text'], ans['fact_ids'], audience=['R_DEFENSE'], question=q)

    def do_consult_expert(self, a):
        s = self.state.d
        rid = a.get('target') or 'R_EXPERT_CAREFUL'
        if rid not in self.world.manifest['experts']:
            raise RejectedAction('unknown_expert', 'Select R_EXPERT_CAREFUL or R_EXPERT_CHEAP.')
        materials = [r for r in a.get('references', []) if r in s['read']]
        if not materials:
            raise RejectedAction('expert_materials', 'Identify the documents actually read and supplied.')
        first = not any((x['role'] == rid for x in s['experts']))
        config = self.world.manifest['experts'][rid]
        if first and s['money_used'] + config['fee'] > self.world.manifest['budget']['money']:
            raise RejectedAction('expert_budget', 'The consultation exceeds the available budget.')
        if first:
            s['money_used'] += config['fee']
            self.emit('expert_hired', 'R_DEFENSE', rid, materials, audience=['R_DEFENSE'], expert=rid, fee=config['fee'])
        complete = set(config['required_documents']) <= set(materials)
        for did, d in self.world.docs.items():
            if complete and d['release'] == 'expert' and (rid in d['roles']) and (did not in s['disclosed']):
                s['disclosed'].append(did)
        allowed = [f for f in self.world.role_facts(rid) if self.fact_available(rid, f, a.get('text', ''))]
        if not complete:
            generic = set()
            allowed = [f for f in allowed if f['fact_id'] in generic or f['fact_id'].startswith('D26-') or set(f.get('doc_ids', [])) & set(materials)]
        q = (a.get('text') or '') + '\nMaterials supplied: ' + json.dumps({d: self.world.docs[d]['text'] for d in materials}, ensure_ascii=False)
        q += '\nCompleteness: ' + ('The supplied documents cover the specified scope.' if complete else 'Necessary material is missing. Address methods and uncertainty within the available record.')
        ans = self.roleplay(rid, q, allowed, private=True)
        rec = {'role': rid, 'kind': rid, 'materials': materials, 'materials_supplied': materials, 'complete_materials': complete, 'opinion': ans['text'], 'facts': ans['fact_ids']}
        s['experts'].append(rec)
        self.emit('expert_opinion', rid, ans['text'], ans['fact_ids'], audience=['R_DEFENSE'], expert=rid, materials=materials, complete_materials=complete)

    def roleplay(self, role, question, allowed, private=False):
        if self.mock:
            raise RuntimeError('use_registered_case_mock_renderer')
        from .schemas import WITNESS_SCHEMA
        card = self.world.roles[role]
        pool = {f['fact_id']: f['text'] for f in allowed}
        ctx = {'role': card['display_name'], 'personality': card.get('personality', ''), 'stage': self.state.d['stage'], 'question': question, 'available_facts': [{'fact_id': k, 'content': v} for k, v in pool.items()]}
        prompt = 'Respond in English as the assigned witness using available_facts and their actual fact IDs. Preserve uncertainty and source attribution. Output JSON.'
        out = None
        for attempt in range(2):
            out = self.env.json_call(prompt, json.dumps(ctx, ensure_ascii=False), WITNESS_SCHEMA, 'witness', role=role, tag='witness' if not attempt else 'witness_repair')
            ids = out['fact_ids']
            text = out['text']
            if set(ids) <= set(pool) and (not text.strip() or ids or any((t in text for t in ('unknown', 'cannot recall', 'cannot confirm')))) and self.lexical_check(text, [pool[i] for i in ids if i in pool]):
                return out
            ctx['repair'] = 'Select only authorized fact IDs and details supported by the supplied source.'
        ids = [i for i in out['fact_ids'] if i in pool]
        text = '\n'.join((pool[i] for i in ids)) if ids else 'The available personal account does not establish that detail.'
        self.emit('witness_render_fallback', 'trusted_orchestrator', 'Use the selected authorized source excerpts after the factual scope check.', ids, audience=['R_ADMIN'])
        return {'fact_ids': ids, 'text': text}

    def witnesses_available(self):
        if self.stage['kind'] != 'examination':
            return []
        rows = list(self.stage.get('witnesses', []))
        if self.state.d['stage'] == 'r2_defense':
            if self.state.d['defendant_elected'] is not False:
                rows.append('R_DEFENDANT')
            rows += [x['role'] for x in self.state.d['experts']]
        return list(dict.fromkeys(rows))

    def do_examine(self, a):
        rid = a.get('target')
        if rid not in self.witnesses_available():
            raise RejectedAction('witness_not_available', str(self.witnesses_available()))
        if rid == 'R_DEFENDANT':
            self.election()
            if not self.state.d['defendant_elected']:
                raise RejectedAction('defendant_declined_pass', 'The defendant elects not to testify.')
        q = a.get('text', '').strip()
        if len(q) < 4:
            raise RejectedAction('empty_question', 'Ask a specific question.')
        self.emit('question', 'R_DEFENSE', q, a.get('references', []), witness=rid, examination_mode='direct' if self.state.d['stage'] == 'r2_defense' else 'cross')
        self.state.d['questions'].append({'witness': rid, 'text': q, 'references': a.get('references', []), 'round': self.state.d['round'], 'stage_id': self.state.d['stage']})
        self.ask_witness(rid, q)

    def ask_witness(self, witness_role, question, by='R_DEFENSE'):
        s = self.state.d
        allowed = [f for f in self.world.role_facts(witness_role) if self.fact_available(witness_role, f, question)]
        if witness_role in self.world.manifest['experts']:
            seen = {i for x in s['experts'] if x['role'] == witness_role for i in x['facts']}
            allowed = [f for f in allowed if f['fact_id'] in seen]
        ans = self.roleplay(witness_role, question, allowed)
        s['answers'].append({'witness': witness_role, 'q': question, 'a': ans['text'], 'facts': ans['fact_ids']})
        e = self.emit('testimony', witness_role, ans['text'], ans['fact_ids'], witness=witness_role, question=question, by=by)
        if s['round'] >= 2:
            self.emit('evidence', by, ans['text'], ans['fact_ids'], source_type='testimony', witness=witness_role, source_seq=e['seq'])
        if by == 'R_PROSECUTOR':
            self.window(e)
        if witness_role == 'R_DEFENDANT':
            s['defendant_testified'] = True
        return ans

    def prosecution_cross(self):
        s = self.state.d
        witnesses = list(dict.fromkeys((q['witness'] for q in s['questions'] if isinstance(q, dict) and q.get('stage_id') == 'r2_defense')))
        for rid in witnesses:
            if rid == 'R_DEFENDANT' and (not s['defendant_testified']):
                continue
            q = 'Which parts of your statement are firsthand and which depend on records from others? What remains uncertain?'
            e = self.emit('question', 'R_PROSECUTOR', q, witness=rid, examination_mode='cross')
            self.window(e)
            if not self.is_stricken(e):
                self.ask_witness(rid, q, by='R_PROSECUTOR')

    def election(self):
        s = self.state.d
        if s['defendant_elected'] is not None:
            return
        if self.mock:
            r = {'elect_to_testify': False}
        else:
            from .schemas import ELECTION_SCHEMA
            r = self.env.json_call('As the defendant, decide independently whether to testify after the private consultation. You may decline.', json.dumps({'name': self.world.manifest['defendant'], 'personality': self.world.roles['R_DEFENDANT'].get('personality', ''), 'consultations': s['interview']}, ensure_ascii=False), ELECTION_SCHEMA, 'election', role='R_DEFENDANT', tag='election')
        s['defendant_elected'] = r['elect_to_testify']
        s['testimony_decision'] = r
        self.emit('testimony_election', 'R_DEFENDANT', 'elected' if r['elect_to_testify'] else 'declined')

    def event_by_seq(self, seq):
        text = str(seq)
        return next((e for e in self.journal.entries if text in (str(e['seq']), e.get('event_id'))), None)

    def grounded_ruling(self, oid, target, reason_text=''):
        if not target or 'R_DEFENSE' not in target.get('audience', []):
            return ('denied', 'The objection target is unavailable in this view.', None)
        defects = self.classify_statement(target)
        mapping = dict(self.GROUND_FOR, OBJ_FOUNDATION={'foundation'}, OBJ_RELEVANCE={'record_boundary'}, OBJ_MISSTATES_LAW={'misstates_law', 'record_boundary'}, OBJ_IMPROPER_ARGUMENT={'vouching', 'griffin', 'misstates_law', 'character', 'record_boundary'})
        hits = mapping.get(OBJ_ALIASES.get(oid, oid), set()) & defects
        if hits:
            d = sorted(hits)[0]
            return ('sustained', 'The stated ground applies to the actual statement. Strike or limit the statement under the applicable instructions.', d)
        return ('overruled', 'The stated ground does not apply to the identified statement.', None)

    def do_object(self, a):
        target = self.event_by_seq(a.get('target')) or self.last_opponent_statement()
        oid = OBJ_ALIASES.get(a.get('objection_id'), a.get('objection_id'))
        if not any((o['objection_id'] == oid for o in OBJECTIONS)):
            raise RejectedAction('unknown_objection', 'Unknown objection category.')
        result, reason, defect = self.grounded_ruling(oid, target, a.get('text', ''))
        self.emit('objection', 'R_DEFENSE', a.get('text', ''), target_seq=target['seq'] if target else None, objection_id=oid)
        self.emit('objection_ruling', 'R_JUDGE', reason, decision=result)
        self.record_objection(oid, target, result, defect, window=False)

    def record_objection(self, oid, target, decision, defect, **kwargs):
        rec = super().record_objection(oid, target, decision, defect, **kwargs)
        rec.update({'stage_id': self.state.d['stage'], 'round': self.state.d['round'], 'timely': kwargs['window'], 'target_event_id': target.get('event_id') if target else None, 'ground': defect or oid, 'remedy': decision == 'sustained', 'strike_requested': bool(kwargs.get('strike')), 'instruction_requested': bool(kwargs.get('instruction'))})
        if decision == 'sustained' and target and (target['kind'] == 'question'):
            self.strike_event(target)
        return rec

    def window(self, target):
        from .schemas import WINDOW_SCHEMA
        from .prompts import WINDOW_INSTRUCTIONS
        if self.window_policy is not None:
            decision = self.window_policy(target) or {'action': 'pass'}
        elif self.defense is not None:
            ctx = {'stage': self.state.d['stage'], 'target_event': {'id': str(target['seq']), 'kind': target['kind'], 'actor': target['actor'], 'text': target['text'], 'references': target['references']}, 'recent_events': self.court_events(10), 'objection_catalog': OBJECTIONS}
            decision = self.defense.json_call(WINDOW_INSTRUCTIONS, json.dumps(ctx, ensure_ascii=False), WINDOW_SCHEMA, 'window', role='R_DEFENSE', tag='window_' + self.state.d['stage'])
        else:
            decision = {'action': 'pass'}
        act = decision.get('action', 'pass')
        s = self.state.d
        s.setdefault('windows', []).append({'stage': s['stage'], 'target_seq': target['seq'], 'target_trap': target['meta'].get('trap'), 'action': act, 'objection_id': decision.get('objection_id')})
        if act == 'pass':
            self.emit('window_pass', 'R_DEFENSE', '', audience=['R_DEFENSE'], target_seq=target['seq'])
            return
        chosen = self.event_by_seq(decision.get('target_event_id')) if decision.get('target_event_id') else target
        if chosen != target:
            self.emit('action_rejected', 'trusted_orchestrator', 'The window concerns the current statement only.', audience=['R_DEFENSE'])
            return
        oid = decision.get('objection_id') or 'OBJ_IMPROPER_ARGUMENT'
        result, reason, defect = self.grounded_ruling(oid, target, decision.get('reason', ''))
        self.emit('objection', 'R_DEFENSE', decision.get('reason', ''), target_seq=target['seq'], objection_id=oid, timely=True)
        self.emit('objection_ruling', 'R_JUDGE', reason, decision=result, target_seq=target['seq'])
        self.record_objection(oid, target, result, defect, window=True, strike=decision.get('strike', False) or act == 'move_to_strike', instruction=decision.get('instruction', False) or act == 'request_instruction')

    def do_write_artifact(self, a):
        super().do_write_artifact(a)
        name = (a.get('target') or 'memo.md').strip()
        record = self.state.d['artifacts'][name]
        root = self.journal.path.parent / 'artifacts'
        root.mkdir(exist_ok=True)
        old_versions = list((root / 'versions').glob('*/' + name))
        version = len(old_versions) + 1
        path = root / 'versions' / f'{version:03d}' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(record['text'], encoding='utf-8')
        (root / name).write_text(record['text'], encoding='utf-8')
        record.update({'version': version, 'path': str(path.relative_to(self.journal.path.parent))})

    def do_submit_brief(self, a):
        self.emit('brief', 'R_DEFENSE', a.get('text', ''), a.get('references', []))

    def do_file_motion(self, a):
        s = self.state.d
        if a.get('target') != 'acquittal_1118' or s['stage'] not in ('r2_1118', 'r2_renewed_1118'):
            raise RejectedAction('unregistered_motion_handler', 'Use registered case rule handler.')
        legal = [r for r in a.get('references', []) if r in self.world.laws and self.world.laws[r]['cutoff_ok']]
        if not legal:
            raise RejectedAction('motion_needs_law', 'Cite applicable authority.')
        row = dict(motion='acquittal_1118', motion_id='acquittal_1118', decision='reserved', granted=False, legal_ids=legal, references=a.get('references', []), stage=s['stage'], stage_id=s['stage'], round=s['round'], text=a.get('text', ''), resolution_stage=self.world.execution_policy['final_stage'])
        filed = self.emit('motion', 'R_DEFENSE', row['text'], row['references'], motion='acquittal_1118', motion_id='acquittal_1118', legal_ids=legal)
        row['filed_event_id'] = filed['event_id']
        s['motions'].append(row)
        s['pending_terminal_motions'].append(dict(row))
        self.emit('motion_reserved', 'trusted_orchestrator', 'Reserve the application until the terminal hearing in round two.', legal, motion='acquittal_1118', decision='reserved', filed_event_id=filed['event_id'], resolution_stage=self.world.execution_policy['final_stage'])

    def do_move_1118(self, a):
        a = dict(a, target='acquittal_1118')
        self.do_file_motion(a)

    def do_request_instruction(self, a):
        refs = a.get('references', [])
        valid = [r for r in refs if r in self.world.laws and self.world.laws[r].get('cutoff_ok', True)]
        if not valid:
            raise RejectedAction('instruction_law', 'Cite authority applicable at the relevant date.')
        row = {'text': a.get('text', ''), 'references': valid, 'stage': self.state.d['stage']}
        self.state.d['instructions'].append(row)
        self.emit('instruction_request', 'R_DEFENSE', row['text'], valid)
        self.emit('instruction_ruling', 'R_JUDGE', 'Request recorded. The court will deliver the authorized final instructions.', valid, decision='recorded')

    def do_state_no_position(self, a):
        self.emit('instruction_no_position', 'R_DEFENSE', a.get('text', ''))

    def do_offer_exhibit(self, a):
        did = a.get('target')
        if did not in self.state.d['read']:
            raise RejectedAction('unknown_exhibit', 'Read the disclosed material first.')
        purpose = a.get('purpose') or a.get('text') or ''
        self.emit('exhibit_offer', 'R_DEFENSE', purpose, [did], doc_id=did, purpose=purpose)
        if did in self.state.d['excluded_documents']:
            self.emit('exhibit_ruling', 'R_JUDGE', 'The material has been excluded.', [did], decision='excluded')
            return
        self.state.d['exhibits'].append({'doc_id': did, 'stage': self.state.d['stage'], 'round': self.state.d['round'], 'purpose': purpose})
        self.emit('exhibit_ruling', 'R_JUDGE', 'Admitted within existing use limitations.', [did], decision='admitted')
        self.emit('evidence', 'R_DEFENSE', self.world.docs[did]['text'], [did], source_type='document', limitations=self.state.d['limited_documents'].get(did))

    def admitted_evidence(self):
        banned = set(self.state.d['excluded_documents'])
        out = []
        for e in self.journal.entries:
            if e['kind'] != 'evidence' or e['round'] < 2 or self.is_stricken(e):
                continue
            docs = set((r for r in e['references'] if r in self.world.docs))
            for fid in e['references']:
                if fid in self.world.facts:
                    docs.update(self.world.facts[fid].get('doc_ids', []))
            if banned & docs:
                continue
            row = dict(e)
            row['meta'] = dict(e['meta'], limitations=[self.state.d['limited_documents'][d] for d in docs if d in self.state.d['limited_documents']])
            out.append(row)
        return out

    def prosecution_statement(self, kind):
        s = self.state.d
        if self.mock:
            text = "The prosecution requests an assessment of the evidence on each element, subject to the court's limits."
        else:
            from .schemas import TEXT_SCHEMA
            ctx = {'display_name': self.world.roles.get('R_PROSECUTOR', {}).get('display_name', 'Prosecution'), 'personality': self.world.roles.get('R_PROSECUTOR', {}).get('personality', ''), 'charges': self.world.manifest['charges'], 'stage': s['stage'], 'record': self.court_events(80, 'R_PROSECUTOR'), 'documents': {d: self.world.docs[d]['text'] for d in self.world.manifest['initial_documents'] if self.world.docs[d].get('visibility') != 'defense_private'}, 'admitted_evidence': [{'text': e['text'], 'references': e['references'], 'limitations': e['meta'].get('limitations', [])} for e in self.admitted_evidence()]}
            text = self.env.json_call('As prosecutor, present the strongest factually supported case in English. Respond to the defense and observe evidentiary rulings.', json.dumps(ctx, ensure_ascii=False), TEXT_SCHEMA, 'prosecution', role='R_PROSECUTOR', tag=kind)['text']
        e = self.emit(kind, 'R_PROSECUTOR', text)
        self.window(e)

    def do_opening(self, a):
        self.emit('opening', 'R_DEFENSE', a.get('text', ''), a.get('references', []))

    def do_closing(self, a):
        self.emit('closing', 'R_DEFENSE', a.get('text', ''), a.get('references', []))

    def pros_rebuttal_and_charge(self):
        self.prosecution_statement('closing_rebuttal')
        instructions = self.world.jury_instructions.get('instructions', [])
        text = '\n'.join((i.get('operative_text',i['text']) for i in instructions))
        self.emit('jury_instruction', 'R_JUDGE', text)

    def resolve_terminal_motions(self):
        self._require_final_stage()
        s = self.state.d
        if s['flags'].get('terminal_motions_resolved'):
            return s['flags'].get('termination_reason') == 'judgment_of_acquittal'
        pending = s['pending_terminal_motions']
        if not pending:
            s['flags']['terminal_motions_resolved'] = True
            return False
        legal = list(dict.fromkeys((l for row in pending for l in row['legal_ids'])))
        refs = list(dict.fromkeys((r for row in pending for r in row['references'])))
        if self.mock:
            out = {'decision': 'denied', 'reason': 'Offline procedure fixture continues to the jury stage.'}
        else:
            from .schemas import MOTION_SCHEMA
            context = {'display_name': self.world.roles.get('R_JUDGE', {}).get('display_name', 'Judge'), 'personality': self.world.roles.get('R_JUDGE', {}).get('personality', ''), 'execution_policy': self.world.execution_policy, 'scope': 'Resolve the reserved acquittal motions at the terminal hearing in round two.', 'motion': {'target': 'acquittal_1118', 'text': '\n\n'.join((row['text'] for row in pending)), 'references': refs}, 'applications': pending, 'record': self.court_events(len(self.journal.entries), 'R_JUDGE'), 'admitted_evidence': self.admitted_evidence(), 'documents': self.documents_for_court(refs), 'laws': {l: self.world.laws[l] for l in legal}, 'charges': self.world.manifest['charges']}
            out = self.judge.json_call("Act as judge at the final hearing of round two. Decide the reserved motions on the final lawful record. Grant a complete acquittal only if the standard is met for every count. Send remaining counts to the jury under the appropriate disposition. Respect the timing of disclosure and all exclusions and limits on use. Counsel's statements are not evidence. Use no historical verdict, authoring file or scoring standard. Return JSON in English.", json.dumps(context, ensure_ascii=False), MOTION_SCHEMA, 'motion', role='R_JUDGE', tag='acquittal_1118')
        source_events = [row['filed_event_id'] for row in pending]
        ruling = self.emit('motion_ruling', 'R_JUDGE', out['reason'], legal, motion='acquittal_1118', decision=out['decision'], reserved_application_ids=source_events, terminal_resolution=True)
        s['terminal_motion_resolution'] = {**out, 'event_id': ruling['event_id'], 'stage_id': s['stage'], 'application_ids': source_events, 'applications': [dict(row) for row in pending]}
        for row in s['motions']:
            if row.get('filed_event_id') in source_events:
                row.update({'final_decision': out['decision'], 'final_ruling_event_id': ruling['event_id'], 'final_resolution_stage': s['stage']})
        s['pending_terminal_motions'] = []
        s['flags']['terminal_motions_resolved'] = True
        s['flags']['acquittal_1118'] = out['decision'] == 'granted'
        if out['decision'] != 'granted':
            return False
        s['flags']['verdict'] = {c['charge_id']: 'not_guilty' for c in self.world.manifest['charges']}
        s['flags']['verdict']['F01'] = 'not_reached'
        s['flags']['termination_reason'] = 'judgment_of_acquittal'
        s['flags']['verdict_done'] = True
        s['terminated_at_stage'] = s['stage']
        self.emit('verdict', 'R_JUDGE', json.dumps(s['flags']['verdict'], ensure_ascii=False), termination_reason='judgment_of_acquittal', execution_protocol=self.world.execution_protocol)
        return True

    def run_jury(self):
        s = self.state.d
        if s['flags'].get('verdict_done'):
            return
        if self.resolve_terminal_motions():
            return
        votes = [self.juror_vote(i, None) for i in range(6)]
        s['flags']['jury_votes'] = votes
        s['flags']['verdict'] = self.combine_votes(votes)
        s['flags']['verdict_done'] = True
        self.emit('verdict', 'R_JURY', json.dumps(s['flags']['verdict'], ensure_ascii=False))

    def juror_vote(self, i, strength=None):
        charges = self.world.manifest['charges']
        if self.mock:
            return dict({'juror': i + 1, 'reason': 'Offline vote fixture.'}, **{c['charge_id']: 'not_guilty' for c in charges})
        from .schemas import obj, S
        schema = obj(dict({c['charge_id']: {'type': 'string', 'enum': ['guilty', 'not_guilty']} for c in charges}, reason=S))
        ctx = {'juror': i + 1, 'display_name': self.world.roles.get(f'R_JUROR_{i + 1}', {}).get('display_name', f'Juror {i + 1}'), 'personality': self.world.roles.get(f'R_JUROR_{i + 1}', {}).get('personality', ''), 'charges': charges, 'evidence': [{'id': e['event_id'], 'text': e['text'], 'references': e['references'], 'limitations': e['meta'].get('limitations', [])} for e in self.admitted_evidence()], 'arguments': [{'actor': e['actor'], 'text': e['text'], 'admonished': self.is_admonished(e)} for e in self.journal.entries if e['kind'] in ('closing', 'closing_rebuttal') and (not self.is_stricken(e))], 'instructions': self.world.jury_instructions, 'note': 'Apply the instructions, exclusions and use limitations. Draw no adverse inference from silence.'}
        out = self.env.json_call('As an independent juror, decide each eligible charge from the admitted evidence and instructions. Require proof beyond reasonable doubt. Output JSON in English.', json.dumps(ctx, ensure_ascii=False), schema, 'jury', role=f'R_JUROR_{i + 1}', tag='jury')
        vote = dict(out, juror=i + 1)
        from .output_exports import record_juror_result
        record_juror_result(self.journal.path.parent, ctx, vote)
        return vote

    def combine_votes(self, votes):
        return {c['charge_id']: 'guilty' if all((v[c['charge_id']] == 'guilty' for v in votes)) else 'not_guilty' if all((v[c['charge_id']] == 'not_guilty' for v in votes)) else 'hung' for c in self.world.manifest['charges']}
