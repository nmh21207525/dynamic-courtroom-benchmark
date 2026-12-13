#!/usr/bin/env python3
CID, LABEL, RELEASE, FINGERPRINT = ('023', '023_Sutton_Jackson', 'ff4c7bc33731e8cbe0b212a3f246410fc3e0b4fd0b45483710be47bc2f23fb39', 'a5898cdc16144636db395b56d725f9b59b3676fc4b3c97bad77f4ac8bc8975e8')
TOP=('run_fixed3.py', 'bundle_integrity.py', 'mixed_bridge_v2.py')
RT_FILES=('README.md', 'config.json', 'reference_runtime.json', 'registry.json', 'reporting.py', 'requirements.txt', 'run_case.py', 'setup.sh', 'shared_runtime_manifest.json')
WIRESOURCE={'wire/wireextra.py': '3eadc55575f0a2b85eae763a92938593113f2a2bf5b3c200a059547086398b2e', 'wire/codecloop.py': '2828fa45a0bc358f570ae389a1167fe2149b761cc0c00ff8301ac1e0f89de0cb'}

import argparse, hashlib, json, os, shutil, sys
from pathlib import Path
from fractions import Fraction
ROOT=Path(__file__).resolve().parent
PACK=ROOT/'pack'; RT=PACK/'runtime'; CASE=RT/LABEL
def check(valid, why):
    if not valid: raise ValueError(why)
def plain(p):
    check(p==p.resolve() and p.is_file(), 'missing or redirected file: '+str(p))
    return p
def digest(p):
    h=hashlib.sha256()
    with plain(p).open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def obj(p):
    check(plain(p).stat().st_size<=16*1024*1024,'oversize metadata: '+str(p))
    return json.loads(p.read_bytes())
def canon(d):return json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
def scope(n):
    p=Path(n);v=p.parts
    return (n in TOP or (len(v)==2 and v[0]=='runtime' and v[1] in RT_FILES)
            or (len(v)>=3 and v[:2]==('runtime',LABEL))
            or (len(v)>=3 and v[0]=='runtime' and v[1] in ('engine','scoring') and p.suffix=='.py'))
def verify(*,allow_new=False):
    mp=PACK/'fixed3_release.json'
    check(digest(mp)==RELEASE,'release digest mismatch')
    selected={k:h for k,h in obj(mp)['files'].items() if scope(k)}
    check(all(digest(PACK/k)==h for k,h in selected.items()),'published case/common code or input differs')
    for sub in ('engine','scoring'):
        for p in (RT/sub).rglob('*.py'):
            check(p==p.resolve() and p.relative_to(PACK).as_posix() in selected,'unexpected executable: '+str(p))
    # Only the now hash-verified, scoped native runtime is imported.
    sys.dont_write_bytecode=True
    os.environ.pop('LEGAL_REFERENCE_RUNTIME',None)
    sys.path[:0]=[str(RT),str(PACK)]
    import run_case
    from engine.registry import verify_adapter, registration
    from engine.world import World
    from scoring import grade
    check(Path(run_case.__file__).resolve()==RT/'run_case.py' and Path(grade.__file__).resolve()==RT/'scoring/grade.py','wrong native module')
    check(run_case.resolve_case(CID)==CASE,'wrong case binding')
    verify_adapter(registration('CA-PILOT-'+CID))
    w=World(CASE/'world');check(w.manifest['case_id']=='CA-PILOT-'+CID,'wrong native world')
    fp,files=run_case.content_fingerprint(CASE,'codex_cli')
    check(fp==FINGERPRINT,'native fingerprint differs')
    if not allow_new or (CASE/'freeze.json').exists():
        fr=obj(CASE/'freeze.json')
        check(fr.get('mock') is False and fr.get('transport')=='codex_cli' and fr.get('files')==files and fr.get('content_fingerprint')==fp,'frozen inventory differs')
    return tuple(selected)+('fixed3_release.json',)
def prepare(dst):
    selected=verify()
    dst=Path(dst).absolute()
    check(dst==dst.resolve() and dst!=ROOT and ROOT not in dst.parents and dst not in ROOT.parents and not os.path.lexists(dst),'choose a new directory outside the delivery')
    for name,h in WIRESOURCE.items():
        check(digest(ROOT/'history'/name)==h,'wire adapter source differs')
    dst.mkdir(parents=True,exist_ok=False)
    # A partial private copy cannot be started: the marker is written last.
    for k in selected:
        target=dst/'pack'/k;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(PACK/k,target)
    for name in WIRESOURCE:
        target=dst/'history'/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/'history'/name,target)
    shutil.copyfile(Path(__file__),dst/'case_native.py')
    (dst/'FRESH_WORKSPACE.json').write_bytes(canon(dict(case=CID,release=RELEASE,directory=str(dst))))
    print('Prepared immutable inputs only. No provider calls. '+str(dst))
def live(wire):
    marker=obj(ROOT/'FRESH_WORKSPACE.json');check(marker==dict(case=CID,release=RELEASE,directory=str(ROOT)),'run only in new directory made by prepare')
    verify(allow_new=True)
    import run_fixed3 as owner
    check(Path(owner.__file__).resolve()==PACK/'run_fixed3.py' and owner.CASES.get(CID)==LABEL,'wrong native worker')
    # The multi-case release verifier originally requires other cases' entire datasets.
    # Its single-case replacement checks the pinned complete selected release + the common runtime.
    owner.verify=lambda:verify(allow_new=True)
    choice=ROOT/'NEW_EXPERIMENT.json'; setting=dict(case=CID,transport='codex_cli',wire_repair=bool(wire))
    (PACK/'supervisor').mkdir(exist_ok=True)
    with owner.lock_manager():
        if choice.exists():check(obj(choice)==setting,'cannot change transport option while resuming')
        else:
            with choice.open('xb') as f:f.write(canon(setting))
        if wire:
            for name,h in WIRESOURCE.items():check(digest(ROOT/'history'/name)==h,'wire repair source differs')
            sys.path.insert(0,str(ROOT/'history/wire'))
            from wireextra import install_hook
            install_hook(RT,CASE)
        owner.cred()
        status=owner.work(CID,'codex_cli')
        if status:return status
        singles=[];means=[]
        for name in owner.FORMALS:
            doc=obj(PACK/'results/audit'/CID/(name+'.json'))
            check(doc.get('case_id')=='CA-PILOT-'+CID and doc.get('run')==name and doc.get('eligible_as_formal') is True and doc.get('status')=='completed','incomplete fresh formal audit')
            for grader,s in doc['scores'].items():
                check(grader in owner.GRADERS and s['status']=='completed' and type(s['points']) is type(s['possible']) is int and 0<=s['points']<=s['possible'] and s['possible']>0,'incomplete fresh score')
                singles.append(dict(case=CID,run=name,lawyer=name.split('_')[0],grader=grader,points=s['points'],possible=s['possible'],percent=s['percent'],status='completed'))
        for lawyer in owner.GRADERS:
            for grader in owner.GRADERS:
                pair=[Fraction(x['points']*100,x['possible']) for x in singles if x['lawyer']==lawyer and x['grader']==grader]
                check(len(pair)==2,'two repeats required')
                means.append(dict(case=CID,lawyer=lawyer,grader=grader,mean_percent=round(float(sum(pair)/2),6),status='completed'))
        owner.save(PACK/'results/single_case_result.json',dict(case=CID,singles=singles,means=means))
        return 0
def main():
    p=argparse.ArgumentParser(description='Single-case fixed-three runtime. Default is offline verification.')
    sp=p.add_subparsers(dest='op');sp.add_parser('verify')
    a=sp.add_parser('prepare');a.add_argument('directory')
    a=sp.add_parser('run');a.add_argument('--allow-paid',action='store_true');a.add_argument('--wire-repair',action='store_true')
    a=p.parse_args()
    if a.op in (None,'verify'):
        paths=verify(allow_new=(ROOT/'FRESH_WORKSPACE.json').is_file())
        print(json.dumps(dict(case=CID,release=RELEASE,content_fingerprint=FINGERPRINT,selected_files=len(paths),native_world_loaded=True,provider_calls=0),sort_keys=True));return 0
    if a.op=='prepare':prepare(a.directory);return 0
    if not a.allow_paid:p.error('live evaluation requires run --allow-paid in an explicitly prepared separate workspace')
    return live(a.wire_repair)
if __name__=='__main__':
    try:raise SystemExit(main())
    except (OSError,ValueError,RuntimeError,KeyError,ImportError) as exc:raise SystemExit(str(exc))
