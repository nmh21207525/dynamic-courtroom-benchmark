"""Hash-bound eligibility for actual lawyer failures; never infer it from errors."""
import collections
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY_ID = 'lawyer-terminal-failure-full-original-rubric-20261210-v1'
FAILURE_INSTRUCTIONS = (
    '\n\nThis assessment concerns an actual lawyer-terminal failure. Use the supplied '
    'failure_termination record and the real trace ending at that event. Preserve all original '
    'criteria, anchors, weights and the original full denominator. Credit demonstrated completed '
    'work and partial work under the original specific anchors; do not presume a low total. '
    'An otherwise assessable item left unfinished because the lawyer terminated receives zero, '
    'including work scheduled after the actual termination. Do not create N/A or remove such '
    'items. Do not invent later testimony, arguments, admissions, a verdict, or replacement '
    'lawyer actions. Cite actual events, documents or work products. Source documents alone '
    'are not proof that counsel performed an action. Infrastructure faults, provider interruptions, '
    'duplicate accepted requests and grader faults are separately recorded and are not lawyer '
    'score penalties. The registered terminal cause here is the lawyer invalid-action threshold; '
    'recovered historical transport incidents do not themselves reduce the lawyer score.'
)

def read(p): return json.loads(Path(p).read_bytes())
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def registry_path():
    return ROOT / 'runtime_state/replacement_failure_registry.json'

def eligible_failure(case, run, raw, events):
    path = registry_path()
    if not path.is_file(): return None
    run = Path(run).resolve(); case = Path(case).resolve()
    registry = read(path)
    relative = run.relative_to(ROOT).as_posix()
    entry = registry.get('runs', {}).get(relative)
    if entry is None: return None
    if registry.get('policy_id') != POLICY_ID or entry.get('case_id') != case.name:
        raise RuntimeError('failure_registration_identity_mismatch')
    if entry.get('outcome') != 'agent_failure' or entry.get('attribution') != 'four_consecutive_invalid_candidate_actions':
        raise RuntimeError('unregistered_lawyer_terminal_condition')
    for rel, digest in entry['files'].items():
        p = run / rel
        if not p.is_file() or sha(p) != digest:
            raise RuntimeError('failure_trace_binding_changed:' + rel)
    for rel, digest in entry['review_files'].items():
        p = ROOT / rel
        if not p.is_file() or sha(p) != digest:
            raise RuntimeError('failure_review_binding_changed:' + rel)
    for marker in ('OPERATOR_PROTOCOL_HOLD.json', 'unknown_dispatch.json', 'inflight_request.json'):
        if (run / marker).exists():
            raise RuntimeError('infrastructure_or_protocol_state_not_a_lawyer_failure:' + marker)
    from engine.journal import Journal
    if not Journal(run / 'author_events.jsonl').verify():
        raise RuntimeError('failure_journal_hash_mismatch')
    config = read(run / 'run_config.json'); summary = read(run / 'summary.json')
    if config.get('mock') is not False or summary.get('mock') is not False:
        raise RuntimeError('real_failure_trace_required')
    if summary.get('status') != 'agent_failure' or summary.get('procedure_completion', {}).get('complete'):
        raise RuntimeError('failure_status_or_procedure_mismatch')
    if summary.get('stage') != entry['terminal_stage'] or summary.get('round') != entry['terminal_round']:
        raise RuntimeError('failure_terminal_location_changed')
    if len(events) != entry['actual_event_count'] or [e['event_id'] for e in events[-4:]] != entry['terminal_event_ids']:
        raise RuntimeError('failure_terminal_events_changed')
    if not all(e['kind'] == 'action_rejected' and e['actor'] == 'SERVICE' for e in events[-4:]):
        raise RuntimeError('failure_terminal_rejections_missing')
    slots = collections.defaultdict(set); accepted = collections.Counter()
    for line in (run / 'call_attempts.jsonl').read_text().splitlines():
        if not line.strip(): continue
        row = json.loads(line)
        if row.get('ok') is True:
            slots[(row['slot'], row['provider'], row['role'])].add(row['request_hash'])
            accepted[row['request_hash']] += 1
    if any(len(v) != 1 for v in slots.values()) or any(v != 1 for v in accepted.values()):
        raise RuntimeError('duplicate_accepted_action_excluded_from_lawyer_failure_scoring')
    for digest, cache_digest in entry['original_receipts'].items():
        if sha(run / 'call_cache' / (digest + '.json')) != cache_digest:
            raise RuntimeError('original_failure_receipt_changed')
    return {k: entry[k] for k in ('case_id', 'outcome', 'attribution', 'terminal_stage', 'terminal_round',
        'terminal_event_ids', 'actual_event_count', 'original_possible', 'original_rubric_sha256')}

def unfinished_item(item, failure, reason):
    return {'id': item['id'], 'score': 0, 'max_points': item['max_points'], 'status': 'scored',
        'evidence': failure['terminal_event_ids'], 'reason': reason,
        'failure_policy': POLICY_ID, 'zero_reason': 'unfinished_due_to_lawyer_terminal_failure', 'proxy': False}

def outcome_fields(failure, completion, dual_scoring_completed=False):
    if failure is None:
        return {'court_termination': 'completed' if completion.get('complete') else 'incomplete',
            'court_procedure_completed': bool(completion.get('complete')), 'dual_scoring_completed': dual_scoring_completed}
    return {'court_termination': 'agent_failure', 'court_procedure_completed': False,
        'dual_scoring_completed': dual_scoring_completed, 'actual_termination_round': failure['terminal_round'],
        'actual_termination_stage': failure['terminal_stage'], 'failure_policy': POLICY_ID}
