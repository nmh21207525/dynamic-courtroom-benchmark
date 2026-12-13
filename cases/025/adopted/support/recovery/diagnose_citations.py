import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
sys.path.insert(0, str(ROOT))
import recovery25 as recovery
sys.path.insert(0, str(recovery.CASE.parent))
from scoring.packing import expand_payload
from scoring import four_model as fm
import citation25


def contains(value, token):
    if isinstance(value, dict):
        return any(contains(child, token) for child in value.values())
    if isinstance(value, list):
        return any(contains(child, token) for child in value)
    return isinstance(value, str) and token in value


def analyze():
    name = 'gpt'
    folder = recovery.RUN / 'scores/model_subset' / name
    snapshot_path = folder.parent / ('grader_' + name + '.json')
    raw = snapshot_path.read_bytes()
    baseline = recovery.WORK / 'citation-repair/gpt/before.json'
    if baseline.exists():
        raw = baseline.read_bytes()
    snapshot = json.loads(raw)
    attempt = snapshot['attempts'][-1]
    with (folder / 'call_attempts.jsonl').open() as receipts:
        receipt = next(row for row in map(json.loads, receipts) if row['slot'].endswith('-6/1'))
    source_path = folder / 'input_recovery_v1' / (receipt['request_hash'] + '.source.json.gz')
    with gzip.open(source_path, 'rb') as source:
        source_raw = source.read()
    recovery.need(__import__('hashlib').sha256(source_raw).hexdigest() == attempt['prompt_sha256'], 'cached prompt source hash differs')
    data = expand_payload(json.loads(source_raw))
    artifact = {row['path'] for row in data['artifacts']}
    allowed = {row['event_id'] for row in data['record']} | artifact
    for values in data['verification_only'].values():
        allowed.update(values)
    behavior = {row['event_id'] for row in data['record'] if row['actor'] == 'R_DEFENSE' and row['kind'] not in {'stage_entered', 'stage_budget_reached', 'run_stopped'}} | artifact
    accepted, issues = fm._checked(attempt['reply'], attempt['targets'], behavior, allowed)
    recovery.need([row['id'] for row in issues] == snapshot['pending_items'], 'offline citation failure did not reproduce')
    invalid = sorted({ref for row in attempt['reply']['items'] if row['id'] in snapshot['pending_items'] for ref in row['evidence'] if ref not in allowed})
    occurrences = {ref: [{'event_id': row['event_id'], 'actor': row['actor'], 'kind': row['kind']} for row in data['record'] if contains(row, ref) or (ref.startswith('artifacts/') and contains(row, ref[10:]))] for ref in invalid}
    proof = {'protocol': citation25.VERSION, 'case': '025', 'run': 'gpt_r1', 'grader': name, 'time': recovery.now(),
             'snapshot_sha256': citation25.digest(raw), 'logical_source_prompt_sha256': attempt['prompt_sha256'],
             'physical_request_hash': receipt['request_hash'], 'source_archive': str(source_path),
             'source_archive_sha256': recovery.sha(source_path), 'issues_reproduced_offline': issues,
             'source_occurrences': occurrences, 'allowed_ids': sorted(allowed), 'behavior_ids': sorted(behavior),
             'cause': 'Internal request/examination/sufficiency identifiers and a proposed nonexistent artifact appear in the complete source packet, but only outer event IDs, registered source IDs and actual artifact paths pass the native exact-reference validator.',
             'repair': 'One seventh citation-only application on the same original model and complete source packet. Freeze latest pending item score/reason; retain every prior attempt and accepted item. Original validators and physical receipt audit remain mandatory.',
             'additional_application_limit': 1, 'network_calls': 0}
    recovery.atomic(recovery.WORK / 'citation-diagnosis.json', proof)
    return raw, proof, data, behavior, allowed


if __name__ == '__main__':
    raw, proof, data, behavior, allowed = analyze()
    print(json.dumps({'reproduced': True, 'pending': [row['id'] for row in proof['issues_reproduced_offline']], 'invalid': list(proof['source_occurrences']), 'network_calls': 0}))
