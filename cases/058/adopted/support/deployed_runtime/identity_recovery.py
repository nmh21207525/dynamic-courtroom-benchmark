"""Recover only uncommitted environmental replies missing reported model identity."""
import hashlib
import json
import time
import transport_recovery as recovery
from engine import llm
from judge_recovery import original_io

POLICY='fresh8-environment-model-receipt-retry-v1-20261210'
ERRORS={'invalid_response_receipt'}


def policy_for(record):return POLICY


def authorized(run):
    row=recovery.read(run/'identity_receipt_policy.json')
    return (recovery.scoped(run) and row.get('policy')==POLICY
        and row.get('experiment_id')==recovery.EXPERIMENT and row.get('freeze_version')==recovery.VERSION)


def diagnose(run,record,original,body,wire):
    if not authorized(run) or original is None:return None
    recovery.validate_record(run,record)
    role=record.get('role');card=recovery.read(run.parents[1]/'world/roles'/(str(role)+'.json'))
    if (record.get('ok') is not False or record.get('terminal_response') is not True
            or record.get('request_state_advanced') is not False or record.get('provider')!='packy'
            or record.get('model')!='gpt-6.1-sol' or role in ('R_DEFENSE','SCORER') or card.get('role_id')!=role
            or record.get('error_code') not in ERRORS or not record['slot'].startswith(recovery.prefix(run)+'step-')):return None
    if original.get('request_hash')!=record['request_hash'] or original.get('original_request')!=body or original.get('request')!=wire:return None
    from configure_services import ENDPOINTS
    for field,request in (('request_hash',body),('physical_request_hash',wire)):
        wanted={'transport':'http','endpoint':ENDPOINTS['packy'],'slot':record['slot'],'body':request}
        if hashlib.sha256(llm.canonical(wanted).encode()).hexdigest()!=record[field]:return None
    raw=original['rejected_response'];fmt=body.get('text',{}).get('format',{})
    if (not isinstance(raw,dict) or raw.get('model') not in (None,'') or raw.get('error') is not None
            or raw.get('status')!='completed' or not isinstance(raw.get('id'),str) or not raw['id']
            or fmt.get('type')!='json_schema' or fmt.get('strict') is not True or not isinstance(fmt.get('schema'),dict)):return None
    try:
        text=llm._extract_text(raw);llm._validate(llm._json_response(text),fmt['schema']);usage=llm._usage(raw)
        if usage['usage_unknown'] or any(record.get(k)!=usage[k] for k in ('input_tokens','output_tokens','total_tokens')):return None
    except (llm.BackendError,ValueError,TypeError):return None
    return {'reason':'complete_environment_response_missing_reported_model','raw_response_id':raw['id'],
        'requested_model':record['model'],'reported_model':raw.get('model'),'original_schema_valid':True,
        'text_sha256':hashlib.sha256(text.encode()).hexdigest(),'usage':raw.get('usage'),
        'retrieval_404_used_as_evidence':False}


def allow_retry(run,record,body,wire,settings):
    if not authorized(run):return False
    key=record['request_hash']
    if recovery.cached(run,key) is not None or any(x.get('request_hash')==key and x.get('response') for x in recovery.rows(run/'model_io.jsonl')):return False
    original=original_io(run,record);diagnostic=diagnose(run,record,original,body,wire)
    if diagnostic is None:return False
    path=run/'identity_receipt_history'/(key+'-'+str(record['attempt'])+'.json')
    value={'policy':POLICY,'record':record,'original_io':original,'diagnostic':diagnostic}
    if not recovery.immutable(path,value) and recovery.read(path)!=value:raise llm.BackendError('identity_receipt_original_changed')
    retry=recovery.read(run/'retry_state.json')
    if not recovery.saved_backoff_covers(retry,record):
        delay=min(settings['retry_max_seconds'],settings['retry_initial_seconds']*2**min(record['attempt']-1,16))
        llm.atomic(run/'retry_state.json',{**record,'retry_kind':POLICY,'recovery_policy':POLICY,
            'delay_seconds':delay,'next_attempt_at':time.time()+delay,'state_advanced':False})
    return True


def record_acceptance(run,saved):
    key=saved['record']['request_hash'];history=list((run/'identity_receipt_history').glob(key+'-*.json'))
    if not history:return
    proof={'policy':POLICY,'request_hash':key,'slot':saved['record']['slot'],'accepted_attempt':saved['record']['attempt'],
        'raw_id':saved['response']['raw_id'],'reported_model':saved['record']['reported_model'],
        'cache_sha256':hashlib.sha256(llm.canonical(saved).encode()).hexdigest(),
        'original_failed_attempts':sorted(recovery.read(p)['record']['attempt'] for p in history)}
    path=run/'identity_receipt_commits'/(key+'.json')
    if not recovery.immutable(path,proof) and recovery.read(path)!=proof:raise llm.BackendError('identity_receipt_multiple_commits')
