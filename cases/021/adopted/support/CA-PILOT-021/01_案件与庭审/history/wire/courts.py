"""Pinned, single-case handoff to the six original native workers (Linux)."""
from __future__ import annotations
import contextlib
import csv
import fcntl
import hashlib
import importlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import sys

OLD = 'fixed3_021_024_v2'
REV = 'fixed3_022_024_recovery_r1'
FOUR = 'four_cases_027_028_032_033_v1'
PINS = {OLD: 'dca7433d2f8b92df39c67ca1c360a9708998f3eb655935bd85dc2267525cd9d8',
        REV: 'ff4c7bc33731e8cbe0b212a3f246410fc3e0b4fd0b45483710be47bc2f23fb39',
        FOUR: 'ccb3eb7ae13316f93cdddf318153dc6c564eecc81ccd532c3930ea3261f24729'}
CASES = {'021': (OLD,'021_Nelson'), '022': (REV,'022_Riccardi'), '023': (REV,'023_Sutton_Jackson'),
         '024': (REV,'024_Andersen'), '028': (FOUR,'028_Bannon'), '033': (FOUR,'CA-PILOT-033')}
MIGRATED = {'022':'Use admitted facts and a separate source-grounded special finding.',
            '023':'Return the complete qualification/continuation group or no answer.',
            '024':'Object to an actual opposing target on its public represented charge or matter and ground.'}
LONG = frozenset({'021','022','028'})  # three recognized *historical* live-loop takeover signatures
FORMALS = ('gpt_r1','gpt_r2','seed_r1','seed_r2')
GRADERS = ('gpt','seed')


def plain(p):
    if p != p.resolve():
        raise ValueError('unexpected path redirection: '+str(p))
    return p


def obj(p, optional=False):
    try: d=json.loads(plain(p).read_bytes())
    except FileNotFoundError:
        if optional: return {}
        raise
    if not isinstance(d,dict): raise ValueError('not a JSON object: '+str(p))
    return d


def sha(p): return hashlib.sha256(plain(p).read_bytes()).hexdigest()


def paths(home,cid):
    name,folder=CASES[cid]
    pack=plain(Path(home).absolute()/'court_multiround_v1'/'casepacks'/name)
    rt=pack/'native'/cid if name==FOUR else pack/'runtime'
    return pack,plain(rt),plain(rt/folder)


def manifest(pack):
    four=pack.name==FOUR
    entry=pack/('runner.py' if four else 'run_fixed3.py')
    p=pack/('release.json' if four else 'fixed3_release.json')
    if sha(p)!=PINS[pack.name]: raise ValueError('native release hash differs: '+pack.name)
    files=obj(p)['files']
    for n in (entry,pack/'bundle_integrity.py'):
        if files.get(n.name)!=sha(n):raise ValueError('native launcher hash differs: '+str(n))
    return entry,files


def verify_migration(pack,cid):
    old=pack.parent/OLD
    manifest(old)
    src=plain(old/'runtime'/CASES[cid][1])
    s=obj(old/'supervisor'/(cid+'.json')); mig=obj(pack/'migrations'/(cid+'.json'))
    if s.get('state')!='paused' or s.get('during')!='calibrating' or MIGRATED[cid] not in str(s.get('reason','')):
        raise ValueError('original case moved from its recorded migration boundary')
    if (mig.get('case')!=cid or mig.get('source_case')!=str(src) or type(mig.get('provider_calls')) is not int
        or mig['provider_calls']!=0 or mig.get('paused_run') not in ('calibration_reference','calibration_weak')
        or MIGRATED[cid] not in str(mig.get('held_reason',''))
        or not all(re.fullmatch('[0-9a-f]{64}',str(mig.get(k,''))) for k in ('source_fingerprint','new_fingerprint'))
        or not isinstance(mig.get('runs'),list) or not mig['runs']):
        raise ValueError('migration receipt does not bind this original checkpoint and revision')
    return mig


def _held(p):
    # Observes exclusive native ownership; compatible shared batch readers deliberately do not block siblings.
    try:f=plain(p).open('rb')
    except FileNotFoundError:return False
    with f:
        try:fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:return True
        return False


@contextlib.contextmanager
def _lock(p,mode):
    plain(p)
    with p.open('a+b') as f:
        fcntl.flock(f,mode|fcntl.LOCK_NB)
        yield f


def _fences(pack,cid):
    fences=[pack/'supervisor/.manager.lock']
    if cid in MIGRATED:
        old=pack.parent/OLD
        fences += [old/'supervisor/.manager.lock',old/'supervisor'/(cid+'.worker.lock'),
                   old/'runtime'/CASES[cid][1]/'.run.lock']
    return sorted(fences)


def _stop(case,state):
    if (plain(case/'STOP_REQUESTED.json').exists()
        or any(plain(p).exists() for p in plain(case/'runs').glob('*/STOP_REQUESTED.json'))):
        return True
    return state.get('state')=='paused' and bool(re.search(r'\buser_stop\b|stop requested|已申请安全暂停',str(state.get('reason','')),re.I))


def _stopped(pack,cid,case,state):
    if _stop(case,state):return True
    # Old/migrated branches share the operator's stop authority even when their work
    # records live under different paths. Never delete or infer expiry of a stop.
    if cid in MIGRATED:
        ancestor=plain(pack.parent/OLD/'runtime'/CASES[cid][1])
        return _stop(ancestor,{})
    return False


def _read(home,cid):
    pack,rt,case=paths(home,cid)
    entry,_=manifest(pack)
    migration=verify_migration(pack,cid) if cid in MIGRATED else {}
    if not case.is_dir():raise ValueError('missing native case: '+str(case))
    st=obj(pack/'supervisor'/(cid+'.json'),optional=True)
    identity=obj(case/('world/manifest.json' if pack.name==FOUR else 'case.json'))
    if identity.get('case_id')!='CA-PILOT-'+cid or (st and st.get('case')!=cid):
        raise ValueError('crossed or missing case identity')
    return pack,rt,case,entry,migration,st


def inspect(home,cid):
    """No model calls, writes, or imports from a casepack. Errors are deliberately fail-closed."""
    pack,rt,case,_,_,st=_read(home,cid)
    workers=[pack/'supervisor'/(cid+'.worker.lock'),case/'.run.lock']
    held=[str(p) for p in [*workers,*_fences(pack,cid)] if _held(p)]
    return dict(case=cid,state=st.get('state'),reason=st.get('reason'),during=st.get('during'),run=st.get('run'),
                time=st.get('time'),manual_stop=_stopped(pack,cid,case,st),busy=bool(held),held=held,
                log=str(plain(pack/'logs'/(cid+'.log'))),case_dir=str(case),
                supervisor_hash=hashlib.sha256(json.dumps(st,sort_keys=True,ensure_ascii=False).encode()).hexdigest())


def _bind(pack,entry):
    # A worker subprocess is required: native modules reuse unqualified package names.
    sys.dont_write_bytecode=True
    if any(n in sys.modules for n in ('engine','run_case','bundle_integrity')):
        raise RuntimeError('native case modules were already imported; start a fresh case worker')
    sys.path.insert(0,str(pack))
    spec=importlib.util.spec_from_file_location('_batchten_native_'+pack.name,entry)
    r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
    if r.ROOT!=pack or r.STATE!=pack/'supervisor' or r.OUT!=pack/'results':
        raise ValueError('unexpected roots in native runner')
    r.verify()
    return r


def _dup(fd,cid,which):
    if which!=cid:raise ValueError('unrelated case lock requested')
    return os.fdopen(os.dup(fd),'rb')


def work(home,cid,install_guard=None, *, expected_state_hash=None):
    """Run in a disposable single-case child; append original log; 75 ownership conflict, 2 pause, 1 grades pending."""
    pack,rt,case,entry,_,_=_read(home,cid)
    with contextlib.ExitStack() as stack:
        try:
            for p in _fences(pack,cid):stack.enter_context(_lock(p,fcntl.LOCK_SH))
            worker=stack.enter_context(_lock(pack/'supervisor'/(cid+'.worker.lock'),fcntl.LOCK_EX))
        except BlockingIOError:return 75
        if _held(case/'.run.lock'):return 75
        _,_,_,_,migration,st=_read(home,cid)  # repeat lineage/ownership checks under locks
        if _stopped(pack,cid,case,st):raise RuntimeError('manual stop retained; no native run started')
        if expected_state_hash is not None:
            digest=hashlib.sha256(json.dumps(st,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            if digest!=expected_state_hash: return 75
        if st.get('state')=='completed': return 0   # audit independently
        if not st:raise RuntimeError('missing native supervisor record; this is a resume, not a new trial')
        logpath=plain(pack/'logs'/(cid+'.log'));logpath.parent.mkdir(exist_ok=True)
        log=stack.enter_context(logpath.open('a',encoding='utf8',buffering=1))
        stack.enter_context(contextlib.redirect_stdout(log));stack.enter_context(contextlib.redirect_stderr(log))
        r=_bind(pack,entry)
        if r.CASES.get(cid)!=case.name:raise ValueError('native case map changed')
        sys.path.insert(0,str(rt))
        os.environ.pop('LEGAL_REFERENCE_RUNTIME',None)
        base=importlib.import_module('run_case')
        if Path(base.__file__).resolve()!=rt/'run_case.py' or base.resolve_case(cid)!=case:
            raise ValueError('native runtime was crossed')
        if migration and base.content_fingerprint(case,'codex_cli')[0]!=migration['new_fingerprint']:
            raise ValueError('new runtime fingerprint differs from migration')
        from wireextra import install_hook
        install_hook(rt,case)  # process-scoped; the outer credential guard intentionally wraps it
        if install_guard is not None:
            cleanup=install_guard(rt,case)
            if callable(cleanup):stack.callback(cleanup)
        if _stopped(pack,cid,case,obj(pack/'supervisor'/(cid+'.json'))):raise RuntimeError('manual stop retained')
        r.worker_lock=lambda which:_dup(worker.fileno(),cid,which)
        print('[batch resume] '+cid+' | native checkpoint, custody, scoring and audit retained',flush=True)
        if st.get('state')=='pending_grades':return _grade_only(r,base,case,cid)
        return int(r.work(cid,'codex_cli'))



def _grade_only(r,base,case,cid):
    # Verify each run and native complete grader against its ORIGINAL context first.
    # Pass both providers to the native score calculation so it can recombine their
    # rows; its hash-bound cache path returns complete graders without model I/O.
    base.select_transport('codex_cli')
    fp,_=base.content_fingerprint(case,'codex_cli')
    with base.lock(case):
        base.llm.check_stop(case)
        base.frozen(case,'codex_cli',False,fp)
    pending=[]
    for name in FORMALS:
        run=plain(case/'runs'/name)
        audit=r.audit(cid,name)
        if audit.get('status')=='completed':continue
        if (audit.get('freeze_fingerprint')!=fp or audit.get('eligible_as_formal') is not True
            or not (audit.get('procedure_completion') or {}).get('complete')
            or not re.fullmatch('[0-9a-f]{64}',str(audit.get('quality_input_hash','')))):
            raise ValueError('audit cannot bind completed court before grade-only recovery: '+name)
        kept={}
        for g in GRADERS:
            qpath=run/'scores'/('grader_'+g+'.json')
            current=obj(qpath,optional=True)
            if audit['scores'][g].get('status')=='completed' or current.get('status')=='completed':
                if (current.get('status')!='completed' or current.get('input_sha256')!=audit['quality_input_hash']
                    or audit['scores'][g].get('status')!='completed'):
                    raise ValueError('completed grader does not pass original native audit; not overwritten: '+name+'/'+g)
                kept[qpath]=sha(qpath)
        with base.lock(case):
            base.llm.check_stop(case)
            base.grade_one(case,run,False)
        if not all(sha(p)==h for p,h in kept.items()):raise ValueError('native completed grader changed')
        if r.audit(cid,name)['status']!='completed':pending.append(name)
    r.event(cid,'pending_grades' if pending else 'completed',pending=pending)
    return 1 if pending else 0

def _counts(pack,cid):
    folder=pack/'results'
    def rows(file,keys,expected):
        with plain(folder/file).open('r',encoding='utf-8-sig',newline='') as f:
            group=[r for r in csv.DictReader(f) if r['case_id']==cid]
        ids=[tuple(r[k] for k in keys) for r in group]
        if len(ids)!=len(expected) or set(ids)!=expected:raise ValueError('native aggregate is incomplete/duplicated: '+file)
        complete=0
        for r in group:
            if r['status']!='completed':continue
            if file=='singles.csv':
                n,m=int(r['earned']),int(r['possible']);pc=float(r['percent'])
                if m<=0 or not 0<=n<=m or not math.isfinite(pc) or abs(pc-100*n/m)>1e-6:
                    raise ValueError('invalid native combined score')
            else:
                pc=float(r['mean_percent'])
                if r['completed_repeats']!='2' or not math.isfinite(pc) or not 0<=pc<=100:
                    raise ValueError('invalid native mean')
            complete+=1
        return complete
    singles=rows('singles.csv',('run','grader'),{(r,g) for r in FORMALS for g in GRADERS})
    means=rows('means.csv',('lawyer','grader'),{(l,g) for l in GRADERS for g in GRADERS})
    return singles,means


def refresh(home,cid):
    """Call the verified native aggregate without credentials or a model. One fresh child per group."""
    pack,_,case,entry,_,_=_read(home,cid)
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(_lock(pack/'supervisor/.manager.lock',fcntl.LOCK_EX))
            r=_bind(pack,entry)
            if r.CASES.get(cid)!=case.name:raise ValueError('native mapping changed')
            for sibling,folder in sorted(r.CASES.items()):
                stack.enter_context(_lock(pack/'supervisor'/(sibling+'.worker.lock'),fcntl.LOCK_SH))
                scase=pack/'native'/sibling/folder if pack.name==FOUR else pack/'runtime'/folder
                stack.enter_context(_lock(scase/'.run.lock',fcntl.LOCK_SH))
        except BlockingIOError:return dict(status='deferred',case=cid)
        r.refresh()
        singles,means=_counts(pack,cid)
        return dict(status='completed' if (singles,means)==(8,4) else 'pending',case=cid,
                    singles=singles,means=means,report=str(pack/'results/report.html'))
