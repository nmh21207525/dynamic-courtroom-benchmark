import copy
import hashlib
import json
from pathlib import Path
import zipfile
import types

ROOT = Path(r'/srv/example-user/court-old-watch/cases/025').resolve()
HOME = Path(r'/srv/example-user').resolve()
BASE = ROOT / 'work/citation-repair'
VERSION = '025-source-bound-citation-only-v1'


def need(value, message):
    if not value:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else canonical(value).encode()).hexdigest()


def baseline(run, name):
    folder = BASE / name
    proof = json.loads((folder / 'proof.json').read_text())
    raw = (folder / 'before.json').read_bytes()
    need(run.name == 'gpt_r1' and run.parent.parent.name == '025_Sahlolbei', 'citation repair scope differs')
    need(proof['protocol'] == VERSION and proof['snapshot_sha256'] == digest(raw), 'citation repair snapshot differs')
    prior = json.loads(raw)
    need(len(prior['attempts']) == 6 and prior['attempts'][-1]['state'] == 'returned', 'citation repair requires six settled applications')
    need(all(issue['reason'] == 'unknown_evidence_reference' for issue in prior['validation_issues']), 'citation repair cannot replace substantive assessment')
    return prior, proof


def authorized(run, name):
    if not (BASE / name / 'proof.json').exists():
        return False
    baseline(run, name)
    return True


def unsent(run, name, snapshot):
    path = BASE / name / 'unsent-proof.json'
    if name != 'gpt' or run.name != 'gpt_r1' or not path.exists():
        return False
    proof = json.loads(path.read_text())
    raw = (path.parent / 'unsent-before.json').read_bytes()
    need(digest(raw) == proof['snapshot_sha256'], 'unsent snapshot changed')
    if snapshot != json.loads(raw):
        return False
    with (run / 'scores/model_subset/gpt/call_attempts.jsonl').open() as source:
        receipts = [json.loads(line) for line in source if line.strip()]
    receipt = proof['receipt']
    need(proof['request_not_sent'] and receipt['detail'] == 'permission_denied: outside requested case/run/scorer; nothing sent' and receipt['request_state_advanced'] is False, 'unsent receipt is not a local gate rejection')
    return bool(receipts[-1] == receipt and not (run / 'scores/model_subset/gpt/call_cache' / (receipt['request_hash'] + '.json')).exists())


def install_runtime_guards():
    import grade25
    original = grade25.guard
    if getattr(original, '_citation25_unsent', False):
        return

    def guard(run, name, snapshot, *, require_retryable):
        if unsent(run, name, snapshot):
            return
        return original(run, name, snapshot, require_retryable=require_retryable)

    guard._citation25_unsent = True
    grade25.guard = guard


def install_physical():
    import physical
    if getattr(physical, '_citation25_scope', False):
        return
    with zipfile.ZipFile(ROOT / 'launcher.zip') as archive:
        source = archive.read('physical.py').decode()
    old = "r'-[0-9a-f]{12}-[1-6]/1'"
    need(source.count(old) == 1, 'physical scorer gate source changed')
    namespace = dict(vars(physical))
    exec(compile(source.replace(old, "r'-[0-9a-f]{12}-[1-7]/1'"), 'private-citation25-physical', 'exec'), namespace)
    extended = types.FunctionType(namespace['_scope'].__code__, vars(physical), '_scope')
    original = physical._scope

    def scope(home, case, backend, body):
        pending = physical._inflight(Path(backend.ledger.run_dir))
        if not str(pending.get('slot', '')).endswith('-7/1'):
            return original(home, case, backend, body)
        if case != '025' or Path(home).resolve() != HOME or Path(backend.ledger.run_dir) != HOME / 'court_hub_fixed4_v4/runtimes/registered/025_Sahlolbei/runs/gpt_r1/scores/model_subset/gpt':
            return False
        prior, proof = baseline(Path(backend.ledger.run_dir).parents[2], 'gpt')
        authority = json.loads((BASE / 'gpt/unsent-proof.json').read_text())
        receipt = authority['receipt']
        if pending.get('request_hash') != receipt['request_hash'] or not 1 <= pending.get('attempt', 0) <= physical.MAX_PHYSICAL_ATTEMPTS:
            return False
        return extended(home, case, backend, body)

    physical._scope = scope
    physical._citation25_scope = True


def render(packet, run, name, number, ordinary):
    if number != 7:
        return ordinary(packet)
    prior, proof = baseline(run, name)
    targets = prior['pending_items']
    need([row['id'] for row in packet['criteria']] == targets, 'citation repair targets changed')
    frozen = [row for row in prior['attempts'][-1]['reply']['items'] if row['id'] in targets]
    need(len(frozen) == len(targets), 'citation repair requires one existing decision per item')
    value = dict(packet)
    value['citation_repair'] = {
        'protocol': VERSION,
        'snapshot_sha256': proof['snapshot_sha256'],
        'instruction': 'Repair only evidence identifiers for the following existing decisions. Copy each id, score and reason EXACTLY. Return only these items. Do not reconsider points or reasons. Select evidence only when the complete original record supports that existing reason; use exact outer event_id strings or existing artifact paths. Internal request, examination, sufficiency IDs and proposed filenames inside event text are not directly citable. Do not cite nonexistent artifacts. The source locator table lists exact string occurrences, not a finding that any occurrence supports a reason. Positive credit still requires an actual defense action or work product. If the frozen decision cannot be supported, do not invent support.',
        'frozen_decisions': frozen,
        'invalid_reference_source_occurrences': proof['source_occurrences'],
    }
    return canonical(value)


def checked(original, reply, wanted, behavior, allowed, run, name, number):
    if number == 7:
        prior, proof = baseline(run, name)
        expected = {row['id']: row for row in prior['attempts'][-1]['reply']['items'] if row['id'] in prior['pending_items']}
        rows = reply.get('items', []) if isinstance(reply, dict) else []
        need(len(rows) == len(expected) and {row.get('id') for row in rows} == set(expected), 'citation repair returned different items')
        for row in rows:
            need(all(row.get(key) == expected[row['id']][key] for key in ('id', 'score', 'reason')), 'citation repair changed a frozen assessment')
        import alias25
        reply = alias25.normalize(reply, allowed, run, name)
    return original(reply, wanted, behavior, allowed)


def install():
    import grade25
    from scoring import four_model as fm
    if getattr(fm, '_citation25_installed', False):
        return
    with zipfile.ZipFile(ROOT / 'launcher.zip') as archive:
        text = archive.read('grade25.py').decode()
    replacements = {
        'LIMIT=6': 'LIMIT=7',
        'total_limit=LIMIT': 'total_limit=6',
        "extras=s['attempts'][ORIGINAL:]": "extras=s['attempts'][ORIGINAL:6]",
        'result=single(LIMIT,True)': "result=single(7 if __import__('citation25').authorized(r,n) else 6,True)",
    }
    for old, new in replacements.items():
        need(text.count(old) == 1, 'citation adapter source changed: ' + old)
        text = text.replace(old, new)
    exec(compile(text, 'private-citation25-grade25', 'exec'), vars(grade25))
    original_verify = grade25.verify_prompts

    def verify(fm, run, prepared, quality, snapshot, ordinary):
        original_verify(fm, run, prepared, quality, snapshot, ordinary)
        if len(snapshot['attempts']) < 7:
            return
        prior, proof = baseline(run, snapshot['grader'])
        need(snapshot['attempts'][:6] == prior['attempts'], 'citation repair changed previous attempts')
        current = {row['id']: row for row in snapshot['items']}
        need(all(current[row['id']] == row for row in prior['items'] if row['status'] == 'scored'), 'citation repair changed accepted item')
        data, behavior, allowed = prepared
        targets = prior['pending_items']
        index = {row['id']: row for row in quality}
        packet = fm.pack_payload({key: value for key, value in data.items() if key not in ('criteria', 'case_specific_criteria')})
        packet.update(criteria=[index[key] for key in targets], case_specific_criteria={key: data['case_specific_criteria'][key] for key in targets}, citation_rule='Use any source/event ID actually shown, but positive credit requires an actual defense action or defense artifact. Text-reference compression tokens are not evidence identifiers.', correction_note='Return exactly the requested IDs. Previous items were missing, duplicated, malformed, or lacked valid references.')
        attempt = snapshot['attempts'][6]
        need(attempt['prompt_sha256'] == hashlib.sha256(render(packet, run, snapshot['grader'], 7, ordinary).encode()).hexdigest(), 'citation repair source prompt differs')
        if attempt['state'] == 'returned':
            checked(fm._checked, attempt['reply'], targets, behavior, allowed, run, snapshot['grader'], 7)

    grade25.verify_prompts = verify
    source = Path(fm.__file__).read_text()
    replacements = {
        "good,issues=_checked(a.get('reply'),expected,behavior,allowed)": "good,issues=_citation25.checked(_checked,a.get('reply'),expected,behavior,allowed,run,name,j)",
        'txt=canonical(packet);request_id=': 'txt=_citation25.render(packet,run,name,n,canonical);request_id=',
        'good,issues=_checked(reply,missing,behavior,allowed)': 'good,issues=_citation25.checked(_checked,reply,missing,behavior,allowed,run,name,n)',
        "recover=bool(attempts and attempts[-1]['state']=='started')": "recover=bool(attempts and attempts[-1]['state']=='started') or _citation25.unsent(run,name,prior)",
    }
    for old, new in replacements.items():
        need(source.count(old) == 1, 'native citation source changed: ' + old)
        source = source.replace(old, new)
    namespace = dict(vars(fm), _citation25=__import__('citation25'))
    exec(compile(source, fm.__file__, 'exec'), namespace)
    fm._citation25 = __import__('citation25')
    fm.evaluate = types.FunctionType(namespace['evaluate'].__code__, vars(fm), 'evaluate')
    fm._citation25_installed = True
