"""Targeted ownership handoff for three verified Codex start-length loops; Linux native flock."""
from __future__ import annotations
import contextlib, datetime, fcntl, hashlib, importlib.util, json, os, re, secrets, subprocess, sys, tempfile, time
from pathlib import Path

OWNER='codex-length-loop-rescue-v1'
LIMIT=1048576
# native bundle / case / run / saturated request / slot / actor / original characters / native manifest SHA-256
SPECS={
 '021':('fixed3_021_024_v2','021_Nelson','gpt_r1','5443e016221b','step-8/77','R_DEFENSE',1052229,'dca7433d2f8b92df39c67ca1c360a9708998f3eb655935bd85dc2267525cd9d8'),
 '022':('fixed3_022_024_recovery_r1','022_Riccardi','calibration_reference','73f90a2e2e5e','score-packy/1','SCORER',1153763,'ff4c7bc33731e8cbe0b212a3f246410fc3e0b4fd0b45483710be47bc2f23fb39'),
 '028':('four_cases_027_028_032_033_v1','028_Bannon','gpt_r1','e2b81d4f6481','score-packy/1','SCORER',1193388,'ccb3eb7ae13316f93cdddf318153dc6c564eecc81ccd532c3930ea3261f24729')}
def paths(home,cid):
    name,folder,*_=SPECS[cid];pack=Path(home).resolve()/'court_multiround_v1/casepacks'/name
    rt=pack/'native'/cid if cid=='028' else pack/'runtime'
    return pack,rt,rt/folder
def _files(home,cid):
    pack,rt,case=paths(home,cid)
    return pack,rt,case,pack/('runner.py' if cid=='028' else 'run_fixed3.py'),pack/('release.json' if cid=='028' else 'fixed3_release.json')
def _json(p):
    try:
        obj=json.loads(p.read_bytes())
        if not isinstance(obj,dict):raise ValueError(str(p)+' is not a JSON object')
        return obj
    except FileNotFoundError:return {}
def _plain(p):
    if p!=p.resolve():raise ValueError('unexpected symlink: '+str(p))
def _held(p):
    _plain(p)
    try:
        with p.open('rb') as f:
            try:fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
            except BlockingIOError:return True
            return False
    except FileNotFoundError:return False
def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def _pins(home,cid):
    pack,rt,case,runner,mfile=_files(home,cid)
    for p in (pack,case,mfile,runner,pack/'bundle_integrity.py',case/'STOP_REQUESTED.json',case/'runs'/SPECS[cid][2]):_plain(p)
    if _sha(mfile)!=SPECS[cid][-1]:raise ValueError('native release version differs')
    manifest=_json(mfile)['files']
    for f in (runner,pack/'bundle_integrity.py'):
        if _sha(f)!=manifest.get(f.name):raise ValueError(f.name+' changed')
    if cid=='022':
        mig=_json(pack/'migrations/022.json')
        if mig.get('case')!='022' or not mig.get('new_fingerprint') or type(mig.get('provider_calls')) is not int or mig['provider_calls']!=0:
            raise ValueError('required 022 migration receipt missing')
        oldpack=pack.parent/'fixed3_021_024_v2';oldcase=oldpack/'runtime/022_Riccardi'
        if _held(oldpack/'supervisor/022.worker.lock') or _held(oldcase/'.run.lock'):raise ValueError('022 original worker is active')
        if _held(oldpack/'supervisor/.manager.lock'):
            manager=_json(oldpack/'supervisor/manager.json')
            cases=manager.get('cases')
            if manager.get('state')!='active' or not isinstance(cases,list) or not cases or not manager.get('started'):
                raise ValueError('022 original manager ownership unconfirmed')
            if cid in cases:
                oldstate=_json(oldpack/'supervisor/022.json')
                if oldstate.get('state')!='paused' or str(oldstate.get('time') or '')<str(manager['started']):
                    raise ValueError('022 original worker may still be queued')
    return pack,rt,case,runner

def _last(p):
    _plain(p)
    try:
        with p.open('rb') as f:
            sz=f.seek(0,2);f.seek(max(0,sz-262144));raw=f.read()
        lines=raw.splitlines()
        if sz>262144 and lines:lines=lines[1:]
        return [json.loads(l) for l in lines[-2:] if l.strip()]
    except FileNotFoundError:return []

def _match(home,cid):
    _,_,case=paths(home,cid)
    _,_,run,prefix,slot,role,chars,_=SPECS[cid];folder=case/'runs'/run
    retry_path=folder/'retry_state.json';_plain(retry_path)
    retry=_json(retry_path); hh=retry.get('request_hash') or ''
    if not re.fullmatch(prefix+'[a-f0-9]{52}',hh):return False, 'not the specified native retry hash',{}
    if (folder/'call_cache'/(hh+'.json')).exists():return False,'native success already present for this request',{}
    if (folder/'wire_input_repair_v1/terminal'/(hh+'.json')).exists():return False,'saved terminal length decision; identical request is not retried',{}
    rows=_last(folder/'call_attempts.jsonl');expected=(hh,slot,role,'packy')
    def ident(r):return tuple(r.get(k) for k in ('request_hash','slot','role','provider'))
    if ident(retry)!=expected or retry.get('state_advanced') is not False:return False,'retry-state/slot mismatch',{}
    inflight_path=folder/'inflight_request.json';_plain(inflight_path)
    inflight=_json(inflight_path)
    if inflight_path.exists() and ident(inflight)!=expected:
        return False,'a different request is now in flight; no stop issued',{}
    if len(rows)!=2:return False,'no two consecutive failure receipts',{}
    for r in rows:
        if (ident(r)!=expected or r.get('ok') is not False or r.get('request_state_advanced') is not False or
            r.get('transport')!='codex_cli' or r.get('error_code')!='codex_process_failed' or type(r.get('attempt')) is not int):return False,'native failure receipt does not match',{}
        d=str(r.get('detail','')).replace('\\\"','"')
        if ('input_too_large' not in d or not re.search(r'"max_chars"\s*:\s*1048576\b',d) or not re.search(r'"actual_chars"\s*:\s*'+str(chars)+r'\b',d)):
            return False,'last failure was not this exact input-length rejection',{}
    if rows[-1]['attempt']!=rows[-2]['attempt']+1 or rows[-1]['attempt']!=retry.get('attempt'):
        return False,'retry ledger changed; check again',{}
    return True,'confirmed repeated unchanged overlength input',dict(request_full=hh,matching_attempts=2,latest_attempt=retry.get('attempt'))

def stop_paths(home,cid):
    # Native ResponsesBackend._wait observes ledger.path.parent. Trial ledger is under case;
    # quality graders have a separate usage ledger under runs/<run>, not under case.
    _,_,case=paths(home,cid); result=[case/'STOP_REQUESTED.json']
    if cid in ('022','028'):result.append(case/'runs'/SPECS[cid][2]/'STOP_REQUESTED.json')
    for f in result:_plain(f)
    return result

def _owned(m,cid):
    return m.get('owner')==OWNER and m.get('case')==cid and m.get('request')==SPECS[cid][3] and re.fullmatch('[a-f0-9]{32}',str(m.get('ticket',''))) is not None

def inspect_case(home,cid):
    pack,_,case=paths(home,cid);spec=SPECS[cid];sup=pack/'supervisor'
    d=dict(case=cid,eligible=False,active=None,owned_stop=False,reason='',log=str(pack/'logs'/(cid+'.log')),run=spec[2],request=spec[3],original_chars=spec[6],limit=LIMIT,matching_attempts=0)
    try:
        _pins(home,cid)
        w,r,m=(_held(p) for p in (sup/(cid+'.worker.lock'),case/'.run.lock',sup/'.manager.lock'))
        state=_json(sup/(cid+'.json'));flag=case/'STOP_REQUESTED.json';marker=_json(flag);ours=_owned(marker,cid)
        d.update(active=w or r,worker_lock=w,run_lock=r,manager_lock=m,owned_stop=ours,state=state.get('state'),native_run=state.get('run'))
        if flag.exists() and not ours:d['reason']='another stop request exists; not ours';return d
        for auxiliary in stop_paths(home,cid)[1:]:
            if auxiliary.exists() and (not ours or _json(auxiliary)!=marker):
                d['reason']='another stop request exists on scoring run; not ours';return d
        ok,why,extra=_match(home,cid);d.update(extra)
        if not ok:d['reason']=why;return d
        if ours:
            d.update(eligible=True,reason='owned stop requested; wait for or continue handoff');return d
        stage={'021':'court_start_or_resume','022':'calibrating','028':'grading'}[cid]
        if not w or state.get('state')!=stage or (cid!='022' and state.get('run')!=spec[2]):
            d['reason']='no matching live native worker/stage; no stop issued';return d
        # Old retry_state can survive after unrelated errors; current case must still be actively polling this request.
        if time.time()-(case/'runs'/spec[2]/'retry_state.json').stat().st_mtime>900:
            d['reason']='retry state too old for live takeover';return d
        d.update(eligible=True,reason=why)
    except (KeyError,OSError,ValueError,TypeError) as ex:
        d.update(reason='cannot verify current branch: '+str(ex)[:550])
    return d

def request_stop(home,cid):
    """Only the exact observed stuck request. Native retry polls at <=1 second."""
    d=inspect_case(home,cid)
    if not d['eligible']:raise ValueError(cid+': '+d['reason'])
    flags=stop_paths(home,cid);target=flags[0];created=False
    if d['owned_stop']:
        v=_json(target)
        if not _owned(v,cid):raise ValueError('stop marker changed')
    else:
        v=dict(owner=OWNER,case=cid,request=SPECS[cid][3],ticket=secrets.token_hex(16),requested_at=time.time())
        fd,tmp=tempfile.mkstemp(prefix='.length-stop-',dir=target.parent)
        try:
            with os.fdopen(fd,'w') as f:json.dump(v,f);f.flush();os.fsync(f.fileno())
            os.link(tmp,target);created=True  # never overwrite manual stop
        finally:os.unlink(tmp)
    for extra in flags[1:]:
        if _json(target)!=v:raise ValueError('stop marker changed while preparing scoring stop')
        try:os.link(target,extra)
        except FileExistsError:
            if _json(extra)!=v:
                raise ValueError('unrelated grading stop appeared; keep both requests and inspect before any resume')
    return dict(case=cid,marker=str(target),stop_paths=list(map(str,flags)),created=created,ticket=v['ticket'])

def _module(home,cid):
    pack,rt,case,runner=_pins(home,cid)
    sys.path.insert(0,str(pack))
    name='_repair_verified_owner_'+cid
    spec=importlib.util.spec_from_file_location(name,runner);r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
    if (Path(r.ROOT),r.CASES[cid])!=(pack,case.name):raise ValueError('unexpected native case mapping')
    r.verify()
    return r,pack,rt,case

def _consume(target,marker):
    temp=target.with_name('.length-own-stop-'+marker['ticket']+'-'+secrets.token_hex(6)+'.used')
    os.rename(target,temp)
    if _json(temp)!=marker:
        # Restore a foreign stop under its native name without overwriting a newer one.
        try:os.link(temp,target)
        except FileExistsError:pass
        raise ValueError('a newer stop request was received; not proceeding')
    return temp

def recover(home,cid,install_hook,*,wait_seconds=700):
    """Run in a clean worker interpreter with original logs opened for append by the launcher."""
    r,pack,rt,case=_module(home,cid)
    target=case/'STOP_REQUESTED.json'
    marker=_json(target)
    if not _owned(marker,cid):raise ValueError('no stop ticket owned by this repair')
    install_hook(rt,case)
    flags=stop_paths(home,cid)
    when=time.monotonic()
    while True:
        if any(_json(p)!=marker for p in flags):raise RuntimeError('stop ticket was replaced or withdrawn')
        try:guard=r.worker_lock(cid);break
        except RuntimeError:
            if time.monotonic()-when>=wait_seconds:raise RuntimeError('worker still active; owned stop kept; retry later')
            time.sleep(1)
    # Holding the *original* native worker flock closes the removal/restart gap; siblings have independent locks.
    with guard:
        _pins(home,cid) # original 022 manager may have scheduled a new run while waiting
        if _held(case/'.run.lock'):raise RuntimeError('another owner holds case lock; retained native stop')
        state=_json(pack/'supervisor'/(cid+'.json'))
        if state.get('state')!='paused' or ('user_stop' not in str(state.get('reason','')).lower() and 'stop requested' not in str(state.get('reason','')).lower()):
            raise RuntimeError('no matching native stopped checkpoint; retained native stop')
        when_stopped=datetime.datetime.fromisoformat(state['time']).timestamp()
        if when_stopped+1<marker['requested_at']:raise RuntimeError('stop record predates the repair ticket')
        ok,why,more=_match(home,cid)
        if not ok:raise RuntimeError('source moved after stop; not resuming: '+why)
        def dup_lock(which):
            if which!=cid:raise RuntimeError('worker attempted to acquire unrelated case lock')
            return os.fdopen(os.dup(guard.fileno()),'rb')
        r.worker_lock=dup_lock
        if any(_json(p)!=marker for p in flags):raise RuntimeError('user/coordinator issued a different stop')
        # Last file removed is the main case stop; hold native worker flock throughout.
        archives=[]
        try:
            for p in reversed(flags):archives.append((p,_consume(p,marker)))
        except BaseException:
            for p,archive in archives:
                try:os.link(archive,p)
                except FileExistsError:pass
            raise
        print(f'[length handoff] {cid} {more["request_full"][:12]} | native kernel worker lock held | existing logs/checkpoint retained',flush=True)
        try:
            return int(r.work(cid,'codex_cli'))
        except BaseException:
            # A bootstrap exception did not claim successful continuation. Preserve our stop if nobody else requested one.
            for p,archive in archives:
                try:os.link(archive,p)
                except FileExistsError:pass
            raise

def aggregate(home,cid):
    """Refresh through the original implementation only when it can lock the complete group."""
    pack,_,_,runner=_pins(home,cid)
    sup=pack/'supervisor'
    if _held(sup/'.manager.lock') or any(_held(p) for p in sup.glob('*.worker.lock')):
        return {'case':cid,'status':'deferred','reason':'native manager or a sibling is active','report':str(pack/'results/report.html')}
    a=subprocess.run([sys.executable,'-B',str(runner),'results','--case',cid],cwd=pack,
                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
    return {'case':cid,'status':'completed' if a.returncode==0 else 'deferred','native_returncode':a.returncode,
          'report':str(pack/'results/report.html')}
