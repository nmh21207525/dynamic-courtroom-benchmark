"""Senior Responses backend, plus optional genuine Codex transport and resume cache.

No court/summary/semantic validator is added here. Transport retries preserve
failed attempts; successful replies are reused during an interrupted step.
"""
from __future__ import annotations
import hashlib, http.client, json, math, os, random, socket, ssl, time, threading, urllib.error, urllib.request, urllib.parse
from email.utils import parsedate_to_datetime
from pathlib import Path
from .failure_policy import permanent_failure
from risk_gate import DispatchBlocked, assert_dispatch_allowed, assert_runtime_allowed, register_provider_failure
from .provider_capacity import provider_slot

class BackendError(RuntimeError):
    def __init__(self,code,detail=''):
        self.code=code; super().__init__(code+(': '+detail if detail else ''))

class ProviderResponseError(BackendError):
    """A provider error envelope, including HTTP-200 error bodies."""
    def __init__(self, diagnostic):
        super().__init__('provider_response_error', 'Provider returned an error envelope.')
        self.diagnostic=diagnostic

class StopRequested(BackendError):
    def __init__(self): super().__init__('user_stop','Stop requested. Save at the next safe point.')

def redact(value):
    import re
    text=str(value)
    for key in ('PACKY_API_KEY','ARK_API_KEY'):
        if os.environ.get(key): text=text.replace(os.environ[key],'[REDACTED]')
    text=re.sub(r'\b(?:sk-|ark-)[A-Za-z0-9_-]+','[REDACTED]',text)
    return re.sub(r'(?i)Bearer\s+[^\s\"\']+','Bearer [REDACTED]',text)

# A longer wait is an execution setting, not a change to court or rubric rules.
RECOVERY_DEFAULTS={
    'request_timeout_seconds':600,
    'heartbeat_seconds':30,
    'retry_initial_seconds':5,
    'retry_max_seconds':180,
    'retry_jitter_seconds':1,
}

def recovery_settings(config_path=None):
    path=Path(config_path) if config_path is not None else Path(__file__).resolve().parents[1]/'config.json'
    settings=dict(RECOVERY_DEFAULTS)
    if path.exists():
        value=json.loads(path.read_text(encoding='utf-8')).get('recovery',{})
        if not isinstance(value,dict):raise BackendError('invalid_recovery_config','recovery must be an object')
        settings.update({k:v for k,v in value.items() if k in settings})
    for key,value in settings.items():
        if type(value) not in (int,float) or not math.isfinite(value) or value<0:
            raise BackendError('invalid_recovery_config',key+' must be finite and nonnegative')
    if settings['request_timeout_seconds']<180:
        raise BackendError('invalid_recovery_config','request_timeout_seconds must be at least 180')
    if not 1<=settings['heartbeat_seconds']<=60:
        raise BackendError('invalid_recovery_config','heartbeat_seconds must be between 1 and 60')
    if settings['retry_initial_seconds']<=0 or settings['retry_max_seconds']<settings['retry_initial_seconds']:
        raise BackendError('invalid_recovery_config','retry_max_seconds must be at least retry_initial_seconds > 0')
    return settings

def _json_response(text):
    def invalid_constant(value):raise ValueError('nonfinite JSON constant')
    try:return json.loads(text,parse_constant=invalid_constant)
    except (json.JSONDecodeError,ValueError,UnicodeError):raise BackendError('invalid_json') from None

def _remote_diagnostic(error):
    """Classify only provider diagnostics, never prompts or answer contents."""
    if isinstance(error,ProviderResponseError):return error.diagnostic
    if isinstance(error,urllib.error.HTTPError):
        diagnostic=getattr(error,'_court_diagnostic',None)
        if diagnostic is None:
            try:
                body=error.read(65537).decode('utf-8',errors='replace')
                diagnostic={'http_status':error.code,'message':str(error),'body':body[:65536]}
                if len(body)>65536:diagnostic['diagnostic_incomplete']=True
            except Exception:
                diagnostic={'http_status':error.code,'message':str(error),'diagnostic_incomplete':True}
            error._court_diagnostic=diagnostic
        return diagnostic
    evidence=getattr(error,'evidence',None)
    if not isinstance(evidence,dict):return str(error)
    failures=[]
    for event in evidence.get('native_events') or []:
        if not isinstance(event,dict):continue
        if event.get('type') in ('error','turn.failed'):failures.append(event)
    if failures:return failures
    if getattr(error,'code','') in ('codex_process_failed','codex_execution_failed') and evidence.get('stderr_tail'):
        return evidence['stderr_tail']
    if getattr(error,'code','')=='codex_notice_requires_review':return evidence.get('diagnostics') or str(error)
    return str(error)

def _retry_after(error):
    """Honor explicit Retry-After seconds/dates when the provider supplies it."""
    headers=getattr(error,'headers',None)
    value=headers.get('Retry-After') if headers else None
    if value is None:return None
    try:
        delay=float(value)
    except (TypeError,ValueError):
        try:delay=parsedate_to_datetime(value).timestamp()-time.time()
        except (TypeError,ValueError,OverflowError):return None
    return max(0,delay) if math.isfinite(delay) else None

def canonical(value): return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def atomic(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(canonical(value),encoding='utf-8');tmp.replace(path)
def append(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a',encoding='utf-8') as f:
        f.write(canonical(value)+'\n');f.flush();os.fsync(f.fileno())
def check_stop(case):
    if (Path(case)/'STOP_REQUESTED.json').exists(): raise StopRequested()

def response_model_identity(provider,base,requested,reported):
    """Match exact names or the observed Ark Seed response alias, never prefixes.

    Ark documents the short request ID and lists the latest-version model name.
    This pair was observed in a real Responses preflight. It is an identifier
    compatibility rule, not verification of a pinned model-weight snapshot.
    """
    result={'requested_model':requested,'reported_model':reported,
            'match':'not_reported' if reported is None or reported=='' else 'exact',
            'weights_snapshot_verified':False}
    if reported is None or reported=='':return result  # Existing CLI limitation.
    if not isinstance(reported,str):raise BackendError('invalid_response','model is not a string')
    if reported==requested:return result
    endpoint=urllib.parse.urlsplit(base)
    official=(endpoint.scheme=='https' and endpoint.hostname=='ark.cn-beijing.volces.com'
              and endpoint.port in (None,443) and endpoint.path.rstrip('/')=='/api/v3'
              and not endpoint.query and not endpoint.fragment and not endpoint.username)
    if (provider=='ark' and official and requested=='doubao-seed-evolving'
            and reported=='doubao-seed-evolving-latest-version'):
        result.update(match='known_provider_alias',policy='ark-seed-response-alias-1',
                      version_note='latest-version is not a pinned model-weight snapshot')
        return result
    raise BackendError('model_identity_mismatch',f'requested={requested};reported={reported}')

def _extract_text(payload):
    if payload.get('refusal'):
        raise ProviderResponseError({'code':'safety_refusal','message':'Provider returned a structured refusal.'})
    incomplete=payload.get('incomplete_details')
    if isinstance(incomplete,dict) and incomplete.get('reason') in ('content_filter','safety','safety_filter','safety_refusal'):
        raise ProviderResponseError(incomplete)
    items=payload.get('output') or []
    if not isinstance(items,list):raise BackendError('invalid_response','output is not an array')
    for item in items:
        if isinstance(item,dict):
            if item.get('type')=='refusal' or item.get('refusal'):
                raise ProviderResponseError({'code':'safety_refusal','message':'Provider returned a structured refusal.'})
            content=item.get('content') or []
            if isinstance(content,list) and any(isinstance(part,dict) and
                    (part.get('type')=='refusal' or part.get('refusal')) for part in content):
                raise ProviderResponseError({'code':'safety_refusal','message':'Provider returned a structured refusal.'})
        if isinstance(item,dict) and item.get('type') in {
            'function_call','custom_tool_call','web_search_call','file_search_call',
            'computer_call','code_interpreter_call','image_generation_call',
            'local_shell_call','shell_call','mcp_call','mcp_list_tools','mcp_approval_request',
        }:
            raise BackendError('tool_use_blocked','Provider returned a forbidden tool event')
    if isinstance(payload.get('output_text'),str) and payload['output_text'].strip(): return payload['output_text']
    parts=[]
    for item in items:
        if not isinstance(item,dict):raise BackendError('invalid_response','output item is not an object')
        if item.get('type')=='message':
            content=item.get('content') or []
            if not isinstance(content,list):raise BackendError('invalid_response','message content is not an array')
            for c in content:
                if not isinstance(c,dict):raise BackendError('invalid_response','content item is not an object')
                if c.get('type') in ('output_text','text') and isinstance(c.get('text'),str):parts.append(c['text'])
    if parts and ''.join(parts).strip():return ''.join(parts)
    raise BackendError('empty_response')
def _usage(payload):
    u=payload.get('usage') or {}; out={}
    if not isinstance(u,dict):u={}
    for key in ('input_tokens','output_tokens','total_tokens'):
        value=u.get(key);out[key]=value if type(value) is int and value>=0 else None
    if out['total_tokens'] is None and out['input_tokens'] is not None and out['output_tokens'] is not None:
        out['total_tokens']=out['input_tokens']+out['output_tokens']
    out['usage_unknown']=any(out[k] is None for k in ('input_tokens','output_tokens','total_tokens'))
    input_details=u.get('input_tokens_details') or {};output_details=u.get('output_tokens_details') or {}
    out['cached_tokens']=input_details.get('cached_tokens') if isinstance(input_details,dict) else None
    out['reasoning_tokens']=output_details.get('reasoning_tokens') if isinstance(output_details,dict) else None
    return out

def _validate(value,schema,path=()):
    """Validate the finite JSON-schema subset used by the original court schemas."""
    def fail(reason):raise BackendError('schema_mismatch',f'path={list(path)} validator={reason}')
    if 'anyOf' in schema:
        for branch in schema['anyOf']:
            try:_validate(value,branch,path);break
            except BackendError:continue
        else:fail('anyOf')
    expected=schema.get('type')
    types=[expected] if isinstance(expected,str) else expected
    tests={'object':lambda:isinstance(value,dict),'array':lambda:isinstance(value,list),
           'string':lambda:isinstance(value,str),'integer':lambda:type(value) is int,
           'number':lambda:type(value) in (int,float),'boolean':lambda:type(value) is bool,
           'null':lambda:value is None}
    if types and not any(tests.get(t,lambda:False)() for t in types):fail('type')
    if 'enum' in schema and not any(type(value) is type(v) and value==v for v in schema['enum']):fail('enum')
    if 'const' in schema and value!=schema['const']:fail('const')
    if isinstance(value,dict):
        props=schema.get('properties',{})
        if any(k not in value for k in schema.get('required',[])):fail('required')
        if schema.get('additionalProperties') is False and set(value)-set(props):fail('additionalProperties')
        for k,v in value.items():
            if k in props:_validate(v,props[k],path+(k,))
            elif isinstance(schema.get('additionalProperties'),dict):_validate(v,schema['additionalProperties'],path+(k,))
    if isinstance(value,list):
        if len(value)<schema.get('minItems',0):fail('minItems')
        if 'maxItems' in schema and len(value)>schema['maxItems']:fail('maxItems')
        for i,v in enumerate(value):
            if 'items' in schema:_validate(v,schema['items'],path+(i,))
    if isinstance(value,str):
        if len(value)<schema.get('minLength',0):fail('minLength')
        if 'maxLength' in schema and len(value)>schema['maxLength']:fail('maxLength')
    if type(value) in (int,float):
        if 'minimum' in schema and value<schema['minimum']:fail('minimum')
        if 'maximum' in schema and value>schema['maximum']:fail('maximum')

class ResponsesBackend:
    def __init__(self,provider,model,effort,ledger,*,max_output_tokens=8192,store=None,timeout=None,role='env',config_path=None):
        self.provider=provider;self.model=model;self.effort=effort;self.ledger=ledger
        self.recovery=recovery_settings(config_path)
        self.max_output_tokens=max_output_tokens;self.store=store;self.role=role
        self.timeout=self.recovery['request_timeout_seconds'] if timeout is None else timeout
        if type(self.timeout) not in (int,float) or not math.isfinite(self.timeout) or self.timeout<=0:
            raise BackendError('invalid_timeout','Explicit timeout must be positive and finite')
        if provider=='packy':
            self.base=os.environ.get('PACKY_BASE_URL','https://cf.api.fan/v1').rstrip('/')
            self.key=os.environ.get('PACKY_API_KEY');self.transport=os.environ.get('LEGAL_PACKY_TRANSPORT','http')
        elif provider=='ark':
            self.base=os.environ.get('ARK_BASE_URL','https://ark.cn-beijing.volces.com/api/v3').rstrip('/')
            self.key=os.environ.get('ARK_API_KEY');self.transport='http'
        else:raise ValueError('unknown_provider')
        if not self.key:raise BackendError('missing_credentials',provider)
        if self.transport not in ('http','codex_cli'):raise BackendError('invalid_transport')
        self._codex=None
    def _request(self,body):
        if self.transport=='codex_cli':
            from .codex_transport import CodexTransport
            if self._codex is None:self._codex=CodexTransport(endpoint=self.base+'/responses',timeout=self.timeout)
            body={**body,'store':False}
            return self._codex.call(body)
        req=urllib.request.Request(self.base+'/responses',data=canonical(body).encode(),method='POST',headers={
          'Authorization':'Bearer '+self.key,'Content-Type':'application/json','User-Agent':'maxloop-legal-benchmark/1.0'})
        from .http_deadline import request_deadline
        import io
        started=time.monotonic()
        timing={'dispatch_started_epoch':time.time(),'timeout_seconds':self.timeout,
                'timeout_scope':'total_http_request','phase':'connect_or_headers'}
        self._last_transport=timing
        path=getattr(self,'_active_transport_path',None)
        def persist():
            if path is not None:atomic(path,timing)
        def received_headers(resp):
            headers=getattr(resp,'headers',None)
            timing.update(phase='response_body',headers_received_epoch=time.time(),
                          http_status=getattr(resp,'status',getattr(resp,'code',None)))
            timing['response_headers']={name:headers.get(name) for name in
                ('x-request-id','request-id','x-amzn-requestid','traceparent','content-length')
                if headers is not None and headers.get(name) is not None}
            persist()
        persist()
        raw=None
        try:
            with request_deadline(self.timeout):
                try:
                    with urllib.request.urlopen(req,timeout=self.timeout) as resp:
                        received_headers(resp)
                        raw=resp.read()
                except urllib.error.HTTPError as error:
                    received_headers(error)
                    raw=error.read()
                    # Keep later diagnostic reads local and within this attempt's deadline.
                    raise urllib.error.HTTPError(error.url,error.code,error.reason,error.headers,io.BytesIO(raw)) from None
            timing.update(phase='response_complete',response_completed_epoch=time.time(),
                          response_body_sha256=hashlib.sha256(raw).hexdigest())
            return _json_response(raw.decode('utf-8'))
        except Exception as error:
            timing.update(exception_type=type(error).__name__,exception_epoch=time.time())
            raise
        finally:
            if raw is not None and path is not None:
                target=path.with_suffix('.response.bin')
                with target.open('xb') as stream:
                    stream.write(raw);stream.flush();os.fsync(stream.fileno())
                timing['response_body_sha256']=hashlib.sha256(raw).hexdigest()
            timing['elapsed_seconds']=round(time.monotonic()-started,6)
            persist()
    def _retry_kind(self,error,detail):
        code=getattr(error,'code','')
        if isinstance(error,urllib.error.HTTPError):
            if error.code in (401,403) or permanent_failure(detail):return None
            return 'http_transient' if error.code in (408,409,429) or 500<=error.code<600 and error.code not in (501,505) else None
        permanent_codes={
            'missing_credentials','authentication_failed','permission_denied','invalid_api_key',
            'model_identity_mismatch','tool_use_blocked','codex_tool_use_blocked',
            'codex_model_rerouted','codex_identity_changed','codex_config_rejected',
            'codex_capability_missing','codex_capability_check_failed','codex_mcp_config_unsupported',
            'codex_notice_requires_review','codex_multiple_turns','codex_protocol_error',
            'credential_in_prompt','codex_secret_in_prompt','codex_secret_in_output',
            'token_budget_exhausted','user_stop',
        }
        if code in permanent_codes:return None
        if isinstance(error,(ssl.SSLCertVerificationError,ssl.CertificateError)):return None
        if isinstance(error,urllib.error.URLError):
            if isinstance(error.reason,(ssl.SSLCertVerificationError,ssl.CertificateError)) or permanent_failure(detail):return None
            return 'network'
        if isinstance(error,(ConnectionRefusedError,socket.gaierror)):
            return 'network_before_dispatch'
        if isinstance(error,(TimeoutError,ConnectionError,socket.timeout,http.client.IncompleteRead,http.client.RemoteDisconnected)):
            return None
        if isinstance(error,(json.JSONDecodeError,UnicodeDecodeError)):return 'invalid_response'
        if code=='codex_local_check_transient':
            from .codex_transport import is_transient_local_check
            return 'local_preflight_transient' if is_transient_local_check(error) else None
        if isinstance(error,ProviderResponseError):
            return None if permanent_failure(error.diagnostic) else 'provider_error_envelope'
        if code in ('empty_response','schema_mismatch','incomplete_output','invalid_json','invalid_response',
                    'usage_missing','usage_invalid','api_connection','rate_limited','server_overloaded',
                    'service_unavailable','capacity_exceeded','stream_disconnected'):
            return 'invalid_response' if code in ('empty_response','schema_mismatch','invalid_json','invalid_response','usage_missing','usage_invalid') else 'remote_transient'
        if code in ('codex_timeout','codex_output_invalid','codex_output_missing','codex_usage_missing',
                    'codex_usage_invalid','codex_stream_incomplete','codex_event_stream_incomplete',
                    'codex_incomplete','codex_event_json_invalid','codex_output_mismatch','codex_output_limit_exceeded'):
            return 'codex_incomplete'
        if code in ('codex_request_failed','codex_execution_failed','codex_process_failed'):
            if permanent_failure(detail):return None
            return 'codex_transient'
        return None
    def _wait(self,delay):
        until=time.monotonic()+delay;notice=time.monotonic()+self.recovery['heartbeat_seconds']
        label=getattr(self,'_active_label',self.model)
        while time.monotonic()<until:
            check_stop(self.ledger.path.parent)
            if time.monotonic()>=notice:
                print(f'[waiting retry] {label} | retry in {max(0,until-time.monotonic()):.0f}s | trial state held',flush=True)
                notice+=self.recovery['heartbeat_seconds']
            time.sleep(min(1,max(0,until-time.monotonic())))
    def request_body(self,instructions,input_text,schema=None,schema_name='out'):
        encoded_input=([{'role':'user','content':[{'type':'input_text','text':input_text}]}]
                       if self.provider=='packy' and self.transport=='http' else input_text)
        body={'model':self.model,'instructions':instructions,'input':encoded_input,
              'reasoning':{'effort':self.effort},'max_output_tokens':self.max_output_tokens}
        if self.store is False or self.transport=='codex_cli':body['store']=False
        if schema is not None:body['text']={'format':{'type':'json_schema','name':schema_name,'schema':schema,'strict':True}}
        return body
    def call(self,instructions,input_text,schema=None,schema_name='out',role='',tag=''):
        from .timeout_recovery import dispatch_lock
        with dispatch_lock(self.ledger.run_dir):
            return self._call_serialized(instructions,input_text,schema,schema_name,role,tag)
    def _call_serialized(self,instructions,input_text,schema=None,schema_name='out',role='',tag=''):
        if not isinstance(instructions,str) or not instructions.strip():raise BackendError('instructions_required')
        assert_dispatch_allowed(case_id=os.environ.get('COURT_CASE_ID'),provider=self.provider,
                                role=role or self.role,instructions=instructions,input_text=input_text)
        body=self.request_body(instructions,input_text,schema,schema_name)
        case=self.ledger.path.parent;run=self.ledger.run_dir
        from . import timeout_recovery as recovery
        recovery.prepare_resume(run,self.ledger)
        if (run/'unknown_dispatch.json').exists():raise BackendError('unknown_dispatch_requires_reconciliation')
        if self.key in canonical(body):raise BackendError('credential_in_prompt')
        slot=self.ledger.next_slot()
        request_hash=hashlib.sha256(canonical({'transport':self.transport,'endpoint':self.base,'slot':slot,'body':body}).encode()).hexdigest()
        cache=run/'call_cache'/f'{request_hash}.json'
        response_failure=run/'response_failures'/f'{request_hash}.json'
        if response_failure.exists() and json.loads(response_failure.read_text()).get('repeated_no_progress'):
            raise BackendError('response_validation_stalled','Frozen validation already terminated this unchanged request.')
        pending_path=run/'inflight_request.json'
        if pending_path.exists():
            pending=json.loads(pending_path.read_text())
            recovered=run/'call_cache'/f'{pending["request_hash"]}.json'
            if not recovered.exists():
                atomic(run/'unknown_dispatch.json',{**pending,'error_code':'unknown_dispatch_requires_reconciliation',
                       'usage_unknown':True,'detail':'Interrupted request has no accepted receipt; do not resend.'})
                raise BackendError('unknown_dispatch_requires_reconciliation')
            saved=json.loads(recovered.read_text())
            if saved.get('request_hash')!=pending['request_hash'] or saved.get('record',{}).get('ok') is not True:
                raise BackendError('cache_mismatch')
            self.ledger.add(**saved['record'])
            pending_path.unlink()
        check_stop(case)
        if not cache.exists() and recovery.authorized(run):
            self._recover_complete_raw_response(run,request_hash,slot,body,schema,role)
        if cache.exists():
            saved=json.loads(cache.read_text())
            if saved['request_hash']!=request_hash:raise BackendError('cache_mismatch')
            if schema is not None:_validate(json.loads(saved['response']['text']),schema)
            if recovery.authorized(run):
                recovery.commit_response(run,self.ledger,body,saved['response'],saved['record'])
            self.ledger.add(**saved['record'])
            io_path=run/'model_io.jsonl'
            logged=False
            if io_path.exists():
                logged=any(json.loads(line).get('request_hash')==request_hash and 'response' in json.loads(line)
                           for line in io_path.read_text().splitlines() if line.strip())
            if not logged:append(io_path,{'request_hash':request_hash,'slot':slot,'provider':self.provider,'role':role,'request':body,'response':saved['response'],'recovered_from_cache':True})
            print(f'[cache] {role or self.role} / {self.model} | {slot}',flush=True)
            return saved['response']
        attempts=run/'call_attempts.jsonl';attempt=1
        if attempts.exists():
            attempt+=max((json.loads(l).get('attempt',0) for l in attempts.read_text().splitlines()
                         if l.strip() and json.loads(l).get('request_hash')==request_hash),default=0)
        if recovery.authorized(run):
            recovery.bind_request(run,request_hash,body,{'slot':slot,'provider':self.provider,'model':self.model,'role':role})
            pending=recovery.read(run/'transport_recovery/pending_retry.json')
            if pending:
                retry_state=recovery.read(run/'retry_state.json')
                if retry_state.get('request_hash')!=request_hash:
                    delay=min(self.recovery['retry_max_seconds'],self.recovery['retry_initial_seconds']*2**min(attempt-2,16))
                    delay+=random.random()*self.recovery['retry_jitter_seconds']
                    retry_state={'request_hash':request_hash,'attempt':attempt-1,'next_attempt_at':time.time()+delay,
                                 'retry_kind':pending.get('retry_kind') or 'authorized_read_timeout','state_advanced':False}
                    atomic(run/'retry_state.json',retry_state)
                self._wait(max(0,retry_state.get('next_attempt_at',0)-time.time()))
        while True:
            check_stop(case)
            assert_runtime_allowed(os.environ.get('COURT_CASE_ID'),self.provider)
            if self.ledger.exhausted():raise BackendError('token_budget_exhausted')
            t0=time.monotonic();payload=None;usage=None;dispatch_attempted=False;response_received=False
            label=f'{role or self.role} / {self.model} | {slot} | request={request_hash[:12]}'
            self._active_label=label
            print(f'[call] {label} | attempt={attempt} | response timeout={self.timeout:.0f}s',flush=True)
            inflight={'request_hash':request_hash,'provider':self.provider,'model':self.model,'role':role,'attempt':attempt,'slot':slot,'started_at':time.time()}
            try:
                # A complete original response may have been saved during backoff.
                if recovery.authorized(run):
                    self._recover_complete_raw_response(run,request_hash,slot,body,schema,role)
                    if cache.exists():
                        saved=recovery.read(cache)
                        saved=recovery.commit_response(run,self.ledger,body,saved['response'],saved['record'])
                        return saved['response']
                def waiting_check():
                    check_stop(case)
                    assert_runtime_allowed(os.environ.get('COURT_CASE_ID'),self.provider)
                with provider_slot(self.provider,waiting_check) as capacity:
                    assert_dispatch_allowed(case_id=os.environ.get('COURT_CASE_ID'),provider=self.provider,
                                            role=role or self.role,instructions=instructions,input_text=input_text)
                    atomic(run/'inflight_request.json',inflight)
                    self._active_transport_path=run/'transport_attempts'/f'{request_hash}-{attempt}.json'
                    self._last_transport={}
                    dispatch_clock=time.monotonic()
                    waiting=threading.Event()
                    def heartbeat():
                        while not waiting.wait(self.recovery['heartbeat_seconds']):
                            print(f'[waiting response] {label} | elapsed={time.monotonic()-dispatch_clock:.0f}s / timeout={self.timeout:.0f}s | trial state held',flush=True)
                    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
                    try:
                        dispatch_attempted=True
                        payload=self._request(body)
                        response_received=True
                        if isinstance(payload,dict):
                            if payload.get('error') is not None:raise ProviderResponseError(payload['error'])
                            _extract_text(payload)
                    except Exception as error:
                        response_received=response_received or isinstance(error,urllib.error.HTTPError)
                        diagnostic=_remote_diagnostic(error)
                        error._court_registered=True
                        error._court_blocked=register_provider_failure(os.environ.get('COURT_CASE_ID'),self.provider,diagnostic)
                        diagnostic_text=canonical(diagnostic) if isinstance(diagnostic,(dict,list)) else str(diagnostic)
                        if ((isinstance(error,urllib.error.HTTPError) and error.code==429) or
                                any(code in diagnostic_text.lower() for code in ('rate_limit','rate limit','capacity_exceeded','server_overloaded'))):
                            capacity.throttle(_retry_after(error))
                        raise
                    finally:waiting.set();thread.join(timeout=1)
                if not isinstance(payload,dict):raise BackendError('invalid_response','Response is not a JSON object')
                usage=_usage(payload)
                if payload.get('error') is not None:raise ProviderResponseError(payload['error'])
                if payload.get('status')=='failed':raise ProviderResponseError({'message':'Provider returned failed status without complete output','error':payload.get('error')})
                if payload.get('status') not in (None,'completed'):raise BackendError('incomplete_output',str(payload.get('status')))
                identity=response_model_identity(self.provider,self.base,self.model,payload.get('model'))
                if identity['match']=='known_provider_alias':
                    print(f'[model alias] {self.model} -> {identity["reported_model"]} | registered provider alias',flush=True)
                text=_extract_text(payload)
                if usage['usage_unknown']:raise BackendError('usage_missing','Usage is missing or malformed; reply not accepted')
                if schema is not None:
                    decoded=_json_response(text)
                    _validate(decoded,schema)
                response={'text':text,'usage':usage,'raw_id':payload.get('id'),'model_identity':identity}
                if '_transport_evidence' in payload:response['transport_evidence']=payload['_transport_evidence']
                seconds=round(time.monotonic()-t0,3)
                # Successful reply is persisted before the engine is allowed to use it.
                record={**inflight,'ok':True,'seconds':seconds,'transport':self.transport,**usage,
                        'dispatch_attempted':True,'provider_response_received':True,'dispatch_state':'response_received',
                        'reported_model':identity['reported_model'],'model_identity_match':identity['match'],
                        'transport_timing':dict(getattr(self,'_last_transport',{}))}
                if recovery.authorized(run):
                    record.update(recovery_policy=recovery.POLICY['version'],logical_action_id=request_hash)
                    self._recover_complete_raw_response(run,request_hash,slot,body,schema,role,
                        exclude_attempt=attempt,before_epoch=record['transport_timing'].get('response_completed_epoch',time.time()))
                    saved=recovery.commit_response(run,self.ledger,body,response,record)
                    response=saved['response']
                else:
                    atomic(cache,{'request_hash':request_hash,'response':response,'record':record})
                    self.ledger.add(**record);append(attempts,record)
                capacity.success()
                if not recovery.authorized(run):
                    append(run/'model_io.jsonl',{'request_hash':request_hash,'slot':slot,'provider':self.provider,'role':role,'request':body,'response':response})
                (run/'inflight_request.json').unlink(missing_ok=True)
                (run/'retry_state.json').unlink(missing_ok=True)
                print(f'[call complete] {role or self.role} / {self.model} | {seconds:.1f}s',flush=True)
                return response
            except Exception as e:
                if isinstance(e,(StopRequested,DispatchBlocked)):raise
                diagnostic=_remote_diagnostic(e)
                blocked=(getattr(e,'_court_blocked',None) if getattr(e,'_court_registered',False)
                         else register_provider_failure(os.environ.get('COURT_CASE_ID'),self.provider,diagnostic))
                detail=redact(canonical(diagnostic) if isinstance(diagnostic,(dict,list)) else diagnostic)
                retry_detail=detail
                evidence=getattr(e,'evidence',None)
                if evidence:
                    entries=list(evidence.get('diagnostics') or [])
                    for event in evidence.get('native_events') or []:
                        if event.get('type') in ('error','turn.failed'):entries.append(event)
                        elif event.get('type','').startswith('item.') and event.get('item',{}).get('type')=='error':entries.append(event['item'])
                    detail=redact(json.dumps(entries,ensure_ascii=False)) if entries else detail
                if usage is None and isinstance(getattr(e,'usage',None),dict):usage=_usage({'usage':e.usage})
                usage=usage or {'input_tokens':None,'output_tokens':None,'total_tokens':None,'usage_unknown':True}
                retry=None if blocked else self._retry_kind(e,retry_detail)
                if isinstance(diagnostic,dict) and diagnostic.get('diagnostic_incomplete'):retry=None
                unknown=isinstance(e,(TimeoutError,ConnectionError,socket.timeout,http.client.IncompleteRead,http.client.RemoteDisconnected)) and not isinstance(e,ConnectionRefusedError)
                if isinstance(e,urllib.error.URLError) and not isinstance(e,urllib.error.HTTPError):
                    unknown=not isinstance(e.reason,(ConnectionRefusedError,socket.gaierror,ssl.SSLCertVerificationError,ssl.CertificateError))
                if unknown:retry=None
                semantic_codes={'schema_mismatch','empty_response','invalid_json','invalid_response','usage_missing','usage_invalid','incomplete_output'}
                semantic_code=str(getattr(e,'code',''))
                if not blocked and semantic_code in semantic_codes:
                    semantic_payload=payload
                    if isinstance(payload,dict):
                        semantic_payload={key:payload.get(key) for key in ('output','output_text','status','incomplete_details','error')}
                    signature=hashlib.sha256(canonical({'code':semantic_code,'detail':detail,'reply':semantic_payload}).encode()).hexdigest()
                    failure_path=run/'response_failures'/f'{request_hash}.json'
                    prior=json.loads(failure_path.read_text()) if failure_path.exists() else {}
                    seen=prior.get('seen_signatures',[])
                    repeated=signature in seen
                    atomic(failure_path,{'request_hash':request_hash,'seen_signatures':list(dict.fromkeys(seen+[signature])),
                           'last_error_code':semantic_code,'updated_epoch':time.time(),'repeated_no_progress':repeated})
                    if repeated:
                        retry=None
                        e=BackendError('response_validation_stalled','Repeated response failed the same frozen validation; state remains unchanged.')
                record={**inflight,'ok':False,'seconds':round(time.monotonic()-t0,3),'transport':self.transport,
                  'error_code':blocked or ('unknown_dispatch_requires_reconciliation' if unknown else str(getattr(e,'code',type(e).__name__))),'detail':detail,'retry_kind':retry,
                  'request_timeout_seconds':self.timeout,'request_state_advanced':False,
                  'exception_type':type(e).__name__,'transport_timing':dict(getattr(self,'_last_transport',{})),
                  'dispatch_attempted':dispatch_attempted,'provider_response_received':response_received,
                  'dispatch_state':('response_received' if response_received else 'outcome_unknown' if unknown else 'request_not_sent'),**usage}
                if not blocked and recovery.eligible(run,record):
                    retry=recovery.retry_kind(run,record)
                    record.update(retry_kind=retry,recovery_policy=recovery.POLICY['version'],
                                  logical_action_id=request_hash,possible_duplicate_provider_execution=True)
                self.ledger.add(**record);append(attempts,record)
                if unknown:atomic(run/'unknown_dispatch.json',record)
                if payload is not None:append(run/'model_io.jsonl',{'request_hash':request_hash,'slot':slot,'request':body,'rejected_response':payload,'error':record['error_code']})
                (run/'inflight_request.json').unlink(missing_ok=True)
                print(f'[call failed] {record["error_code"]}: {detail[:600]}',flush=True)
                if not retry:raise BackendError(record['error_code'],detail) from None
                delay=min(self.recovery['retry_max_seconds'],self.recovery['retry_initial_seconds']*2**min(attempt-1,16))
                delay+=random.random()*self.recovery['retry_jitter_seconds']
                provider_delay=_retry_after(e)
                if provider_delay is not None:delay=max(delay,provider_delay)
                atomic(run/'retry_state.json',{**inflight,'retry_kind':retry,'delay_seconds':delay,
                  'next_attempt_at':time.time()+delay,'request_timeout_seconds':self.timeout,'state_advanced':False})
                if retry in ('authorized_read_timeout','authorized_peer_disconnect'):recovery.prepare_resume(run,self.ledger)
                print(f'[retry] {label} | retrying the same request in {delay:.0f}s | trial state held',flush=True)
                self._wait(delay);attempt+=1
    def _recover_complete_raw_response(self,run,request_hash,slot,body,schema,role,exclude_attempt=None,before_epoch=None):
        """Reuse complete local transport bodies, using the unchanged response validators."""
        from . import timeout_recovery as recovery
        if (run/'call_cache'/f'{request_hash}.json').exists():return
        rows=[json.loads(s) for s in (run/'call_attempts.jsonl').read_text().splitlines() if s] if (run/'call_attempts.jsonl').exists() else []
        candidates=[]
        for meta in (run/'transport_attempts').glob(request_hash+'-*.json'):
            timing=recovery.read(meta);raw=meta.with_suffix('.response.bin')
            if timing.get('http_status')!=200 or not raw.is_file():continue
            if hashlib.sha256(raw.read_bytes()).hexdigest()!=timing.get('response_body_sha256'):raise BackendError('saved_raw_response_changed')
            number=int(meta.stem.rsplit('-',1)[1])
            if number==exclude_attempt:continue
            arrival=timing.get('response_completed_epoch',timing.get('exception_epoch',0))
            if before_epoch is not None and arrival>before_epoch:continue
            previous=next((r for r in rows if r.get('request_hash')==request_hash and r.get('attempt')==number),None)
            if previous is None:
                p=recovery.read(run/'inflight_request.json')
                if p.get('request_hash')==request_hash and p.get('attempt')==number:previous=p
            if previous is None:continue
            candidates.append((arrival,number,timing,raw,previous))
        for _,number,timing,raw,previous in sorted(candidates):
            try:
                payload=_json_response(raw.read_text())
                if payload.get('error') is not None:raise ProviderResponseError(payload['error'])
                if payload.get('status') not in (None,'completed'):raise BackendError('incomplete_output')
                usage=_usage(payload)
                identity=response_model_identity(self.provider,self.base,self.model,payload.get('model'))
                text=_extract_text(payload)
                if usage['usage_unknown']:raise BackendError('usage_missing')
                if schema is not None:_validate(_json_response(text),schema)
            except (BackendError,UnicodeError):continue
            if any(previous.get(k)!=v for k,v in {'slot':slot,'provider':self.provider,'model':self.model,'role':role}.items()):
                raise BackendError('saved_response_request_identity_changed')
            response={'text':text,'usage':usage,'raw_id':payload.get('id'),'model_identity':identity}
            record={k:previous[k] for k in ('request_hash','attempt','slot','provider','model','role','started_at')}
            record.update(ok=True,seconds=timing['elapsed_seconds'],transport=self.transport,**usage,
                dispatch_attempted=True,provider_response_received=True,dispatch_state='response_received',
                reported_model=identity['reported_model'],model_identity_match=identity['match'],transport_timing=timing,
                recovery_policy=recovery.POLICY['version'],logical_action_id=request_hash,
                record_kind='recovered_response',resolves_unknown_attempt=True)
            recovery.commit_response(run,self.ledger,body,response,record)
            return
    def json_call(self,instructions,input_text,schema,schema_name='out',role='',tag=''):
        return json.loads(self.call(instructions,input_text,schema,schema_name,role,tag)['text'])

def candidate(provider,ledger,effort='medium'):
    models=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text(encoding='utf-8'))['models']
    return ResponsesBackend(provider,models['gpt' if provider=='packy' else 'seed'],effort,ledger,
      max_output_tokens=16384 if provider=='packy' else 32768,store=False if provider=='ark' else None)
def environment(provider,ledger,*,role='env',effort='medium'):
    models=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text(encoding='utf-8'))['models']
    return ResponsesBackend(provider,models['environment' if provider=='packy' else 'seed'],effort,ledger,max_output_tokens=8192,role=role)
def scorer(provider,ledger):
    models=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text(encoding='utf-8'))['models']
    return ResponsesBackend(provider,models['grader_gpt' if provider=='packy' else 'grader_seed'],'high',ledger,
      max_output_tokens=16384 if provider=='packy' else 32768,store=False if provider=='ark' else None)
