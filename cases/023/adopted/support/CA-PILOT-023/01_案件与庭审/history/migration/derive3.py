"""Build the 022–024 repair runtime from the exact published baseline. No model/network access."""
from pathlib import Path
import hashlib
import json
import shutil

TARGETS = ('022', '023', '024')
BASE_RELEASE = 'dca7433d2f8b92df39c67ca1c360a9708998f3eb655935bd85dc2267525cd9d8'
DERIVED_RELEASE = 'ff4c7bc33731e8cbe0b212a3f246410fc3e0b4fd0b45483710be47bc2f23fb39'
MANIFEST = 'fixed3_release.json'

def h(data): return hashlib.sha256(data).hexdigest()
def filehash(path):
    obj=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1<<20),b''): obj.update(b)
    return obj.hexdigest()
def req(v,msg):
    if not v: raise ValueError('022–024 安装核对：'+str(msg))

def _j(p):return json.loads(p.read_bytes())
def _dump(p,obj):p.write_bytes((json.dumps(obj,sort_keys=True,ensure_ascii=False,indent=2)+'\n').encode('utf-8'))
def _inspect(pack,which):
    pack=Path(pack).absolute()
    req(pack==pack.resolve(),'目录被重定向：'+str(pack))
    mp=pack/MANIFEST
    req(mp.resolve()==mp and mp.is_file(),'缺少发行清单或清单被重定向')
    req(len(which)==64 and filehash(mp)==which,'发行清单哈希与对应版本不一致：'+str(mp))
    m=_j(mp)
    req(m.get('schema')=='strict-three-session-v2-release-1' and len(m['files'])>0,'发行清单格式错误')
    for rel,v in m['files'].items():
        f=pack/rel
        req(f.is_relative_to(pack) and f==f.resolve() and f.is_file() and filehash(f)==v,'非预期的代码或数据：'+rel)
    for dirname in ('runtime/engine','runtime/scoring'):
        for f in (pack/dirname).rglob('*.py'):
            req(f.relative_to(pack).as_posix() in m['files'],'出现未登记的代码：'+str(f))
    return m

def verify(pack):
    """Verify only the *new* immutable runtime. Mutable runs/logs are never sources of trust."""
    return _inspect(pack,DERIVED_RELEASE)

def verify_original(pack):
    return _inspect(pack,BASE_RELEASE)

def _runner(s):
    edits=[
        ("Strict fixed-three, four-case supervisor.","Strict fixed-three, 022–024 recovery supervisor."),
        ("CASES={'021':'021_Nelson','022':'022_Riccardi'","CASES={'022':'022_Riccardi'"),
        ("if n==32 and m==16 else","if n==24 and m==12 else"),
        ("target_singles=32,verified_means=m,target_means=16","target_singles=24,verified_means=m,target_means=12"),
        ("<title>固定三轮 021–024","<title>固定三轮 022–024"),("<h1>021–024：","<h1>022–024："),
        ("+str(n)+'/32；","+str(n)+'/24；"),("+str(m)+'/16。","+str(m)+'/12。"),
        ("p.add_argument('--jobs',type=int,choices=range(1,5),default=4)","p.add_argument('--jobs',type=int,choices=range(1,4),default=3)\n    p.add_argument('--selected',nargs='+',choices=tuple(CASES))"),
        ("a=p.parse_args(args);cases=list(CASES) if a.case=='all' else [a.case]",
         """a=p.parse_args(args)
    if a.selected is not None and (a.case!='all' or len(set(a.selected))!=len(a.selected) or a.command=='_worker'):
        p.error('--selected requires distinct cases and cannot be combined with a single --case or _worker')
    cases=list(a.selected) if a.selected else (list(CASES) if a.case=='all' else [a.case])"""),
        ("'--case',a.case,'--jobs',str(a.jobs),'--transport',a.transport],","'--selected',*cases,'--jobs',str(a.jobs),'--transport',a.transport],"),
        ("if a.command=='status':print(json.dumps(get_status(),ensure_ascii=False,indent=2));return 0",
         """if a.command=='status':
        snap=get_status()
        for key in ('cases','workers_active'):snap[key]={c:snap[key][c] for c in cases}
        print(json.dumps(snap,ensure_ascii=False,indent=2));return 0""")
    ]
    for a,b in edits:
        req(s.count(a)==1,'不识别的主管入口：'+a[:70]);s=s.replace(a,b)
    return s

def _build(oldpack,newpack,payload_path):
    old=Path(oldpack).absolute(); new=Path(newpack).absolute(); payload=Path(payload_path).absolute()
    req(old.resolve()==old and new.resolve()==new and payload.resolve()==payload and new!=old and old not in new.parents and new not in old.parents,'旧包、新包、补丁路径不合法')
    req(not new.exists() or (new.is_dir() and not any(new.iterdir())),'新目录必须为空，拒绝覆盖')
    req(not payload.is_relative_to(new),'补丁不能放在新工程内')
    m=verify_original(old)
    new.mkdir(parents=True,exist_ok=True)
    for rel,expected in m['files'].items():
        src=old/rel;dst=new/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(src,dst)
        req(filehash(dst)==expected,'复制期间发行输入发生变化：'+rel)
    root=new/'runtime';reg=_j(root/'registry.json');sm=_j(root/'shared_runtime_manifest.json');modified={}
    for cid in TARGETS:
        case=reg['cases']['CA-PILOT-'+cid];base=payload/cid/'engine';files=sorted(base.rglob('*.py'))
        req(files,'缺少修复程序 '+cid)
        for file in files:
            rel=file.relative_to(payload/cid).as_posix()
            req(file==file.resolve() and file.is_file() and rel.startswith('engine/case'+cid+'/')
                and rel in case['adapter_code_sha256'] and 'runtime/'+rel in m['files'],'未登记的补丁 '+rel)
            data=file.read_bytes();sha=h(data);orig=m['files']['runtime/'+rel]
            req(orig==case['adapter_code_sha256'][rel] and sha!=orig,'补丁源文件或版本不符 '+rel)
            (root/rel).write_bytes(data);case['adapter_code_sha256'][rel]=sha
            if rel in sm['core_files']:sm['core_files'][rel]=sha
            modified['runtime/'+rel]=sha
    _dump(root/'registry.json',reg);modified['runtime/registry.json']=filehash(root/'registry.json')
    if sm!=_j(root/'shared_runtime_manifest.json'):
        _dump(root/'shared_runtime_manifest.json',sm)
        modified['runtime/shared_runtime_manifest.json']=filehash(root/'shared_runtime_manifest.json')
    rp=new/'run_fixed3.py';rp.write_bytes(_runner(rp.read_text(encoding='utf8')).encode('utf8'))
    modified['run_fixed3.py']=filehash(rp)
    # Case-level checksums enumerate original legal documents and corpus only, unchanged.
    m['files'].update(modified)
    m['copy_from_v1']={k:v for k,v in m['copy_from_v1'].items() if k not in modified}
    m['repair_revision']={'id':'fixed3-022-024-calibration-repair-r1','parent_manifest_sha256':BASE_RELEASE,
                          'active_cases':list(TARGETS),'changes':modified}
    _dump(new/MANIFEST,m)
    return m

def derive(oldpack,newpack,payload_path):
    """Build into a fresh staging location, then check against the packaged revision fingerprint."""
    _build(oldpack,newpack,payload_path)
    return verify(newpack)
