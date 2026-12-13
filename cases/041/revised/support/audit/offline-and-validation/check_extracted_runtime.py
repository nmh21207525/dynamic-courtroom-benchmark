"""Read-only score verification confined to one extracted installation + stdlib."""
import json,os,runpy,sys,sysconfig,tempfile,uuid
from pathlib import Path
RT=Path(sys.argv[1]).resolve();B=RT/'benchmark';BASE=RT.parent.resolve()
runs=sys.argv[2:] or ['gpt_revised_01','seed_revised_01']
assert set(runs)<={'gpt_revised_01','seed_revised_01'} and len(runs)==len(set(runs))
assert B.is_dir()
tmp=BASE/'strict-audit-temp';tmp.mkdir(exist_ok=True);tempfile.tempdir=str(tmp)
os.environ.update(COURT_RUNTIME_STATE=str(B/'runtime_state'),COURT_PROGRESS_PATH=str(B/'runtime_state/progress.json'),COURT_CASE_ID='041',TMPDIR=str(tmp))
for key in ('COURT_CREDENTIAL_FILE','PACKY_API_KEY','ARK_API_KEY','COURT_LAWYER_API_KEY'):os.environ.pop(key,None)
stdlib={Path(sysconfig.get_path(k)).resolve() for k in ('stdlib','platstdlib')}
devices={Path(p).resolve() for p in ('/dev/null','/dev/urandom','/etc/localtime')}
denied=[]
def allowed(path):
    p=Path(os.fsdecode(path)).resolve()
    return p==BASE or BASE in p.parents or p in devices or any(p==r or r in p.parents for r in stdlib)
def guard(event,args):
    if event.startswith('socket.') or event in ('subprocess.Popen','os.system','os.posix_spawn','os.exec','os.fork','os.symlink','os.link'):
        denied.append(event);raise PermissionError('Strict extracted audit denies network/process activity: '+event)
    if event in ('open','os.listdir','os.scandir','os.chdir','os.mkdir','os.remove','os.rmdir','os.rename','shutil.copyfile','shutil.rmtree'):
        paths=args[:2] if event in ('os.rename','shutil.copyfile') else args[:1]
        for p in paths:
            if isinstance(p,(str,bytes,os.PathLike)) and not allowed(p):
                denied.append(event+':'+os.fsdecode(p));raise PermissionError('Strict extracted audit denies outside path: '+os.fsdecode(p))
sys.addaudithook(guard)
reports=[]
for name in runs:
    dest=BASE/('strict-'+name+'-audit.json')
    sys.argv=[str(B/'revised_audit.py'),str(RT),'041',name,str(dest)]
    runpy.run_path(str(B/'revised_audit.py'),run_name='__main__')
    r=json.loads(dest.read_bytes());reports.append({'run':name,'freeze_version':r['freeze_version'],'binding_sha256':r['binding_sha256'],
        'termination':r['court_termination'],'round':r['actual_termination_round'],
        'scores':{g:{k:v[k] for k in ('points','possible')} for g,v in r['scores'].items()}})
assert not denied
result={'artifact_kind':'strict_extracted_read_only_verification','all_passed':True,'runtime':str(RT),
    'python_realpath':str(Path(sys.executable).resolve()),'python_version':sys.version.split()[0],
    'installation_plus_stdlib_only':True,'credentials_removed_from_environment':True,'model_calls':0,'network_attempts':0,
    'outside_installation_access_attempts':denied,'reports':reports}
(BASE/'strict-isolation-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False))
