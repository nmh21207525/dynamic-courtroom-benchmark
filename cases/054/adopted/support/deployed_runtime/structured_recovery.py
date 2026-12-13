"""Project authorization for strict, uncommitted structured-output truncations.

Never repair text or resample a complete response. Keep frozen request hashes,
model/schema/parameters, original provider bodies and first-response commit.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request

from engine import llm
import transport_recovery as recovery
import judge_recovery as judge
from judge_recovery import PrefixEnd

POLICY = 'fresh8-all-structured-truncation-v1-20261210'
_installed = False


def strict_prefix(text):
    """Return evidence only for otherwise legal JSON cut off at end of input."""
    try:
        json.loads(text)
        return None
    except json.JSONDecodeError as error:
        diagnostic = {'json_error': error.msg, 'error_offset': error.pos,
                      'characters': len(text)}
    if not text.lstrip() or text.lstrip()[0] not in '{[\"-0123456789tfn':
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


def enabled(run):
    if not recovery.scoped(run):
        return False
    recovery.prefix(run)
    row = recovery.read(recovery.ROOT / 'runtime_state/structured_output_recovery.json')
    return (row.get('policy') == POLICY and row.get('enabled') is True
            and row.get('experiment_id') == recovery.EXPERIMENT
            and row.get('freeze_version') == recovery.VERSION
            and row.get('roles') == '*' and row.get('providers') == '*'
            and row.get('preserve_original_request') is True
            and row.get('only_uncommitted_strict_json_prefix') is True)


def role_policy(record):
    # Keep legacy archive policy identities stable when verifying old attempts.
    if record.get('role') == 'R_JUDGE':
        return judge.POLICY
    if re.fullmatch(r'R_JUROR_?[1-9][0-9]*', str(record.get('role', ''))):
        return judge.JUROR_POLICY
    return POLICY


def kind(record):
    if record.get('role') == 'R_JUDGE':
        return 'judge'
    if re.fullmatch(r'R_JUROR_?[1-9][0-9]*', str(record.get('role', ''))):
        return 'juror'
    return 'structured'


def diagnose(run, record, original, body, wire):
    if not enabled(run) or original is None:
        return None
    recovery.validate_record(run, record)
    from configure_services import ENDPOINTS
    provider = record.get('provider')
    fmt = body.get('text', {}).get('format', {})
    if (record.get('ok') is not False or record.get('terminal_response') is not True
            or not isinstance(record.get('role'), str) or not record['role']
            or provider not in ENDPOINTS or record.get('error_code') not in judge.ERRORS
            or not record['slot'].startswith(recovery.prefix(run))
            or fmt.get('type') != 'json_schema' or fmt.get('strict') is not True
            or not isinstance(fmt.get('schema'), dict)
            or body.get('model') != record['model'] or wire.get('model') != record['model']
            or original.get('original_request') != body or original.get('request') != wire
            or original.get('request_hash') != record['request_hash']):
        return None
    for field, request in [('request_hash', body), ('physical_request_hash', wire)]:
        expected = {'transport': 'http', 'endpoint': ENDPOINTS[provider],
                    'slot': record['slot'], 'body': request}
        if hashlib.sha256(llm.canonical(expected).encode()).hexdigest() != record[field]:
            return None
    payload = original['rejected_response']
    if (not isinstance(payload, dict) or payload.get('error') is not None
            or payload.get('status') not in ('completed', 'incomplete')
            or not isinstance(payload.get('id'), str) or not payload['id']):
        return None
    if any(part.get('type') == 'refusal' for item in payload.get('output', [])
           if isinstance(item, dict) for part in item.get('content', []) if isinstance(part, dict)):
        return None
    details = payload.get('incomplete_details')
    if details and (not isinstance(details, dict)
                    or details.get('reason') not in ('max_output_tokens', 'max_tokens', 'length')):
        return None
    try:
        identity = llm.response_model_identity(provider, ENDPOINTS[provider], record['model'], payload.get('model'))
        usage = llm._usage(payload)
        # Missing identity/usage stays recorded as unknown. A strict raw prefix
        # is still recoverable; the eventual accepted response must satisfy the
        # original identity and usage checks in the transport adapter.
        if any(record.get(k) != usage[k] for k in ('input_tokens', 'output_tokens', 'total_tokens')):
            return None
        evidence = strict_prefix(llm._extract_text(payload))
    except (llm.BackendError, TypeError, ValueError):
        return None
    if evidence is None:
        return None
    endings = []
    def visit(value, path=''):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ('finish_reason', 'stop_reason'):
                    endings.append({'path': path + '/' + key, 'value': item})
                elif isinstance(item, (dict, list)):
                    visit(item, path + '/' + key)
        elif isinstance(value, list):
            for i, item in enumerate(value):
                visit(item, path + '/' + str(i))
    visit(payload)
    return {**evidence, 'raw_response_id': payload['id'], 'outer_status': payload.get('status'),
            'requested_max_output_tokens': wire.get('max_output_tokens'),
            'reported_max_output_tokens': payload.get('max_output_tokens'),
            'incomplete_details': details, 'finish_reasons': endings, 'usage': payload.get('usage'),
            'schema_sha256': hashlib.sha256(llm.canonical(fmt['schema']).encode()).hexdigest(),
            'cause': 'inner_json_is_unfinished_at_end_of_original_response; provider_cause_not_established',
            'retrieval_404_used_as_evidence': False}


def retrieve_original(run, record, original):
    """GET an original reply at most once per failed physical attempt; never POST."""
    key = record['request_hash']
    folder = run / 'structured_original_lookup'
    proof_path = folder / (key + '-' + str(record['attempt']) + '.json')
    if proof_path.exists():
        return recovery.cached(run, key)
    payload = original['rejected_response']; identifier = payload['id']
    provider = record['provider']
    proof = {'policy': POLICY, 'request_hash': key, 'attempt': record['attempt'],
             'response_id': identifier, 'provider': provider, 'method': 'GET',
             'new_model_generation_requests': 0, 'epoch': time.time()}
    from configure_services import ENDPOINTS
    try:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', identifier):
            raise ValueError('unsafe_original_response_identifier')
        credential = os.environ.get('PACKY_API_KEY' if provider == 'packy' else 'ARK_API_KEY')
        if not credential:
            proof['outcome'] = 'protected_credential_not_loaded_recheck_before_dispatch'
            return None
        request = urllib.request.Request(ENDPOINTS[provider].rstrip('/') + '/responses/' + identifier,
            method='GET', headers={'Authorization': 'Bearer ' + credential,
                                   'User-Agent': 'maxloop-legal-benchmark/1.0'})
        with llm.open_fixed_endpoint(request, timeout=25) as response:
            raw = response.read(16 * 1024 * 1024 + 1)
            proof['http_status'] = response.status
        proof['body_sha256'] = hashlib.sha256(raw).hexdigest()
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError('original_response_retrieval_size_limit')
        value = json.loads(raw)
        recovery.immutable(folder / (key + '-' + str(record['attempt']) + '-payload.json'), value)
        if value.get('id') != identifier or value.get('status') != 'completed' or value.get('error') is not None:
            raise ValueError('original_response_not_complete_or_wrong_identity')
        identity = llm.response_model_identity(provider, ENDPOINTS[provider], record['model'], value.get('model'))
        usage = llm._usage(value); text = llm._extract_text(value)
        llm._validate(llm._json_response(text), original['original_request']['text']['format']['schema'])
        if identity['match'] == 'not_reported' or usage['usage_unknown']:
            raise ValueError('original_response_receipt_incomplete')
        accepted = {**record, 'ok': True, **usage, 'reported_model': identity['reported_model'],
                    'model_identity_match': identity['match'], 'recovered_by_get': True}
        for k in ('error_code', 'detail', 'retry_kind', 'terminal_response'):
            accepted.pop(k, None)
        saved = recovery.publish_receipt(run, {'request_hash': key,
            'original_request': original['original_request'], 'request': original['request'],
            'record': accepted, 'response': {'text': text, 'raw_id': identifier,
                'usage': usage, 'model_identity': identity}})
        proof.update(outcome='complete_original_response_reused', accepted_attempt=saved['record']['attempt'])
        return saved
    except urllib.error.HTTPError as error:
        raw = error.read(65536)
        proof.update(http_status=error.code, body_sha256=hashlib.sha256(raw).hexdigest(),
                     outcome='original_response_not_retrieved')
    except Exception as error:
        proof.update(outcome='original_response_not_retrieved', error_type=type(error).__name__)
    finally:
        # A missing credential is not a completed lookup. The worker retries GET
        # after normal protected-configuration loading before any next POST.
        if proof.get('outcome') != 'protected_credential_not_loaded_recheck_before_dispatch':
            recovery.immutable(proof_path, proof)
    return None


def install(root, manifest):
    global _installed, strict_prefix
    if manifest.get('structured_output_policy') != POLICY:
        raise RuntimeError('structured_output_policy_manifest_missing')
    if _installed:
        return
    row = recovery.read(root / 'runtime_state/structured_output_recovery.json')
    if (row.get('policy') != POLICY or row.get('experiment_id') != recovery.EXPERIMENT
            or row.get('freeze_version') != recovery.VERSION or row.get('enabled') is not True
            or row.get('roles') != '*' or row.get('providers') != '*'):
        raise RuntimeError('structured_output_runtime_enrollment_missing')
    old_diagnose, old_authorized, old_role = judge.diagnose, judge.authorized, judge.role_allowed
    old_allow = judge.allow_retry
    judge.ERRORS = tuple(dict.fromkeys((*judge.ERRORS, 'usage_missing', 'invalid_response_receipt')))
    def check(run, record, original, body, wire):
        if enabled(run):
            return diagnose(run, record, original, body, wire)
        return old_diagnose(run, record, original, body, wire)
    def allow(run, record, body, wire, settings):
        if enabled(run):
            if recovery.cached(run, record['request_hash']) is not None:
                return True
            original = judge.original_io(run, record)
            if check(run, record, original, body, wire) is None:
                return False
            if retrieve_original(run, record, original) is not None:
                evidence = check(run, record, original, body, wire)
                history = run / (kind(record) + '_truncation_history') / (
                    record['request_hash'] + '-' + str(record['attempt']) + '.json')
                recovery.immutable(history, {'policy': role_policy(record), 'record': record,
                    'original_io': original, 'diagnostic': evidence})
                return True
        return old_allow(run, record, body, wire, settings)
    judge.diagnose = check
    judge.authorized = lambda run: enabled(run) or old_authorized(run)
    judge.role_allowed = lambda run, role: bool(role) if enabled(run) else old_role(run, role)
    judge.policy_for = role_policy
    judge.kind_for = kind
    judge.allow_retry = allow
    _installed = True


def ensure_watcher(root, folder):
    """Every normal runtime entry restores the detached recovery watcher."""
    import subprocess
    import sys
    import run_batch as batch
    state = root / 'runtime_state/structured_output_watch'; state.mkdir(exist_ok=True)
    with recovery.locked(state / 'launch.lock'):
        if batch.lock_held(state / 'watch.lock'):
            return
        with (state / 'watch.log').open('a') as stream:
            child = subprocess.Popen([sys.executable, '-B', '-u', str(folder / 'structured_watch.py'), str(root)],
                cwd=root, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True)
        llm.atomic(state / 'launch.json', {'pid':child.pid, 'policy':POLICY, 'epoch':time.time(), 'overlay':str(folder)})
