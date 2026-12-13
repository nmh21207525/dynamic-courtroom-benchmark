#!/usr/bin/env python3
CID,LABEL,RELEASE,FP=('033', 'CA-PILOT-033', 'ccb3eb7ae13316f93cdddf318153dc6c564eecc81ccd532c3930ea3261f24729', '72404358c495804467b250571f400b609e8b601017477669e41c01707530955b')

from fractions import Fraction
from pathlib import Path
import argparse, hashlib, json, os, sys, shutil
ROOT=Path(__file__).resolve().parent
PACK=ROOT/'pack'; RT=PACK/'native'/CID; CASE=RT/LABEL
def need(ok,why):
    if not ok:raise ValueError(why)
def sha(p):
    need(p.is_file() and p==p.resolve(),'missing/redirected file: '+str(p))
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def obj(p):return json.loads(p.read_bytes())
def check_release(fresh):
    need(sha(PACK/'release.json')==RELEASE,'release digest differs')
    m=obj(PACK/'release.json');nrt='native/'+CID+'/'
    shared={'runner.py','mixed_bridge_v2.py','bundle_integrity.py','acceptance.py','checks/'+CID+'.py','docs/'+CID+'.md'}
    rows={n:v for n,v in m['files'].items() if n.startswith(nrt) or n in shared}
    for n,v in rows.items():need(sha(PACK/n)==v,'immutable source differs: '+n)
    for parent in (RT,PACK):
        for p in parent.glob('*.py'):need(p.relative_to(PACK).as_posix() in rows,'unregistered top level module: '+p.name)
    for group in ('engine','scoring'):
        for p in (RT/group).rglob('*.py'):need(p.relative_to(PACK).as_posix() in rows,'unregistered executable: '+p.name)
    sys.dont_write_bytecode=True
    sys.path[:0]=[str(RT),str(PACK)]
    import run_case
    from engine.registry import verify_adapter,registration
    from engine.world import World
    need(Path(run_case.__file__).resolve()==RT/'run_case.py' and run_case.resolve_case(CID)==CASE,'wrong registered runtime')
    verify_adapter(registration('CA-PILOT-'+CID))
    w=World(CASE/'world')
    need(w.manifest.get('case_id')=='CA-PILOT-'+CID,'wrong native world')
    fp,files=run_case.content_fingerprint(CASE,'codex_cli')
    need(fp==FP,'environment/input fingerprint differs')
    if not fresh or (CASE/'freeze.json').exists():
        fr=obj(CASE/'freeze.json');need(fr.get('mock') is False and fr.get('transport')=='codex_cli' and fr.get('files')==files and fr.get('content_fingerprint')==fp,'saved freeze differs')
    return tuple(rows)+('release.json',)
def prepare(request):
    selected=check_release(False)
    dest=Path(os.path.abspath(request));need(dest==dest.resolve() and dest!=ROOT and ROOT not in dest.parents and dest not in ROOT.parents and not os.path.lexists(dest),'choose a new directory outside this delivery')
    dest.mkdir(mode=0o700,parents=True,exist_ok=False)
    for k in selected:
        new=dest/'pack'/k;new.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(PACK/k,new)
    shutil.copyfile(Path(__file__),dest/'case_native.py')
    (dest/'FRESH_WORKSPACE.json').write_text(json.dumps(dict(case=CID,release=RELEASE,directory=str(dest)))+'\n',encoding='utf8')
    print('New isolated native experiment (inputs only; no model calls): '+str(dest))
def live():
    marker=ROOT/'FRESH_WORKSPACE.json'
    need(marker.is_file() and not (ROOT/'delivery-manifest.json').exists() and marker==marker.resolve() and obj(marker)==dict(case=CID,release=RELEASE,directory=str(ROOT)),'use prepare first, then run only from the new workspace')
    check_release(True)
    import runner as owner
    need(Path(owner.__file__).resolve()==PACK/'runner.py' and owner.CASES.get(CID)==LABEL,'wrong worker')
    # Historical verification covers other cases' private datasets. Bind ALL code/data
    # actually used by this one worker to the unchanged release before each execution.
    owner.verify=lambda:check_release(True)
    (PACK/'supervisor').mkdir(exist_ok=True)
    with owner.lock_manager():
        owner.cred()
        rc=owner.work(CID,'codex_cli')
        if rc:return rc
        singles=[];means=[]
        for n in owner.FORMALS:
            a=obj(PACK/'results/audit'/CID/(n+'.json'));need(a.get('case_id')=='CA-PILOT-'+CID and a.get('run')==n and a.get('eligible_as_formal') is True and a.get('status')=='completed' and set(a['scores'])==set(owner.GRADERS),'unverified formal trial')
            for g,x in a['scores'].items():
                p,m=x['points'],x['possible'];need(x['status']=='completed' and type(p) is type(m) is int and 0<=p<=m and m>0,'incomplete formal score')
                singles.append(dict(case=CID,run=n,lawyer=n.split('_')[0],grader=g,points=p,possible=m,percent=x['percent'],status='completed'))
        for l in owner.GRADERS:
            for g in owner.GRADERS:
                pts=[Fraction(x['points']*100,x['possible']) for x in singles if x['grader']==g and x['lawyer']==l];need(len(pts)==2,'missing replicate')
                means.append(dict(case=CID,lawyer=l,grader=g,mean_percent=round(float(sum(pts)/2),6),status='completed'))
        owner.save(PACK/'results/single_case_result.json',dict(case=CID,singles=singles,means=means))
    return 0
def main():
    ap=argparse.ArgumentParser('case_native.py');sub=ap.add_subparsers(dest='task')
    sub.add_parser('verify');p=sub.add_parser('prepare');p.add_argument('destination')
    p=sub.add_parser('run');p.add_argument('--allow-paid',action='store_true');a=ap.parse_args()
    if a.task in (None,'verify'):
        inv=check_release((ROOT/'FRESH_WORKSPACE.json').is_file());print(json.dumps(dict(case=CID,release=RELEASE,content_fingerprint=FP,selected_files=len(inv),native_world_loaded=True,provider_calls=0)));return 0
    if a.task=='prepare':prepare(a.destination);return 0
    if not a.allow_paid:ap.error('paid execution requires run --allow-paid in an explicitly prepared new workspace')
    return live()
if __name__=='__main__':
    try:raise SystemExit(main())
    except (ValueError,OSError,KeyError,RuntimeError,ImportError) as e:raise SystemExit(str(e))
