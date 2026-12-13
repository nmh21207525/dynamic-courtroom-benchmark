"""Authorized recovery of an uncommitted environment judge's truncated JSON.

This module diagnoses a strict JSON prefix; it never repairs or submits it.
The original request body, frozen schema and first-valid receipt commit stay intact.
"""
import hashlib
import json
import time

from engine import llm
import transport_recovery as recovery

POLICY = 'fresh8-judge-json-truncation-v1-20261209'
ERRORS = ('invalid_json', 'incomplete_output')


class PrefixEnd(Exception):
    pass


def truncated_prefix(text):
    """Return evidence only for otherwise legal JSON cut off at end of input."""
    try:
        json.loads(text)
        return None
    except json.JSONDecodeError as error:
        diagnostic = {'json_error': error.msg, 'error_offset': error.pos,
                      'characters': len(text)}
    if not text.lstrip().startswith('{'):
        return None
    length = len(text)

    def spaces(i):
        while i < length and text[i] in ' \t\r\n':
            i += 1
        return i

    def need(i, why):
        if i == length:
            raise PrefixEnd(why)

    def string(i):
        if text[i] != '"':
            raise ValueError('expected_string')
        i += 1
        while True:
            need(i, 'unclosed_string')
            c = text[i]
            i += 1
            if c == '"':
                return i
            if ord(c) < 32:
                raise ValueError('unescaped_control_character')
            if c == '\\':
                need(i, 'unfinished_escape')
                c = text[i]
                i += 1
                if c == 'u':
                    for _ in range(4):
                        need(i, 'unfinished_unicode_escape')
                        if text[i] not in '0123456789abcdefABCDEF':
                            raise ValueError('invalid_unicode_escape')
                        i += 1
                elif c not in '"\\/bfnrt':
                    raise ValueError('invalid_escape')

    def value(i):
        i = spaces(i)
        need(i, 'missing_value')
        c = text[i]
        if c == '"':
            return string(i)
        if c in '{[':
            closing = '}' if c == '{' else ']'
            obj = c == '{'
            i = spaces(i + 1)
            need(i, 'unclosed_container')
            if text[i] == closing:
                return i + 1
            while True:
                if obj:
                    need(i, 'missing_object_key')
                    i = spaces(string(i))
                    need(i, 'missing_colon')
                    if text[i] != ':':
                        raise ValueError('invalid_key_separator')
                    i += 1
                i = spaces(value(i))
                need(i, 'unclosed_container')
                if text[i] == closing:
                    return i + 1
                if text[i] != ',':
                    raise ValueError('invalid_item_separator')
                i = spaces(i + 1)
                need(i, 'missing_container_item')
        if c in 'tfn':
            expected = {'t': 'true', 'f': 'false', 'n': 'null'}[c]
            for letter in expected:
                need(i, 'unfinished_literal')
                if text[i] != letter:
                    raise ValueError('invalid_literal')
                i += 1
            return i
        if c in '-0123456789':
            if c == '-':
                i += 1
                need(i, 'unfinished_number')
            if text[i] == '0':
                i += 1
            elif text[i] in '123456789':
                while i < length and text[i] in '0123456789':
                    i += 1
            else:
                raise ValueError('invalid_number')
            if i < length and text[i] == '.':
                i += 1
                need(i, 'unfinished_fraction')
                if text[i] not in '0123456789':
                    raise ValueError('invalid_fraction')
                while i < length and text[i] in '0123456789':
                    i += 1
            if i < length and text[i] in 'eE':
                i += 1
                need(i, 'unfinished_exponent')
                if text[i] in '+-':
                    i += 1
                    need(i, 'unfinished_exponent')
                if text[i] not in '0123456789':
                    raise ValueError('invalid_exponent')
                while i < length and text[i] in '0123456789':
                    i += 1
            return i
        raise ValueError('invalid_value')

    try:
        value(0)
    except PrefixEnd as error:
        return {**diagnostic, 'truncation_kind': str(error),
                'text_sha256': hashlib.sha256(text.encode()).hexdigest()}
    except (ValueError, RecursionError):
        return None
    return None


def authorized(run):
    return (recovery.scoped(run)
            and recovery.read(run / 'judge_truncation_policy.json').get('policy') == POLICY)


JUROR_POLICY = 'fresh8-juror-json-truncation-v1-20261210'


def policy_for(record):
    return POLICY if record.get('role') == 'R_JUDGE' else JUROR_POLICY


def kind_for(record):
    return 'judge' if record.get('role') == 'R_JUDGE' else 'juror'


def role_allowed(run, role):
    if role == 'R_JUDGE':
        return True
    import re
    if not isinstance(role, str) or not re.fullmatch(r'R_JUROR_?[1-9][0-9]*', role):
        return False
    enrollment = recovery.read(run / 'juror_truncation_policy.json')
    card = recovery.read(run.parents[1] / 'world/roles' / (role + '.json'))
    return (enrollment.get('policy') == JUROR_POLICY and enrollment.get('experiment_id') == recovery.EXPERIMENT
            and enrollment.get('freeze_version') == recovery.VERSION and card.get('role_id') == role)


def original_io(run, record):
    candidates = [row for row in recovery.rows(run / 'model_io.jsonl')
                  if row.get('request_hash') == record['request_hash'] and row.get('rejected_response')]
    exact = [row for row in candidates if row.get('attempt') == record['attempt']]
    if len(exact) == 1:
        return exact[0]
    # The frozen v1 writer had no attempt field and stopped after one terminal reply.
    legacy = [row for row in candidates if row.get('attempt') is None]
    terminal = [r for r in recovery.rows(run / 'call_attempts.jsonl')
                if r.get('request_hash') == record['request_hash'] and r.get('terminal_response')]
    if len(legacy) == 1 and terminal and terminal[0]['attempt'] == record['attempt']:
        return legacy[0]
    return None


def diagnose(run, record, original, body, wire):
    if not authorized(run) or original is None:
        return None
    recovery.validate_record(run, record)
    if (record.get('ok') is not False or record.get('terminal_response') is not True
            or not role_allowed(run, record.get('role')) or record.get('provider') != 'packy'
            or record.get('model') != 'gpt-6.1-sol' or record.get('error_code') not in ERRORS
            or not record['slot'].startswith(recovery.prefix(run) + 'step-')):
        return None
    fmt = body.get('text', {}).get('format', {})
    if (fmt.get('name') != 'court_reply' or fmt.get('type') != 'json_schema'
            or fmt.get('strict') is not True or not isinstance(fmt.get('schema'), dict)
            or original.get('request_hash') != record['request_hash']
            or original.get('original_request') != body or original.get('request') != wire):
        return None
    from configure_services import ENDPOINTS
    for field, request in (('request_hash', body), ('physical_request_hash', wire)):
        expected = {'transport': 'http', 'endpoint': ENDPOINTS[record['provider']],
                    'slot': record['slot'], 'body': request}
        if hashlib.sha256(llm.canonical(expected).encode()).hexdigest() != record[field]:
            return None
    payload = original['rejected_response']
    if (not isinstance(payload, dict) or payload.get('error') is not None
            or payload.get('status') not in ('completed', 'incomplete')
            or not isinstance(payload.get('id'), str) or not payload['id']):
        return None
    details = payload.get('incomplete_details')
    if details and (not isinstance(details, dict) or details.get('reason') not in ('max_output_tokens', 'max_tokens', 'length')):
        return None
    try:
        identity = llm.response_model_identity(record['provider'], ENDPOINTS[record['provider']],
                                               record['model'], payload.get('model'))
        usage = llm._usage(payload)
        if identity['match'] == 'not_reported' or usage['usage_unknown']:
            return None
        if any(record.get(key) != usage[key] for key in ('input_tokens', 'output_tokens', 'total_tokens')):
            return None
        text = llm._extract_text(payload)
        prefix = truncated_prefix(text)
    except (llm.BackendError, TypeError, ValueError):
        return None
    if not prefix:
        return None
    endings = []
    def find_endings(obj, path=''):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if key in ('finish_reason', 'stop_reason'):
                    endings.append({'path': path + '/' + key, 'value': value})
                elif isinstance(value, (dict, list)):
                    find_endings(value, path + '/' + key)
        elif isinstance(obj, list):
            for index, value in enumerate(obj):
                find_endings(value, path + '/' + str(index))
    find_endings(payload)
    return {**prefix, 'raw_response_id': payload['id'], 'outer_status': payload.get('status'),
            'requested_max_output_tokens': wire.get('max_output_tokens'),
            'reported_max_output_tokens': payload.get('max_output_tokens'),
            'incomplete_details': details, 'finish_reasons': endings,
            'usage': payload.get('usage'),
            'schema_sha256': hashlib.sha256(llm.canonical(fmt['schema']).encode()).hexdigest(),
            'cause': 'inner_json_is_unfinished_at_end_of_original_response; provider_cause_not_established',
            'retrieval_404_used_as_evidence': False}


def repeated_fault(a, b):
    if a['text_sha256'] == b['text_sha256']:
        return 'repeated_identical_truncation'
    def cap(d):
        explicit = d.get('requested_max_output_tokens') or d.get('reported_max_output_tokens')
        count = (d.get('usage') or {}).get('output_tokens')
        endings = [x['value'] for x in d['finish_reasons']]
        reason = (d.get('incomplete_details') or {}).get('reason')
        hit = reason in ('max_output_tokens', 'max_tokens', 'length') or any(
            x in ('length', 'max_tokens', 'max_output_tokens') for x in endings)
        if type(explicit) is int and explicit > 0 and (hit or count == explicit):
            return ('reported_or_requested', explicit)
        if hit and type(count) is int and count > 0:
            return ('observed_provider_limit', count)
        return None
    if cap(a) is not None and cap(a) == cap(b):
        return 'repeated_same_output_limit'
    if (a.get('usage', {}).get('output_tokens') == b.get('usage', {}).get('output_tokens')
            and a['characters'] == b['characters']):
        return 'repeated_same_output_size_requires_investigation'
    return None


def allow_retry(run, record, body, wire, settings):
    if not authorized(run):
        return False
    key = record['request_hash']
    policy = policy_for(record); kind = kind_for(record)
    # A complete accepted response is never resampled, irrespective of its decision.
    if recovery.cached(run, key) is not None or any(
            row.get('request_hash') == key and row.get('response')
            for row in recovery.rows(run / 'model_io.jsonl')):
        return False
    original = original_io(run, record)
    evidence = diagnose(run, record, original, body, wire)
    if evidence is None:
        return False
    path = run / (kind + '_truncation_history') / (key + '-' + str(record['attempt']) + '.json')
    archived = {'policy': policy, 'record': record, 'original_io': original, 'diagnostic': evidence}
    if not recovery.immutable(path, archived) and recovery.read(path) != archived:
        raise llm.BackendError('judge_truncation_original_evidence_changed')
    history = [recovery.read(p) for p in sorted(path.parent.glob(key + '-*.json'))]
    history.sort(key=lambda item: item['record']['attempt'])
    circuit = run / (kind + '_truncation_circuits') / (key + '.json')
    if circuit.exists():
        raise llm.BackendError('judge_truncation_repeated_fault', recovery.read(circuit)['reason'])
    for old in history:
        if old['record']['attempt'] == record['attempt']:
            continue
        reason = repeated_fault(old['diagnostic'], evidence)
        if reason:
            recovery.immutable(circuit, {'policy': policy, 'request_hash': key, 'reason': reason,
                'attempts': [old['record']['attempt'], record['attempt']], 'epoch': time.time(),
                'automatic_dispatch_stopped': True, 'diagnostics': [old['diagnostic'], evidence]})
            raise llm.BackendError('judge_truncation_repeated_fault', reason)
    retry = recovery.read(run / 'retry_state.json')
    if not recovery.saved_backoff_covers(retry, record):
        delay = min(settings['retry_max_seconds'], settings['retry_initial_seconds'] * 2 ** min(record['attempt'] - 1, 16))
        llm.atomic(run / 'retry_state.json', {**record, 'retry_kind': policy, 'recovery_policy': policy,
            'delay_seconds': delay, 'next_attempt_at': time.time() + delay, 'state_advanced': False})
    return True


def record_acceptance(run, saved):
    key = saved['record']['request_hash']
    policy = policy_for(saved['record']); kind = kind_for(saved['record'])
    histories = sorted((run / (kind + '_truncation_history')).glob(key + '-*.json'))
    if not histories:
        return
    proof = {'policy': policy, 'request_hash': key, 'slot': saved['record']['slot'],
             'accepted_attempt': saved['record']['attempt'], 'raw_id': saved['response']['raw_id'],
             'cache_sha256': hashlib.sha256(llm.canonical(saved).encode()).hexdigest(),
             'original_failed_attempts': [recovery.read(p)['record']['attempt'] for p in histories]}
    path = run / (kind + '_truncation_commits') / (key + '.json')
    if not recovery.immutable(path, proof) and recovery.read(path) != proof:
        raise llm.BackendError('judge_truncation_multiple_commits')
