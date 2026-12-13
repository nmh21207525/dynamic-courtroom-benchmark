"""Frozen ResponsesBackend.call with the authorized transport recovery changes."""
import hashlib
import http.client
import json
import os
import random
import socket
import ssl
import threading
import time
import urllib.error
from engine.llm import (BackendError, ProviderResponseError, StopRequested, canonical, atomic, append, check_stop,
                       _usage, _extract_text, _json_response, _validate, _remote_diagnostic,
                       _retry_after, response_model_identity, redact)
from risk_gate import DispatchBlocked, assert_dispatch_allowed, assert_runtime_allowed, register_provider_failure
from engine.provider_capacity import provider_slot
import transport_recovery as recovery
import judge_recovery as judge
import disconnect_recovery as disconnect
import identity_recovery as identity_repair

def recovered_call(self,instructions,input_text,schema=None,schema_name='out',role='',tag=''):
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
    saved=recovery.cached(run, request_hash)
    if saved is not None:
        if saved['request_hash']!=request_hash:raise BackendError('cache_mismatch')
        if schema is not None:_validate(json.loads(saved['response']['text']),schema)
        recovery.record_accepted(run, self.ledger, saved)
        print(f'[cache] {role or self.role} / {self.model} | {slot}',flush=True)
        return saved['response']
    attempts=run/'call_attempts.jsonl'
    physical_body=self._wire_request(body)
    physical_hash=hashlib.sha256(canonical({'transport':self.transport,'endpoint':self.base,'slot':slot,'body':physical_body}).encode()).hexdigest()
    action={'request_hash':request_hash,'physical_request_hash':physical_hash,'slot':slot,'provider':self.provider,
            'model':self.model,'role':role,'attempt':1}
    recovery.check_action(run, action, body, physical_body)
    for prior in recovery.rows(attempts):
        if prior.get('request_hash')==request_hash and prior.get('terminal_response') is True:
            if not (judge.allow_retry(run,prior,body,physical_body,self.recovery) or identity_repair.allow_retry(run,prior,body,physical_body,self.recovery)):
                raise BackendError(prior['error_code'])
    while True:
        saved=recovery.cached(run, request_hash)
        if saved is not None:
            recovery.record_accepted(run, self.ledger, saved)
            (run/'retry_state.json').unlink(missing_ok=True)
            return saved['response']
        retry=recovery.read(run/'retry_state.json')
        if retry.get('request_hash')==request_hash:
            delay=max(0,retry.get('next_attempt_at',0)-time.time())
            if delay:
                import scheduler_recovery
                scheduler_recovery.maybe_yield(run,delay)
                self._wait(delay)
            saved=recovery.cached(run, request_hash)
            if saved is not None:
                recovery.record_accepted(run, self.ledger, saved)
                (run/'retry_state.json').unlink(missing_ok=True)
                return saved['response']
        attempt=recovery.next_attempt(run, request_hash)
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
                saved=recovery.cached(run,request_hash)
                if saved is not None:
                    recovery.record_accepted(run,self.ledger,saved)
                    return saved['response']
                inflight['sent_at']=time.time()
                append(run/'dispatch_attempts.jsonl',{**inflight,'recovery_policy':recovery.POLICY})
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
            saved=recovery.publish_receipt(run,{'request_hash':request_hash,'original_request':body,'request':physical_body,'response':response,'record':record})
            recovery.record_accepted(run,self.ledger,saved)
            capacity.success()
            response=saved['response']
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
            if unknown:
                atomic(run/'unknown_dispatch.json',record)
                if not blocked and recovery.authorized_interruption(record):
                    recovery.archive_timeout(run,record,self.recovery)
                    retry=disconnect.POLICY if disconnect.eligible(record) else 'authorized_read_timeout'
                    print(f'[transport retry authorized] {label} | attempt={attempt} | policy={retry}',flush=True)
            if payload is not None:append(run/'model_io.jsonl',{'request_hash':request_hash,'slot':slot,'attempt':attempt,'request':physical_body,'original_request':body,'rejected_response':payload,'error':record['error_code']})
            (run/'inflight_request.json').unlink(missing_ok=True)
            print(f'[call failed] {record["error_code"]}: {detail[:600]}',flush=True)
            if blocked=='blocked_dependency':
                assert_runtime_allowed(os.environ.get('COURT_CASE_ID'),self.provider,binding_id=binding)
                raise DispatchBlocked('blocked_dependency','provider_authentication_failed') from None
            if not blocked and terminal_response and judge.allow_retry(run,record,body,physical_body,self.recovery):
                retry=judge.policy_for(record)
                print(f'[judge truncation retry authorized] {label} | attempt={attempt} | policy={judge.POLICY}',flush=True)
            if not blocked and terminal_response and not retry and identity_repair.allow_retry(run,record,body,physical_body,self.recovery):
                retry=identity_repair.POLICY
                print(f'[model receipt retry authorized] {label} | attempt={attempt} | policy={retry}',flush=True)
            if not retry:raise BackendError(record['error_code'],detail) from None
            delay=min(self.recovery['retry_max_seconds'],self.recovery['retry_initial_seconds']*2**min(attempt-1,16))
            delay+=random.random()*self.recovery['retry_jitter_seconds']
            provider_delay=_retry_after(e)
            if provider_delay is not None:delay=max(delay,provider_delay)
            if retry==disconnect.POLICY:delay=disconnect.ready_at(record,delay)-time.time()
            atomic(run/'retry_state.json',{**inflight,'retry_kind':retry,'delay_seconds':delay,
              'next_attempt_at':time.time()+delay,'request_timeout_seconds':self.timeout,'state_advanced':False,
              'recovery_policy':retry if retry in (judge.POLICY,judge.JUROR_POLICY,disconnect.POLICY,identity_repair.POLICY) else recovery.POLICY})
            print(f'[retry] {label} | retrying the same request in {delay:.0f}s | trial state held',flush=True)

