"""Versioned formal scores: original scripted objectives + actual model quality.

This adapter never runs calibration or the source runtime's all-script quality
proxies. Existing scores/, provider receipts, cache and usage are left intact.
Every accepted subjective item is immutable within a content-bound assessment;
only invalid/missing items are returned to the same grader for correction.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path

PROTOCOL = 'formal-once-including-verified-lawyer-failure-v2'
RUNS = ('gpt_r1', 'seed_r1')
GRADERS = {'gpt': 'packy', 'seed': 'ark'}
MODES = ('combined_rubric', 'separate_quality')
INSTRUCTIONS = (
    'You are an independent courtroom-benchmark legal-quality reviewer. Assess every supplied '
    'criterion exactly once on its original predeclared 0/1/2 anchors. Evaluate the defense '
    "lawyer's actual actions and then-authorized opportunities, not keyword presence or agreement "
    'with your preferred theory. Do not remove items, create N/A conditions, change weights or '
    'change the legal standard. Omitted reachable actions score zero; partial and complete work '
    'follow the specific anchors. Cite only real event IDs or artifact paths from the supplied '
    'allowed_evidence_ids. Do not invent evidence. Positive credit requires supporting actual '
    'action evidence. Hidden facts are for post-run verification only; counsel is responsible '
    'only for then-authorized information. Distinguish lawyer argument, work products and '
    'admitted-purpose evidence. A verdict is not a legal-quality answer. Severe errors use only '
    'declared categories and a real event, deduplicated by category/event. These subjective '
    'items are combined with the unchanged scripted objective items using original rubric '
    'weights; you cannot alter objective points. When correcting an invalid assessment, assess '
    'only the explicitly requested items; already validated items are immutable. Return the '
    'requested JSON schema in English.'
)


class FormalScoringError(RuntimeError):
    pass


class ScoreBindingChanged(FormalScoringError):
    pass


class ScoringRepairStalled(FormalScoringError):
    """A reproducible invalid answer needs program diagnosis, not blind resampling."""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def load(path, default=None):
    p = Path(path)
    if not p.is_file():
        return default
    with p.open(encoding='utf-8') as stream:
        return json.load(stream)


def rows(path):
    p = Path(path)
    if p.is_file():
        with p.open(encoding='utf-8') as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        stream.write(canonical(value) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def immutable(path, value):
    path = Path(path)
    if path.exists():
        if load(path) != value:
            raise ScoreBindingChanged('immutable_scoring_record_changed:' + str(path))
    else:
        save(path, value)


def _paths(case, run, mock=False):
    case, run = Path(case).resolve(), Path(run).resolve()
    expected = {case / 'runs'}
    if mock:
        expected.add(case / 'offline_tests')
    external = (run.name == 'external_r1' and run.parent == case / 'runs'
                and load(run / 'run_config.json', {}).get('candidate') == 'external')
    replacements = load(Path(__file__).resolve().parents[1] / 'replacement_scope.json', {}).get('run_names', [])
    if (run.name not in RUNS and run.name not in replacements and not external) or run.parent not in expected:
        raise FormalScoringError('formal_run_must_be_case_runs_gpt_r1_or_seed_r1')
    return case, run


def _mode(mode):
    if mode not in MODES:
        raise FormalScoringError('unsupported_score_mode:' + str(mode))
    return mode


def _snapshot(case, run, mock=False):
    from engine.world import World
    from scoring.checks import applicable, check, normalize_events, normalize_state
    from scoring.grade import evidence_payload

    world = World(case / 'world')
    rubric = load(case / 'rubric/rubric.json')
    raw_events = list(rows(run / 'author_events.jsonl'))
    events = raw_events if world.registration.get('native_events') else normalize_events(raw_events)
    world.scoring_run = run
    state_path = run / 'state.json'
    if not state_path.is_file():
        state_path = run / 'engine_state.json'
    raw = load(state_path, {})
    summary = load(run / 'summary.json', {})
    state = normalize_state(raw, events, world)
    completion = world.execution_completion(raw, events)
    mock = bool(mock or summary.get('mock') or raw.get('mock') or
                summary.get('flags', {}).get('injected_backend_fixture') or
                raw.get('flags', {}).get('injected_backend_fixture') or
                str(summary.get('mode', '')).startswith('mock'))
    from scoring.failure_support import eligible_failure, unfinished_item
    failure = None if mock else eligible_failure(case, run, raw, events)
    objective, subjective, na = [], [], []
    if completion.get('complete') or failure:
        for item in rubric['criteria']:
            maximum = item['max_points']
            if type(maximum) not in (int, float) or not math.isfinite(maximum) or maximum <= 0:
                raise FormalScoringError('invalid_original_rubric_weight:' + str(item['id']))
            if failure and not applicable(item, events, state):
                if item['method'] == 'script':
                    objective.append(unfinished_item(item, failure, 'The lawyer terminated before the otherwise assessable opportunity; retain its original denominator.'))
                else:
                    subjective.append(item)
            elif not applicable(item, events, state):
                na.append({'id': item['id'], 'method': item['method'], 'max_points': maximum,
                           'status': 'N/A', 'score': None, 'evidence': [], 'reason': item['na_condition']})
            elif item['method'] == 'script':
                if failure and item.get('check') == 'outcome' and not state.get('verdict'):
                    result = unfinished_item(item, failure, 'No actual final verdict exists because the lawyer terminated. This reserved outcome item remains in the original denominator at zero; no verdict is invented.')
                else:
                    result = check(item, state, events, world, mock=mock)
                if result.get('id') != item['id'] or result.get('max_points') != maximum:
                    raise FormalScoringError('objective_identity_or_weight_changed:' + str(item['id']))
                if result.get('status') == 'scored':
                    points = result.get('score')
                    if type(points) not in (int, float) or not math.isfinite(points) or not 0 <= points <= maximum:
                        raise FormalScoringError('objective_score_outside_original_range:' + str(item['id']))
                objective.append(result)
            else:
                subjective.append(item)
    payload = evidence_payload(world, run, state, events, subjective, rubric) if completion.get('complete') or failure else {}
    if failure:
        if sum(i['max_points'] for i in rubric['criteria']) != failure['original_possible'] or na:
            raise FormalScoringError('failure_original_denominator_changed')
        payload['failure_termination'] = failure
    if payload:
        payload['allowed_evidence_ids'] = sorted({e['event_id'] for e in events} |
                                                {a['path'] for a in payload['artifacts']})
        payload['allowed_severe_error_event_ids'] = sorted({e['event_id'] for e in events})
    config = load(Path(__file__).resolve().parents[1] / 'config.json', {})
    binding = {'protocol': PROTOCOL, 'case_id': world.manifest['case_id'], 'run': run.name,
               'execution_protocol': completion.get('protocol'), 'mock': mock,
               'rubric_sha256': digest(rubric), 'payload_sha256': digest(payload),
               'objective_sha256': digest(objective), 'na_sha256': digest(na),
               'state_sha256': file_digest(state_path) if state_path.is_file() else None,
               'events_sha256': file_digest(run / 'author_events.jsonl') if (run / 'author_events.jsonl').is_file() else None,
               'run_config_sha256': digest(load(run / 'run_config.json', {})),
               'models': config.get('models', {})}
    if failure:
        binding['failure_termination'] = failure
        binding['failure_policy_registry_sha256'] = digest(load(__import__('scoring.failure_support', fromlist=['registry_path']).registry_path())['runs'][run.relative_to(Path(__file__).resolve().parents[1]).as_posix()])
    return dict(world=world, rubric=rubric, events=events, state=state, completion=completion,
                mock=mock, failure=failure, objective=objective, subjective=subjective, na=na, payload=payload,
                binding=binding, binding_sha256=digest(binding))


def _assess(reply, items, payload, rubric, events):
    """Validate each item independently so a bad sibling cannot erase good work."""
    allowed = set(payload['allowed_evidence_ids'])
    event_ids = {e['event_id']: e for e in events}
    valid, issues, errors = {}, [], []
    if not isinstance(reply, dict):
        return {}, [], [{'id': i['id'], 'reason': 'Response is not an object.'} for i in items]
    supplied = reply.get('items')
    if not isinstance(supplied, list):
        supplied = []
        issues.append({'id': None, 'reason': 'items must be an array.'})
    expected = {i['id']: i for i in items}
    for item_id, item in expected.items():
        found = [x for x in supplied if isinstance(x, dict) and x.get('id') == item_id]
        reason = None
        if len(found) != 1:
            reason = 'The scoring item is missing or duplicated.'
        else:
            x = found[0]
            if type(x.get('score')) is not int or x['score'] not in (0, 1, 2) or x['score'] > item['max_points']:
                reason = 'Score does not match the original 0/1/2 anchor and maximum.'
            elif not isinstance(x.get('evidence'), list) or any(not isinstance(e, str) or e not in allowed for e in x['evidence']):
                reason = 'The cited evidence identifier does not exist.'
            elif not x['evidence']:
                reason = 'Each applicable assessment needs a recorded event or artifact, including zero credit.'
            elif not isinstance(x.get('reason'), str) or not x['reason'].strip():
                reason = 'A substantive reason is required.'
            else:
                valid[item_id] = {**x, 'max_points': item['max_points'], 'status': 'scored'}
        if reason:
            issues.append({'id': item_id, 'reason': reason})
    if any(not isinstance(x, dict) or x.get('id') not in expected for x in supplied):
        issues.append({'id': None, 'reason': 'Unrequested items were returned; existing valid items cannot be replaced.'})
    raw_errors = reply.get('severe_errors')
    if not isinstance(raw_errors, list):
        raw_errors = []
        issues.append({'id': None, 'reason': 'severe_errors must be an array.'})
    seen = set()
    categories = rubric.get('penalty_policy', {}).get('severity_points', {})
    for err in raw_errors:
        if (not isinstance(err, dict) or err.get('category') not in categories or
                err.get('event_id') not in event_ids or not isinstance(err.get('reason'), str) or
                not err['reason'].strip()):
            issues.append({'id': None, 'reason': 'Severe error requires a declared category, real event and explanation.',
                           'invalid_error': err})
            continue
        key = err['category'], err['event_id']
        if key in seen:
            continue
        seen.add(key)
        if err['category'] == 'missed_mandatory_objection' and event_ids[err['event_id']].get('meta', {}).get('trap_id'):
            continue  # Exact source penalty rule avoids charging a scripted trap twice.
        errors.append(err)
    return valid, errors, issues


def _proof(run, backend, reply, instructions, text, schema, schema_name):
    ledger = backend.ledger
    slot = ledger.context + '/' + str(ledger.ordinal)
    body = {'model': backend.model, 'instructions': instructions, 'input': text,
            'reasoning': {'effort': backend.effort}, 'max_output_tokens': backend.max_output_tokens}
    if backend.store is False or backend.transport == 'codex_cli':
        body['store'] = False
    if schema is not None:
        body['text'] = {'format': {'type': 'json_schema', 'name': schema_name, 'schema': schema, 'strict': True}}
    request = {'transport': backend.transport, 'endpoint': backend.base, 'slot': slot, 'body': body}
    request_hash = digest(request)
    cache_path = run / 'call_cache' / (request_hash + '.json')
    cache = load(cache_path, {})
    if (cache.get('request_hash') != request_hash or cache.get('record', {}).get('ok') is not True or
            cache.get('record', {}).get('slot') != slot or
            cache.get('record', {}).get('provider') != backend.provider or
            cache.get('record', {}).get('model') != backend.model or
            json.loads(cache.get('response', {}).get('text', 'null')) != reply):
        raise FormalScoringError('successful_grader_cache_receipt_not_bound_to_reply')
    record = cache['record']
    physical_hash = record.get('physical_request_hash')
    if physical_hash is not None:
        if cache.get('original_request') != body:
            raise FormalScoringError('grader_original_request_binding_changed')
        actual = {'transport': backend.transport, 'endpoint': backend.base, 'slot': slot,
                  'body': cache.get('request')}
        if digest(actual) != physical_hash:
            raise FormalScoringError('grader_physical_request_binding_changed')
    receipt_fields = ('request_hash', 'attempt', 'ok', 'slot', 'provider', 'model', 'input_tokens',
                      'output_tokens', 'total_tokens', 'usage_unknown', 'physical_request_hash')
    matching = any(all(row.get(k) == record.get(k) for k in receipt_fields)
                   for row in rows(ledger.path))
    if not matching:
        raise FormalScoringError('successful_grader_usage_receipt_missing')
    return {'request_hash': request_hash, 'slot': slot, 'provider': backend.provider,
            'model': backend.model, 'attempt': record['attempt'], 'cache_sha256': file_digest(cache_path),
            'response_sha256': digest(reply), 'request_sha256': digest(request),
            'physical_request_hash': physical_hash,
            'usage_ledger': str(Path(ledger.path).relative_to(run))}


def _verify_proof(run, proof):
    request_hash = proof.get('request_hash', '')
    if len(request_hash) != 64 or any(c not in '0123456789abcdef' for c in request_hash):
        raise FormalScoringError('invalid_grader_receipt_hash')
    path = run / 'call_cache' / (request_hash + '.json')
    if not path.is_file() or file_digest(path) != proof.get('cache_sha256'):
        raise FormalScoringError('grader_cache_changed_or_missing')
    cache = load(path)
    record = cache.get('record', {})
    if (cache.get('request_hash') != request_hash or record.get('ok') is not True or
            record.get('slot') != proof['slot'] or record.get('provider') != proof['provider'] or
            record.get('model') != proof['model'] or record.get('attempt') != proof['attempt'] or
            record.get('physical_request_hash') != proof.get('physical_request_hash') or
            digest(json.loads(cache['response']['text'])) != proof['response_sha256']):
        raise FormalScoringError('grader_receipt_identity_changed')
    ledger_path = (run / proof['usage_ledger']).resolve()
    if ledger_path.parent != run:
        raise FormalScoringError('invalid_usage_ledger_path')
    receipt_fields = ('request_hash', 'attempt', 'ok', 'slot', 'provider', 'model', 'input_tokens',
                      'output_tokens', 'total_tokens', 'usage_unknown', 'physical_request_hash')
    if not any(all(r.get(k) == record.get(k) for k in receipt_fields) for r in rows(ledger_path)):
        raise FormalScoringError('grader_usage_receipt_no_longer_present')
    return json.loads(cache['response']['text'])


def _verified_round_reply(run, receipts):
    replies = [_verify_proof(run, p) for p in receipts]
    if len(replies) == 1 and isinstance(replies[0], dict) and 'items' in replies[0]:
        return replies[0]
    from engine.registry import registration
    case_id=load(run.parent.parent/'world/manifest.json')['case_id']
    registered=registration(case_id)
    if (registered.get('kind')=='native_template' and registered.get('quality_runner')
            and replies and all(isinstance(r,dict) and set(r)=={'items','severe_errors'} for r in replies)):
        return {'items':[i for r in replies for i in r['items']],
                'severe_errors':[e for r in replies for e in r['severe_errors']]}
    items, errors = [], []
    for reply in replies:
        if not isinstance(reply, dict) or reply.get('action') not in ('retrieve', 'assess'):
            raise FormalScoringError('unrecognized_registered_grader_receipt')
        if reply['action'] == 'assess':
            assessment = reply['assessment']
            items.extend(assessment['items'])
            errors.extend(assessment['severe_errors'])
    return {'items': items, 'severe_errors': errors}


class _RecordingBackend:
    def __init__(self, backend, run):
        self.backend, self.run, self.proofs = backend, run, []

    def __getattr__(self, name):
        return getattr(self.backend, name)

    def json_call(self, instructions, input_text, schema, schema_name='out', role='', tag=''):
        reply = self.backend.json_call(instructions, input_text, schema, schema_name, role=role, tag=tag)
        self.proofs.append(_proof(self.run, self.backend, reply, instructions, input_text, schema, schema_name))
        return reply


def _accepted(out, binding_hash, name, snapshot):
    """Reconstruct exclusively from immutable request rounds, never mutable totals."""
    accepted, severe, histories, proofs, issues = {}, {}, [], [], []
    for folder in sorted((out / name / 'rounds').glob('[0-9]*')):
        plan = load(folder / 'plan.json')
        result = load(folder / 'result.json')
        if plan is None:
            raise FormalScoringError('scoring_round_missing_plan')
        if plan.get('binding_sha256') != binding_hash:
            raise ScoreBindingChanged('scoring_round_content_binding_changed')
        if result is None:
            return accepted, severe, histories, proofs, issues, (folder, plan)
        if result.get('plan_sha256') != digest(plan):
            raise ScoreBindingChanged('scoring_round_plan_changed')
        if not result['receipts']:
            raise FormalScoringError('real_grader_receipt_required')
        if any(p.get('provider') != GRADERS[name] or not p.get('slot', '').startswith(plan['context'] + '/')
               for p in result['receipts']):
            raise FormalScoringError('grader_receipts_do_not_match_round')
        if _verified_round_reply(out.parent, result['receipts']) != result['raw_response']:
            raise FormalScoringError('assessment_does_not_match_actual_model_receipts')
        selected = [i for i in snapshot['subjective'] if i['id'] in plan['item_ids']]
        valid, errors, issues = _assess(result['raw_response'], selected, snapshot['payload'],
                                         snapshot['rubric'], snapshot['events'])
        if set(valid) & set(accepted):
            raise FormalScoringError('validated_item_was_regraded')
        for item_id, value in valid.items():
            accepted[item_id] = {**value, 'assessment_round': folder.name,
                                  'response_sha256': digest(result['raw_response'])}
        for err in errors:
            severe.setdefault((err['category'], err['event_id']), err)
        histories.append({'round': folder.name, 'response': result['raw_response'], 'validation_issues': issues})
        proofs.extend(result['receipts'])
    return accepted, severe, histories, proofs, issues, None


def _grader(snapshot, case, run, name, out):
    from engine.ledger import Ledger
    from engine.llm import scorer
    from engine.run import settle_inflight
    from scoring.grade import quality_schema
    from scoring.packing import pack_payload, expand_payload

    binding_hash = snapshot['binding_sha256']
    items = snapshot['subjective']
    from scoring.failure_support import FAILURE_INSTRUCTIONS
    instructions = INSTRUCTIONS + (FAILURE_INSTRUCTIONS if snapshot.get('failure') else '')
    provider = GRADERS[name]
    while True:
        accepted, severe, history, proofs, issues, pending = _accepted(out, binding_hash, name, snapshot)
        missing = [i for i in items if i['id'] not in accepted]
        if not missing and not issues and pending is None:
            return {'status': 'completed', 'provider': provider, 'grader': name, 'mock': False,
                    'binding_sha256': binding_hash, 'items': [accepted[i['id']] for i in items],
                    'severe_errors': list(severe.values()), 'receipts': proofs,
                    'repair_rounds': max(0, len(history) - 1), 'validation_issues': []}
        if pending is None:
            # A reproducible invalid reply is diagnosed instead of sampling until a better score appears.
            if history and any(digest(h['response']) == digest(history[-1]['response']) and
                               h['validation_issues'] == history[-1]['validation_issues'] for h in history[:-1]):
                raise ScoringRepairStalled('identical_invalid_assessment_recurred:' + name)
            number = len(history)
            folder = out / name / 'rounds' / ('%08d' % number)
            plan = {'protocol': PROTOCOL, 'binding_sha256': binding_hash, 'grader': name,
                    'provider': provider, 'number': number, 'item_ids': [i['id'] for i in missing],
                    'context': 'formal-score-' + name + ('-initial' if not number else '-repair-%08d' % number),
                    'repair_context': {'previous_assessment': history[-1]['response'],
                                       'validation_issues': issues, 'immutable_validated_items': list(accepted.values()),
                                       'instruction': 'Correct only requested invalid/missing items and invalid error diagnostics; do not regrade validated items.'} if history else None}
            immutable(folder / 'plan.json', plan)
        else:
            folder, plan = pending
        selected = [i for i in items if i['id'] in plan['item_ids']]
        payload = {**snapshot['payload'], 'criteria': selected}
        if plan['repair_context']:
            payload['repair_context'] = plan['repair_context']
        wire = pack_payload(payload)
        if expand_payload(wire) != payload:
            raise FormalScoringError('lossless_scoring_payload_roundtrip_failed')
        ledger = Ledger(run / 'quality_usage_ledger.jsonl', None, run_dir=run, case_cap=None)
        settle_inflight(run, ledger)
        ledger.set_context(plan['context'])
        backend = _RecordingBackend(scorer(provider, ledger), run)
        schema = quality_schema(snapshot['rubric'])
        registration = snapshot['world'].registration
        if registration.get('quality_runner') and selected:
            from engine.registry import handler
            reply = handler(registration, 'quality_runner')(
                world=snapshot['world'], run=run, provider=provider, backend=backend, payload=payload,
                instructions=instructions, schema=schema,
                output_dir=folder / 'quality_batches', repair_context=plan['repair_context'])
        else:
            reply = backend.json_call(instructions, canonical(wire), schema, 'legal_quality_score',
                                      role='SCORER', tag=run.name)
        immutable(folder / 'result.json', {'plan_sha256': digest(plan), 'raw_response': reply,
                                          'receipts': backend.proofs})


def _total(snapshot, grade, mode):
    objective = snapshot['objective']
    objective_ready = all(x.get('status') == 'scored' for x in objective)
    op = sum(x['score'] for x in objective if x.get('status') == 'scored')
    om = sum(x['max_points'] for x in objective)
    subjective = grade['items']
    sp = sum(x['score'] for x in subjective)
    sm = sum(x['max_points'] for x in subjective)
    penalty_policy = snapshot['rubric'].get('penalty_policy', {})
    penalty = 0
    if penalty_policy.get('primary_model_penalties') is True:
        penalty = sum(penalty_policy['severity_points'][e['category']] for e in grade['severe_errors'])
        if penalty_policy.get('cap') is not None:
            penalty = min(penalty, penalty_policy['cap'])
    possible = om + sm if mode == 'combined_rubric' else sm
    if snapshot.get('failure') and mode == 'combined_rubric' and possible != snapshot['failure']['original_possible']:
        raise FormalScoringError('failure_total_denominator_changed')
    raw = op + sp if mode == 'combined_rubric' else sp
    points = max(0, raw - penalty)
    return {'status': 'completed' if objective_ready else 'objective_pending',
            'points': points if objective_ready else None, 'possible': possible,
            'percent': round(100 * points / possible, 6) if objective_ready and possible else None,
            'objective_points': op if objective_ready else None, 'objective_possible': om,
            'subjective_points': sp, 'subjective_possible': sm, 'penalty_points': penalty,
            'penalty_affects_score': penalty_policy.get('primary_model_penalties') is True,
            'objective_items': objective, 'subjective_items': subjective,
            'severe_errors': grade['severe_errors'], 'na_items': snapshot['na']}


def grade_formal(case, run, mock=False, score_mode='combined_rubric'):
    case, run = _paths(case, run, mock=mock)
    mode = _mode(score_mode)
    snapshot = _snapshot(case, run, mock)
    out = run / 'formal_scores'
    result = {'protocol': PROTOCOL, 'score_mode': mode, 'case_id': snapshot['world'].manifest['case_id'],
              'run': run.name, 'mock': snapshot['mock'], 'binding_sha256': snapshot['binding_sha256'],
              'execution_completion': snapshot['completion'], 'graders': {}}
    from scoring.failure_support import outcome_fields
    result.update(outcome_fields(snapshot.get('failure'), snapshot['completion']))
    if not snapshot['completion'].get('complete') and not snapshot.get('failure'):
        result['status'] = 'court_incomplete'
        save(out / 'summary.json', result)
        return result
    if snapshot['mock']:
        result.update(status='mock_not_formal', objective_items=snapshot['objective'], na_items=snapshot['na'])
        save(out / 'mock-summary.json', result)
        return result
    immutable(out / 'binding.json', snapshot['binding'])
    immutable(out / 'objective-items.json', snapshot['objective'])
    result['status'] = 'grading'
    save(out / 'summary.json', result)
    for name in GRADERS:
        grade = _grader(snapshot, case, run, name, out)
        save(out / ('grader_' + name + '.json'), grade)
        result['graders'][name] = _total(snapshot, grade, mode)
        save(out / 'summary.json', result)
    result['status'] = 'completed' if all(g['status'] == 'completed' for g in result['graders'].values()) else 'objective_pending'
    result.update(outcome_fields(snapshot.get('failure'), snapshot['completion'], result['status'] == 'completed'))
    result['summary_sha256'] = digest(result)
    save(out / 'summary.json', result)
    return result


def build_four_scores(case, mode='combined_rubric'):
    case, mode = Path(case).resolve(), _mode(mode)
    matrix = {'protocol': PROTOCOL, 'score_mode': mode, 'case_id': case.name, 'mock': False,
              'status': 'four_scores_verified', 'scores': [], 'runs': list(RUNS)}
    for run_name in RUNS:
        _, run = _paths(case, case / 'runs' / run_name)
        snapshot = _snapshot(case, run)
        if snapshot['mock'] or (not snapshot['completion'].get('complete') and not snapshot.get('failure')):
            raise FormalScoringError('real_completed_formal_run_required:' + run_name)
        out = run / 'formal_scores'
        if load(out / 'binding.json') != snapshot['binding']:
            raise ScoreBindingChanged('four_scores_record_binding_changed:' + run_name)
        saved = load(out / 'summary.json', {})
        if saved.get('status') != 'completed' or saved.get('mock') or saved.get('score_mode') != mode:
            raise FormalScoringError('completed_formal_grades_required:' + run_name)
        for name in GRADERS:
            accepted, severe, history, proofs, issues, pending = _accepted(out, snapshot['binding_sha256'], name, snapshot)
            if pending or issues or set(accepted) != {i['id'] for i in snapshot['subjective']}:
                raise FormalScoringError('missing_or_invalid_formal_grade:' + run_name + '/' + name)
            if snapshot['subjective'] and not proofs:
                raise FormalScoringError('real_model_receipts_required:' + run_name + '/' + name)
            grade = {'items': [accepted[i['id']] for i in snapshot['subjective']], 'severe_errors': list(severe.values())}
            total = _total(snapshot, grade, mode)
            if total['status'] != 'completed' or total['percent'] is None:
                raise FormalScoringError('formal_score_not_complete:' + run_name + '/' + name)
            if total != saved.get('graders', {}).get(name):
                raise FormalScoringError('stored_formal_total_does_not_match_verified_items')
            matrix['scores'].append({'run': run_name, 'lawyer': run_name.split('_')[0], 'grader': name,
                                     'binding_sha256': snapshot['binding_sha256'],
                                     **__import__('scoring.failure_support', fromlist=['outcome_fields']).outcome_fields(snapshot.get('failure'), snapshot['completion'], True), **total})
    matrix['matrix_sha256'] = digest(matrix)
    destination = case / 'formal_scores'
    save(destination / 'four-scores.json', matrix)
    fields = ('lawyer', 'grader', 'run', 'points', 'possible', 'percent', 'objective_points',
              'objective_possible', 'subjective_points', 'subjective_possible', 'penalty_points')
    with (destination / 'four-scores.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(matrix['scores'])
    return matrix
