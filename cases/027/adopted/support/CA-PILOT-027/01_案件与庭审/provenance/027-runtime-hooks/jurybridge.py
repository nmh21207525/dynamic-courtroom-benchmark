"""Continue the existing 027/032 jury revision. This entry never migrates or modifies source/grade rules.
run() must be called in an isolated per-case process, after the parent has verified credential replacement.
"""
from __future__ import annotations
import contextlib, errno, fcntl, hashlib, importlib.util, json, os, re, sys
from pathlib import Path
import four

CASES={'027':'027_Chiu','032':'032_Matthews'}
REVS={'027':'027_jury_r3','032':'032_jury_r2'}
BASE='ccb3eb7ae13316f93cdddf318153dc6c564eecc81ccd532c3930ea3261f24729'
PRE='1317677ec264ba5795525dd0029d18ce99eb9004232994696a01a3d953a92ff6'
PINS={'027':{BASE:'4b39f3a505e1d8d0c1351d34422d70e2e3af14709bf2252d17446d12b8a3714f',PRE:'d81526237980161f5f1cc0a62584baaf9b460ede35c7dc8366b470f8be8a0f3e'},
      '032':{BASE:'9d7eae20362793e68b1dc41e01b8607fe7ca3d57a40f69a3ed7081b7110662c4'}}
OLD={'027':'01M7WVHV9E87MQ67N9M7XT2SMD','032':'01M7WVHTWYS7ZHN82TH1XPWY6F'}
PRECON='A preclusion response supplies no unrelated source/route limit.'
class Blocked(ValueError): pass
class Occupied(RuntimeError): pass

def need(cond,msg):
    if not cond:raise Blocked(msg)
def paths(home,c):
    need(c in CASES,'unsupported jury case')
    pk=Path(home).resolve()/'court_multiround_v1/casepacks';src=pk/four.SOURCE
    pre=pk/four.REV
    ancestors=[(src,BASE,four.BLOCK[c])]
    if c=='027' and pre.exists():ancestors=[(src,BASE,PRECON),(pre,PRE,four.BLOCK[c])]
    dest=pk/REVS[c]
    need(all(p==p.resolve() and p.is_dir() for p in [pk,dest]+[a[0] for a in ancestors]),'missing/redirected jury revision; no court migration performed')
    return pk,ancestors,dest,dest/'native'/c/CASES[c]
def plain(p):
    need(p.resolve()==p and p.is_file(),'missing/redirected native file: '+p.name);return p
def read(p):return json.loads(plain(p).read_bytes())
def sha(p):return hashlib.sha256(plain(p).read_bytes()).hexdigest()
def held(p):
    need(p.resolve()==p,'redirected native lock')
    v=four._l(p)
    if v is None:raise Blocked('native lock ownership unknown')
    return v
def stops(case):
    return [case/'STOP_REQUESTED.json',*(case/'runs').glob('*/STOP_REQUESTED.json')]
def bind(c,ancestors,pack,case):
    parent,pin,_=ancestors[-1];new=PINS[c].get(pin)
    for src,old,_ in ancestors:need(sha(src/'release.json')==old,'parent release does not match '+src.name)
    need(sha(pack/'release.json')==new and case.resolve()==case and case.is_dir(),'jury release/case mismatch')
    rec=read(pack/'jury_migration.json')
    need(isinstance(rec,dict) and rec.get('case')==c and rec.get('new_release')==new and rec.get('parent_release')==pin
         and rec.get('source')==str(parent) and type(rec.get('provider_calls')) is int and rec['provider_calls']==0
         and all(isinstance(rec.get(k),str) and re.fullmatch('[a-f0-9]{64}',rec[k]) for k in ('old_fingerprint','new_fingerprint'))
         and rec['old_fingerprint']!=rec['new_fingerprint'],'jury migration receipt mismatch')
    need(rec.get('original_reason')==four.BLOCK[c] and rec.get('transferred_grades') is False and rec.get('case_id')=='CA-PILOT-'+c,'jury migration provenance mismatch')
    if len(ancestors)>1:plain(parent/'migration_027.json')
def no_stops(c,ancestors,case):
    for d in [case]+[a[0]/'native'/c/CASES[c] for a in ancestors]:
        need(all(p.resolve()==p and not p.exists() for p in stops(d)),'user stop flag; do not auto-resume')
def parked(c,ancestors,check_locks=True):
    for src,_,why in ancestors:
        sup=src/'supervisor';case=src/'native'/c/CASES[c]
        if check_locks and (held(sup/(c+'.worker.lock')) or held(case/'.run.lock')):raise Occupied('ancestor owns this case')
        parent=read(sup/(c+'.json'))
        need(parent.get('state')=='paused' and parent.get('during')=='calibrating' and why in str(parent.get('reason') or ''),'ancestor checkpoint changed; native migration authority must be reconciled')
        if held(sup/'.manager.lock'):
            try:mgr=read(sup/'manager.json')
            except (OSError,ValueError):raise Occupied('ancestor manager/score audit owns shared lock') from None
            if not (isinstance(mgr,dict) and mgr.get('state')=='active' and isinstance(mgr.get('cases'),list) and mgr.get('cases') and mgr.get('started')):
                raise Occupied('ancestor manager/score audit owns shared lock')
            if c in mgr['cases'] and (not parent.get('time') or parent['time']<mgr['started']):
                raise Occupied('ancestor manager is selecting this case')
def category(c,d,n,m):
    if (n,m)==(8,4):return ('complete','native audit verified 8 singles / 4 means')
    if d.get('state') in ('completed','pending_grades','audit_or_aggregation_pending'):
        return ('audit_ready','native scores need verification before any further model action')
    why=str(d.get('reason') or '')
    # Only the old, specifically reported failure is eligible for approved rotation. A fresh 401 may not be retried.
    if (d.get('case')==c and d.get('state')=='paused' and d.get('during')=='calibrating'
        and re.search(r'\b401\s+unauthorized\b',why,re.I) and ('因内容违规已被停用' in why or 'disabled for a content policy violation' in why.lower())
        and re.findall(r'request id:\s*([a-z0-9-]+)',why,re.I)==[OLD[c]]):
        return ('ready','saved known old-token rejection, subject to parent verification of replacement')
    return ('blocked','latest checkpoint is not the recorded historical rejection or a completed native run')
def inspect(home,c):
    result=dict(case=c,state='blocked',reason='',singles=None,means=None)
    try:
        pk,anc,pack,case=paths(home,c)
        result.update(branch=pack.name,log=str(pack/'logs'/(c+'.log')))
        bind(c,anc,pack,case)
        no_stops(c,anc,case)
        sup=pack/'supervisor'
        if held(sup/'.manager.lock') or held(sup/(c+'.worker.lock')) or held(case/'.run.lock'):
            raise Occupied('current native manager or worker owns case')
        parked(c,anc)
        d=read(sup/(c+'.json'))
        n,m,_=four._scores(pack,c)
        state,why=category(c,d,n,m)
        result.update(state=state,reason=why,singles=n,means=m,native_state=d.get('state'),during=d.get('during'),request_id=OLD[c] if state=='ready' else None)
    except Occupied as e:result.update(state='wait',reason=str(e))
    except Exception as e:result.update(state='blocked',reason=str(e)[:300] if isinstance(e,Blocked) else 'native evidence could not be read: '+type(e).__name__)
    return result
@contextlib.contextmanager
def locked(path):
    fd=os.open(plain(path),os.O_RDONLY|os.O_NOFOLLOW)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as ex:
            if ex.errno in (errno.EAGAIN,errno.EWOULDBLOCK,errno.EACCES):raise Occupied('native process acquired lock') from None
            raise
        yield
    finally:os.close(fd)

def native_runner(pack,c):
    # Verify the digest of the verifier itself before importing it; no unbound code can be used to check itself.
    manifest=read(pack/'release.json'); index=manifest['files']
    for f in ('runner.py','bundle_integrity.py'):need(sha(pack/f)==index[f],'native release file hash mismatch')
    sys.path.insert(0,str(pack));sys.dont_write_bytecode=True
    for mod in ('engine','run_case','scoring'):
        need(mod not in sys.modules,'native modules already loaded; run in a fresh case process')
    if 'bundle_integrity' in sys.modules:
        need(Path(sys.modules['bundle_integrity'].__file__).resolve()==pack/'bundle_integrity.py','mixed bundle verifiers')
    import bundle_integrity
    need(Path(bundle_integrity.__file__).resolve()==pack/'bundle_integrity.py','native verifier imported from wrong branch')
    bundle_integrity.verify(pack)
    spec=importlib.util.spec_from_file_location('_jury_native_runner_'+c,pack/'runner.py')
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    need(mod.CASES=={c:CASES[c]} and mod.ROOT==pack,'native jury route mismatch');return mod

def _execute(home,c,audit_only,install_guard):
    pk,anc,pack,case=paths(home,c)
    row=inspect(home,c)
    if row['state']=='complete':return 0
    if row['state']=='wait':return 75
    need(row['state'] in (('ready','audit_ready') if audit_only else ('ready',)),'jury case unavailable: '+row['reason'])
    with contextlib.ExitStack() as stack:
        # The jury release already owns its migrated state. An install lock plus source ownership prevents overlapping old launches.
        stack.enter_context(locked(pk/('.'+REVS[c]+'.install.lock')))
        for src,_,_ in anc:
            stack.enter_context(locked(src/'supervisor'/(c+'.worker.lock')))
            stack.enter_context(locked(src/'native'/c/CASES[c]/'.run.lock'))
        stack.enter_context(locked(pack/'supervisor/.manager.lock'))
        bind(c,anc,pack,case);no_stops(c,anc,case);parked(c,anc,False)
        if held(pack/'supervisor'/(c+'.worker.lock')) or held(case/'.run.lock'):raise Occupied('native worker acquired case')
        d=read(pack/'supervisor'/(c+'.json'));n,m,_=four._scores(pack,c)
        st,why=category(c,d,n,m)
        if st=='complete':return 0
        need(st in (('ready','audit_ready') if audit_only else ('ready',)),'native checkpoint changed: '+why)
        r=native_runner(pack,c)
        rc=0
        if not audit_only:
            log=plain(pack/'logs'/(c+'.log'))
            with log.open('a',encoding='utf8',buffering=1) as stream,contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
                print('[batch credential transition] '+c+' existing revision; historical 401 kept; resume with verified provider route and unmodified native rules',flush=True)
                from wireextra import install_hook
                install_hook(case.parent,case)
                if install_guard:install_guard(case.parent,case)
                no_stops(c,anc,case)
                # runner.work holds its original worker and runtime locks, checks user stop at native boundaries and reuses verified results.
                rc=r.work(c,'codex_cli')
        # The runner is single-case here: refresh cannot modify sibling cases.
        r.refresh()
        n,m,_=four._scores(pack,c)
        return 0 if (n,m)==(8,4) else (rc if rc else 4)
def run(home,cid,install_guard=None):
    try:return _execute(home,cid,False,install_guard)
    except Occupied:return 75
def audit(home,cid):
    try:return _execute(home,cid,True,None)
    except Occupied:return 75
