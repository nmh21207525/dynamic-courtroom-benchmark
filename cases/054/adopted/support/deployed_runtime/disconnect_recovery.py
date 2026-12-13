"""Explicitly authorized closed-without-response recovery, with a 600-second floor."""
import math
import re
import time

POLICY='fresh8-early-disconnect-retry-v3-20261210'
DETAIL='Remote end closed connection without response'
DETAILS={DETAIL, '[Errno 104] Connection reset by peer', '<urlopen error [Errno 104] Connection reset by peer>'}


def number(value):
    return type(value) in (int,float) and math.isfinite(value) and value>=0


def eligible(record):
    detail = record.get('detail')
    handshake_timeout = (isinstance(detail, str) and
        re.fullmatch(r'<urlopen error _ssl\.c:[0-9]+: The handshake operation timed out>', detail) is not None
        and number(record.get('seconds')) and record['seconds'] >= 600)
    return (record.get('ok') is False and record.get('usage_unknown') is True
        and record.get('terminal_response') is False and record.get('request_state_advanced') is False
        and record.get('transport')=='http' and record.get('provider') in ('packy','ark')
        and record.get('error_code')=='unknown_dispatch_requires_reconciliation'
        and record.get('request_timeout_seconds')==600 and (detail in DETAILS or handshake_timeout)
        and number(record.get('seconds')) and number(record.get('started_at')))


def ready_at(record,delay,now=None):
    if not eligible(record):raise ValueError('not_authorized_early_disconnect')
    # New attempts record the moment they acquire the provider slot. Legacy
    # attempts do not: their finish time is a conservative upper bound on send.
    sent=record.get('sent_at')
    if not number(sent):sent=record['started_at']+record['seconds']
    return max(time.time() if now is None else now,sent+600)+delay


def archive(run,record,settings):
    import transport_recovery as recovery
    recovery.validate_record(run,record)
    destination=run/'disconnect_history'/(record['request_hash']+'-'+str(record['attempt'])+'.json')
    if not recovery.immutable(destination,record) and recovery.read(destination)!=record:
        raise RuntimeError('disconnect_history_changed')
    events=list(recovery.rows(run/'transport_recovery.jsonl'))
    if not any(x.get('policy')==POLICY and (x.get('request_hash'),x.get('attempt'))==
            (record['request_hash'],record['attempt']) for x in events):
        recovery.llm.append(run/'transport_recovery.jsonl',{'policy':POLICY,'request_hash':record['request_hash'],
            'physical_request_hash':record['physical_request_hash'],'attempt':record['attempt'],'slot':record['slot'],
            'usage_remains_unknown':True,'duplicate_execution_authorized':True,'epoch':time.time(),
            'minimum_seconds_since_dispatch':600,'legacy_timestamp_fallback':'request_finish_time'})
    retry=recovery.read(run/'retry_state.json')
    if not recovery.saved_backoff_covers(retry,record):
        delay=min(settings['retry_max_seconds'],settings['retry_initial_seconds']*2**min(record['attempt']-1,16))
        recovery.llm.atomic(run/'retry_state.json',{**record,'retry_kind':POLICY,'policy':POLICY,
            'delay_seconds':delay,'next_attempt_at':ready_at(record,delay),'state_advanced':False})
    marker=run/'unknown_dispatch.json'
    if marker.is_file() and recovery.read(marker)==record:marker.unlink()
