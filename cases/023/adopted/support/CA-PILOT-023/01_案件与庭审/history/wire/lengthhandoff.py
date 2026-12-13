"""Exact live 021/022/028 overlength incidents only. Run in a fresh isolated child."""
from __future__ import annotations
import contextlib, fcntl, hashlib, importlib, importlib.util, os, stat, subprocess, sys, time
from pathlib import Path

CASES=('021','022','028')
PINS={'opsloop':'14feb12be2732005d32916f962cbab3274f33c27fd87039110a4809412e20724',
      'wireloop':'a2fc0e6bc8e37d9d21db413f839313ef04d2fb90ea7224f2c18d2c17ace6dba4',
      'codecloop':'2828fa45a0bc358f570ae389a1167fe2149b761cc0c00ff8301ac1e0f89de0cb'}

def tools():
    roots=set()
    for name,expected in PINS.items():
        spec=importlib.util.find_spec(name)
        if not spec or not spec.origin or not callable(getattr(spec.loader,'get_data',None)):
            raise ValueError('pinned native recovery module missing: '+name)
        if hashlib.sha256(spec.loader.get_data(spec.origin)).hexdigest()!=expected:
            raise ValueError('native recovery module digest mismatch: '+name)
        roots.add(Path(spec.origin).parent)
    if len(roots)!=1:raise ValueError('native recovery components are not in the same release')
    return importlib.import_module('opsloop'),roots.pop()

def plain(p):
    p=Path(p).absolute()
    if p!=p.resolve():raise ValueError('handoff path redirected')
    return p

def _lockpath(home,cid):
    return plain(plain(home)/'court_length_recovery_v1'/cid/'recovery.lock')

def _eligible(home,cid,ops):
    if cid not in CASES:return None
    pack,rt,case=ops.paths(home,cid)
    if cid=='022':
        from courts import verify_migration
        verify_migration(pack,cid)
    flags=set(ops.stop_paths(home,cid))
    # The native handoff owns only its two documented marker paths. Never override a
    # separate operator request, including one on a different run of the same case.
    if any(plain(p) not in flags for p in (case/'runs').glob('*/STOP_REQUESTED.json')):return None
    r=ops.inspect_case(home,cid)
    return r if r.get('eligible') is True and (r.get('owned_stop') is True or r.get('worker_lock') is True) else None

def inspect(home,cid):
    if cid not in CASES:return False
    try:
        ops,_=tools()
        return not ops._held(_lockpath(home,cid)) and bool(_eligible(home,cid,ops))
    except (ImportError,OSError,RuntimeError,ValueError,TypeError,KeyError):return False

def _preflight(home,cid,root):
    # Resolve only the packaged recovery code and execute native hash checks/hook install in a
    # separate process without credentials or network. This must pass *before* writing a stop.
    src=r"""
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
def offline(ev,args):
 if ev in ('socket.connect','socket.getaddrinfo','socket.sendto','socket.sendmsg','subprocess.Popen','os.system','os.exec','os.posix_spawn','os.spawn','os.fork'):
  raise RuntimeError('network and subprocess disabled')
 if ev=='open' and len(args)>2 and isinstance(args[2],int) and args[2] & (1|2|64|512|1024):
  raise RuntimeError('write disabled')
sys.addaudithook(offline)
import opsloop,wireloop
home,cid=Path(sys.argv[2]),sys.argv[3]
r,pack,rt,case=opsloop._module(home,cid)
wireloop.install_hook(rt,case)
if cid=='022':
 import json, run_case
 proof=json.loads((pack/'migrations/022.json').read_bytes())
 assert proof['new_fingerprint']==run_case.content_fingerprint(case,'codex_cli')[0]
"""
    p=subprocess.run([sys.executable,'-IB','-c',src,str(root),str(home),cid],cwd=home,
          env={'PATH':os.defpath,'LC_ALL':'C.UTF-8','HOME':str(home)},stdin=subprocess.DEVNULL,
          capture_output=True,timeout=150)
    if p.returncode: raise ValueError('native hook preflight did not pass; no stop issued')

def _inhibited():
    f=os.environ.get('COURT_BATCH_INHIBIT')
    return not f or os.path.lexists(f)

def run(home,cid,guard):
    """0 native success, 4 pending after native scoring, 75 busy/superseded owner, 2 held."""
    if cid not in CASES or not callable(guard) or _inhibited():return 2
    home=plain(home)
    ops,root=tools()
    where=_lockpath(home,cid)
    if ops._held(where):return 75
    if not _eligible(home,cid,ops):return 75
    where.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    with os.fdopen(os.open(where,os.O_NOFOLLOW|os.O_CREAT|os.O_NONBLOCK|os.O_RDWR,0o600),'r+b') as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):raise ValueError('not a regular handoff lock')
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return 75
        row=_eligible(home,cid,ops)
        if not row:return 75
        _preflight(home,cid,root)
        if _inhibited():return 2
        row=_eligible(home,cid,ops)
        if not row:return 75
        log=plain(row['log'])
        if not log.is_file():raise ValueError('original append log unavailable; no stop issued')
        ops.request_stop(home,cid)
        pack,rt,case=ops.paths(home,cid)
        flagpaths=set(ops.stop_paths(home,cid))
        def safe_point():
            return not _inhibited() and not any(plain(p) not in flagpaths for p in (case/'runs').glob('*/STOP_REQUESTED.json'))
        deadline=time.monotonic()+700
        while ops._held(pack/'supervisor'/(cid+'.worker.lock')) or ops._held(case/'.run.lock'):
            if not safe_point():return 2
            if time.monotonic()>=deadline:return 75
            time.sleep(1)
        if not safe_point():return 2
        if not _eligible(home,cid,ops):return 2
        from wireloop import install_hook
        def combined(rt,case):
            # No paid send before both hooks are in place. Wire hook underneath
            # the account boundary; both last to child exit and affect this case only.
            install_hook(rt,case);guard(rt,case)
            if not safe_point():raise RuntimeError('batch or case stopped; native ticket retained')
        with log.open('a',encoding='utf8',buffering=1) as stream,contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
            print('[ten-case handoff] exact request, original legal state and score rules retained',flush=True)
            rc=ops.recover(home,cid,combined,wait_seconds=0)
        return 4 if rc==1 else rc
