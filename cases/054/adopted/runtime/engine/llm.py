"""Senior Responses backend, plus optional genuine Codex transport and resume cache.

No court/summary/semantic validator is added here. Transport retries preserve
failed attempts; successful replies are reused during an interrupted step.
"""
from __future__ import annotations
import hashlib, http.client, json, math, os, random, socket, ssl, time, threading, urllib.error, urllib.request, urllib.parse
from email.utils import parsedate_to_datetime
from pathlib import Path
from .failure_policy import permanent_failure, TRANSIENT_HTTP_STATUSES
from risk_gate import DispatchBlocked, assert_dispatch_allowed, assert_runtime_allowed, register_provider_failure
from .provider_capacity import provider_slot


class FixedRoute(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        return None


def open_fixed_endpoint(request, timeout):
    return urllib.request.build_opener(FixedRoute()).open(request, timeout=timeout)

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

def transient_envelope(diagnostic):
    if not isinstance(diagnostic,dict) or permanent_failure(diagnostic):
        return False
    transient_codes = {'rate_limit_exceeded','rate_limited','too_many_requests','server_overloaded',
                       'service_unavailable','capacity_exceeded','server_error','internal_server_error'}
    for field in ('code','type','status','status_code','http_status'):
        value=diagnostic.get(field)
        if type(value) is int and value in TRANSIENT_HTTP_STATUSES:
            return True
        if isinstance(value,str) and (value.lower() in transient_codes or
                (len(value)==3 and value.isascii() and value.isdecimal() and int(value) in TRANSIENT_HTTP_STATUSES)):
            return True
    return False

def redact(value):
    import re
    text=str(value)
    for key in ('PACKY_API_KEY','ARK_API_KEY','COURT_LAWYER_GPT_API_KEY','COURT_LAWYER_SEED_API_KEY'):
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
    def __init__(self,provider,model,effort,ledger,*,max_output_tokens=None,store=None,timeout=None,role='env',config_path=None,lawyer_base=None,lawyer_key=None):
        self.provider=provider;self.model=model;self.effort=effort;self.ledger=ledger
        self.recovery=recovery_settings(config_path)
        self.max_output_tokens=max_output_tokens;self.store=store;self.role=role
        binding_name = ('COURT_LAWYER_' + ('GPT' if provider == 'packy' else 'SEED') if lawyer_base is not None
                        else 'COURT_' + provider.upper()) + '_BINDING_ID'
        self.credential_binding_id = os.environ.get(binding_name)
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
        if lawyer_base is not None:
            endpoint = urllib.parse.urlsplit(lawyer_base)
            if (role != 'lawyer' or endpoint.scheme != 'https' or not endpoint.hostname
                    or endpoint.username is not None or endpoint.password is not None
                    or endpoint.query or endpoint.fragment):
                raise BackendError('invalid_lawyer_endpoint')
            self.base = lawyer_base.rstrip('/')
            self.key = lawyer_key
            self.transport = 'http'
        if not self.key:raise BackendError('missing_credentials',provider)
        if self.transport not in ('http','codex_cli'):raise BackendError('invalid_transport')
        self._codex=None
    def _wire_request(self,body):
        if self.provider=='packy' and self.transport=='http' and isinstance(body.get('input'),str):
            return {**body,'input':[{'role':'user','content':[{'type':'input_text','text':body['input']}]}]}
        return body
    def _request(self,body):
        from launch_gate import require_transport_binding
        require_transport_binding(os.environ.get('COURT_CASE_ID'), self.provider,
                                  getattr(self, 'credential_binding_id', None), self.base, self.transport)
        if self.transport=='codex_cli':
            from .codex_transport import CodexTransport
            if self._codex is None:self._codex=CodexTransport(endpoint=self.base+'/responses',timeout=self.timeout)
            body={**body,'store':False}
            return self._codex.call(body)
        req=urllib.request.Request(self.base+'/responses',data=canonical(body).encode(),method='POST',headers={
          'Authorization':'Bearer '+self.key,'Content-Type':'application/json','User-Agent':'maxloop-legal-benchmark/1.0',
          'X-Client-Request-Id':self._client_request_id})
        with open_fixed_endpoint(req, timeout=self.timeout) as resp:
            try:return _json_response(resp.read().decode('utf-8'))
            except UnicodeDecodeError:raise BackendError('invalid_response_encoding') from None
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
        if code=='codex_local_check_transient':
            from .codex_transport import is_transient_local_check
            return 'local_preflight_transient' if is_transient_local_check(error) else None
        if isinstance(error,ProviderResponseError):
            return 'provider_error_envelope' if transient_envelope(error.diagnostic) else None
        if code in ('rate_limited','server_overloaded','service_unavailable','capacity_exceeded'):
            return 'remote_transient'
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
    def call(self,instructions,input_text,schema=None,schema_name='out',role='',tag=''):
        if not isinstance(instructions,str) or not instructions.strip():raise BackendError('instructions_required')
        binding = getattr(self,'credential_binding_id',None)
        assert_dispatch_allowed(case_id=os.environ.get('COURT_CASE_ID'),provider=self.provider,
                                role=role or self.role,instructions=instructions,input_text=input_text,binding_id=binding)
        body={'model':self.model,'instructions':instructions,'input':input_text,
              'reasoning':{'effort':self.effort}}
        if self.max_output_tokens is not None:body['max_output_tokens']=self.max_output_tokens
        if self.store is False or self.transport=='codex_cli':body['store']=False
        if schema is not None:body['text']={'format':{'type':'json_schema','name':schema_name,'schema':schema,'strict':True}}
        case=self.ledger.path.parent;run=self.ledger.run_dir
        if (run/'unknown_dispatch.json').exists():raise BackendError('unknown_dispatch_requires_reconciliation')
        if self.key in canonical(body):raise BackendError('credential_in_prompt')
        slot=self.ledger.next_slot()
        request_hash=hashlib.sha256(canonical({'transport':self.transport,'endpoint':self.base,'slot':slot,'body':body}).encode()).hexdigest()
        cache=run/'call_cache'/f'{request_hash}.json'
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
        if cache.exists():
            saved=json.loads(cache.read_text())
            if saved['request_hash']!=request_hash:raise BackendError('cache_mismatch')
            if schema is not None:_validate(json.loads(saved['response']['text']),schema)
            self.ledger.add(**saved['record'])
            io_path=run/'model_io.jsonl'
            logged=False
            if io_path.exists():
                logged=any(json.loads(line).get('request_hash')==request_hash and 'response' in json.loads(line)
                           for line in io_path.read_text().splitlines() if line.strip())
            if not logged:append(io_path,{'request_hash':request_hash,'slot':slot,'provider':self.provider,'role':role,'request':saved.get('request',body),'original_request':saved.get('original_request',body),'response':saved['response'],'recovered_from_cache':True})
            print(f'[cache] {role or self.role} / {self.model} | {slot}',flush=True)
            return saved['response']
        attempts=run/'call_attempts.jsonl';attempt=1
        physical_body=self._wire_request(body)
        if attempts.exists():
            with attempts.open(encoding='utf-8') as history:
                for line in history:
                    if not line.strip():continue
                    prior=json.loads(line)
                    if prior.get('request_hash')!=request_hash:continue
                    if prior.get('terminal_response') is True:raise BackendError(prior['error_code'])
                    attempt+=1
        while True:
            check_stop(case)
            assert_runtime_allowed(os.environ.get('COURT_CASE_ID'),self.provider,binding_id=binding)
            if self.ledger.exhausted():raise BackendError('token_budget_exhausted')
            t0=time.monotonic();payload=None;usage=None
            label=f'{role or self.role} / {self.model} | {slot} | request={request_hash[:12]}'
            self._active_label=label
            print(f'[call] {label} | attempt={attempt} | response timeout={self.timeout:.0f}s',flush=True)
            physical_hash=hashlib.sha256(canonical({'transport':self.transport,'endpoint':self.base,'slot':slot,'body':physical_body}).encode()).hexdigest()
            self._client_request_id=physical_hash
            inflight={'physical_request_hash':physical_hash,'request_hash':request_hash,'provider':self.provider,'model':self.model,'role':role,'attempt':attempt,'slot':slot,'started_at':time.time()}
            try:
                def waiting_check():
                    check_stop(case)
                    assert_runtime_allowed(os.environ.get('COURT_CASE_ID'),self.provider,binding_id=binding)
                with provider_slot(self.provider,waiting_check) as capacity:
                    assert_dispatch_allowed(case_id=os.environ.get('COURT_CASE_ID'),provider=self.provider,
                                            role=role or self.role,instructions=instructions,input_text=input_text,binding_id=binding)
                    atomic(run/'inflight_request.json',inflight)
                    waiting=threading.Event()
                    def heartbeat():
                        while not waiting.wait(self.recovery['heartbeat_seconds']):
                            print(f'[waiting response] {label} | elapsed={time.monotonic()-t0:.0f}s / timeout={self.timeout:.0f}s | trial state held',flush=True)
                    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
                    try:
                        payload=self._request(physical_body)
                        if isinstance(payload,dict):
                            usage=_usage(payload)
                            if payload.get('error') is not None:raise ProviderResponseError(payload['error'])
                            _extract_text(payload)
                    except Exception as error:
                        if getattr(error, 'status', None) in ('blocked_dependency', 'blocked_history', 'provider_blocked', 'skipped_risk'):
                            (run/'inflight_request.json').unlink(missing_ok=True)
                            raise
                        diagnostic=_remote_diagnostic(error)
                        error._court_registered=True
                        error._court_blocked=register_provider_failure(os.environ.get('COURT_CASE_ID'),self.provider,diagnostic,binding_id=binding)
                        diagnostic_text=canonical(diagnostic) if isinstance(diagnostic,(dict,list)) else str(diagnostic)
                        if ((isinstance(error,urllib.error.HTTPError) and error.code==429) or
                                any(code in diagnostic_text.lower() for code in ('rate_limit','rate limit','capacity_exceeded','server_overloaded'))):
                            capacity.throttle(_retry_after(error))
                        raise
                    finally:waiting.set();thread.join(timeout=1)
                if not isinstance(payload,dict):raise BackendError('invalid_response','Response is not a JSON object')
                if payload.get('error') is not None:raise ProviderResponseError(payload['error'])
                if payload.get('status')=='failed':raise ProviderResponseError({'message':'Provider returned failed status without complete output','error':payload.get('error')})
                if payload.get('status') not in (None,'completed'):raise BackendError('incomplete_output',str(payload.get('status')))
                identity=response_model_identity(self.provider,self.base,self.model,payload.get('model'))
                if identity['match']=='known_provider_alias':
                    print(f'[model alias] {self.model} -> {identity["reported_model"]} | registered provider alias',flush=True)
                text=_extract_text(payload)
                if self.transport=='http' and (not isinstance(payload.get('id'),str) or not payload['id'].strip()
                        or identity['match']=='not_reported'):
                    raise BackendError('invalid_response_receipt')
                if usage['usage_unknown']:raise BackendError('usage_missing','Usage is missing or malformed; reply not accepted')
                if schema is not None:
                    decoded=_json_response(text)
                    _validate(decoded,schema)
                response={'text':text,'usage':usage,'raw_id':payload.get('id'),'model_identity':identity}
                if '_transport_evidence' in payload:response['transport_evidence']=payload['_transport_evidence']
                seconds=round(time.monotonic()-t0,3)
                # Successful reply is persisted before the engine is allowed to use it.
                record={**inflight,'ok':True,'seconds':seconds,'transport':self.transport,**usage,
                        'reported_model':identity['reported_model'],'model_identity_match':identity['match']}
                atomic(cache,{'request_hash':request_hash,'original_request':body,'request':physical_body,'response':response,'record':record})
                self.ledger.add(**record);append(attempts,record)
                capacity.success()
                append(run/'model_io.jsonl',{'request_hash':request_hash,'slot':slot,'provider':self.provider,'role':role,'request':physical_body,'original_request':body,'response':response})
                (run/'inflight_request.json').unlink(missing_ok=True)
                (run/'retry_state.json').unlink(missing_ok=True)
                print(f'[call complete] {role or self.role} / {self.model} | {seconds:.1f}s',flush=True)
                return response
            except Exception as e:
                if isinstance(e,(StopRequested,DispatchBlocked)):raise
                if getattr(e, 'status', None) in ('blocked_dependency', 'blocked_history', 'provider_blocked', 'skipped_risk'):
                    raise
                diagnostic=_remote_diagnostic(e)
                blocked=(getattr(e,'_court_blocked',None) if getattr(e,'_court_registered',False)
                         else register_provider_failure(os.environ.get('COURT_CASE_ID'),self.provider,diagnostic,binding_id=binding))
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
                terminal_response=(self.transport=='http' and not retry and not unknown and not blocked and
                                   (payload is not None or getattr(e,'code','') in
                                    {'invalid_json','invalid_response','invalid_response_encoding'}))
                record={**inflight,'ok':False,'seconds':round(time.monotonic()-t0,3),'transport':self.transport,
                  'error_code':blocked or ('unknown_dispatch_requires_reconciliation' if unknown else str(getattr(e,'code',type(e).__name__))),'detail':detail,'retry_kind':retry,
                  'terminal_response':terminal_response,'request_timeout_seconds':self.timeout,'request_state_advanced':False,**usage}
                self.ledger.add(**record);append(attempts,record)
                if unknown:atomic(run/'unknown_dispatch.json',record)
                if payload is not None:append(run/'model_io.jsonl',{'request_hash':request_hash,'slot':slot,'request':physical_body,'original_request':body,'rejected_response':payload,'error':record['error_code']})
                (run/'inflight_request.json').unlink(missing_ok=True)
                print(f'[call failed] {record["error_code"]}: {detail[:600]}',flush=True)
                if blocked=='blocked_dependency':
                    assert_runtime_allowed(os.environ.get('COURT_CASE_ID'),self.provider,binding_id=binding)
                    raise DispatchBlocked('blocked_dependency','provider_authentication_failed') from None
                if not retry:raise BackendError(record['error_code'],detail) from None
                delay=min(self.recovery['retry_max_seconds'],self.recovery['retry_initial_seconds']*2**min(attempt-1,16))
                delay+=random.random()*self.recovery['retry_jitter_seconds']
                provider_delay=_retry_after(e)
                if provider_delay is not None:delay=max(delay,provider_delay)
                atomic(run/'retry_state.json',{**inflight,'retry_kind':retry,'delay_seconds':delay,
                  'next_attempt_at':time.time()+delay,'request_timeout_seconds':self.timeout,'state_advanced':False})
                print(f'[retry] {label} | retrying the same request in {delay:.0f}s | trial state held',flush=True)
                self._wait(delay);attempt+=1
    def json_call(self,instructions,input_text,schema,schema_name='out',role='',tag=''):
        return json.loads(self.call(instructions,input_text,schema,schema_name,role,tag)['text'])

def candidate(provider,ledger,effort='medium'):
    config=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text(encoding='utf-8'))
    name='gpt' if provider=='packy' else 'seed'
    profile=config['lawyer_profiles'][name]
    return ResponsesBackend(provider,profile['model'],effort,ledger,max_output_tokens=None,
      store=False if provider=='ark' else None,role='lawyer',lawyer_base=profile.get('base_url'),
      lawyer_key=os.environ.get('COURT_LAWYER_'+name.upper()+'_API_KEY'))
def environment(provider,ledger,*,role='env',effort='medium'):
    models=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text(encoding='utf-8'))['models']
    return ResponsesBackend(provider,models['environment' if provider=='packy' else 'seed'],effort,ledger,max_output_tokens=None,role=role)
def scorer(provider,ledger):
    models=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text(encoding='utf-8'))['models']
    return ResponsesBackend(provider,models['grader_gpt' if provider=='packy' else 'grader_seed'],'high',ledger,
      max_output_tokens=None,store=False if provider=='ark' else None)
