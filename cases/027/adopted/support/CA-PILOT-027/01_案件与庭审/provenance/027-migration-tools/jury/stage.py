"""Stage a registered case revision in its own native tree; never edit an active case."""
from pathlib import Path
import argparse,contextlib,fcntl,hashlib,json,os,shutil,subprocess,sys,tempfile
SRC='four_cases_027_028_032_033_v1'; R2='027_preclusion_r2'
BASE='ccb3eb7ae13316f93cdddf318153dc6c564eecc81ccd532c3930ea3261f24729'
FIX027='1317677ec264ba5795525dd0029d18ce99eb9004232994696a01a3d953a92ff6'
FOLDERS={'027':'027_Chiu','032':'032_Matthews'}
REVS={'027':'027_jury_r3','032':'032_jury_r2'}
GUARDS={'027':'Address the required positive findings separately.','032':'Positive findings require cited admitted truth or authorized qualified-opinion sources, never basis-only or arguments.'}
HERE=Path(__file__).resolve().parent
def require(test,why):
    if not test:raise ValueError(why)
def read(p):return json.loads(p.read_bytes())
def put(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def chk(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def plain(p):
    require(p.is_file() and p.resolve()==p,'缺少原件或路径已重定向：'+str(p))
    return p
def verify(pack,pin):
    m=plain(pack/'release.json');require(chk(m)==pin,'发行版本不匹配：'+str(m))
    idx=read(m);b=plain(pack/'bundle_integrity.py');require(chk(b)==idx['files']['bundle_integrity.py'],'校验器版本不符')
    subprocess.run([sys.executable,'-I','-B','-c','import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from bundle_integrity import verify;verify(Path(sys.argv[1]))',str(pack)],cwd=pack,check=True)
    return idx
def update_code(src,d,c):
    idx=read(src/'release.json');orig=chk(src/'release.json')
    require(orig==BASE or (c=='027' and orig==FIX027),'未识别的父版本')
    d.mkdir(exist_ok=True)
    for rel,h in idx['files'].items():
        a=plain(src/rel);b=d/rel
        require(a.is_relative_to(src) and b.is_relative_to(d) and not Path(rel).is_absolute(),'非法发行路径')
        b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(a,b);require(chk(b)==h,'复制期间文件发生变化：'+rel)
    n='native/'+c+'/'; rt=d/n;adapter='engine/case'+c+'/jury_repair.py'
    a=rt/adapter;require(not a.exists(),'父版本已经含另一个修订');shutil.copyfile(HERE/('r'+c+'.py'),a)
    entry=rt/'run_case.py';b=entry.read_bytes()
    marker=b'from engine.ledger import Ledger';require(b.count(marker)==1,'未识别的运行入口')
    eol=b'\r\n' if b'\r\n' in b else b'\n'
    entry.write_bytes(b.replace(marker,eol.join([marker,('from engine.case'+c+' import jury_repair as _jury_revision').encode(),('_jury_revision.install(ROOT, '+repr(c)+')').encode()])))
    reg=read(rt/'registry.json');reg['cases']['CA-PILOT-'+c]['adapter_code_sha256'][adapter]=chk(a);put(rt/'registry.json',reg)
    pm=read(rt/'package_manifest.json')
    for rel in (adapter,'registry.json','run_case.py'):pm['files'][rel]=chk(rt/rel)
    put(rt/'package_manifest.json',pm)
    entry=d/'runner.py';s=entry.read_text()
    if orig==BASE:
        text="CASES={'027':'027_Chiu','028':'028_Bannon','032':'032_Matthews','033':'CA-PILOT-033'}"
        repl=[(text,'CASES='+repr({c:FOLDERS[c]})),("n==32 and m==16","n==8 and m==4"),("target_singles=32","target_singles=8"),("target_means=16","target_means=4"),('四轮原生庭审 027/028/032/033','四轮原生庭审 '+c),('027、028、032、033：',c+'：'),("str(n)+'/32；","str(n)+'/8；"),("str(m)+'/16。","str(m)+'/4。")]
        for k,v in repl:
            require(s.count(k)==1,'单案启动器无法绑定到父版本：'+k);s=s.replace(k,v)
        entry.write_text(s,encoding='utf8')
    for rel in ('runner.py',n+adapter,n+'run_case.py',n+'registry.json',n+'package_manifest.json'):idx['files'][rel]=chk(d/rel)
    idx['revision']={'id':REVS[c],'parent_release_sha256':orig,'worker_cases':[c],'semantics':'same-juror correction of rejected uncommitted ballot; native legal checks and scoring retained'}
    put(d/'release.json',idx)
    return chk(d/'release.json')
@contextlib.contextmanager
def lock(p,create=False):
    if not create:plain(p)
    require(p.resolve()==p,'锁路径不可重定向')
    with p.open('a+' if create else 'rb') as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('该任务仍持有锁：'+str(p))
        yield
@contextlib.contextmanager
def parked(src,c,reason):
    f=FOLDERS[c];sup=src/'supervisor';case=src/'native'/c/f
    with contextlib.ExitStack() as guard:
        for p in (sup/(c+'.worker.lock'),case/'.run.lock'):guard.enter_context(lock(p))
        s=read(sup/(c+'.json'))
        require(s.get('state')=='paused' and s.get('during')=='calibrating' and reason in str(s.get('reason','')),'当前并非本修复针对的校准暂停点：'+c)
        # Other cases on this manager may continue. A new queue including us may not.
        m=(sup/'manager.json')
        if m.exists():
            doc=read(m)
            require(doc.get('state')!='active' or c not in doc.get('cases',[]) or str(s.get('time',''))>=str(doc.get('started','~')),'旧管理器仍在排队准备启动该案')
        yield
def select(h,c):
    p=h/'court_multiround_v1/casepacks';orig=p/SRC
    parent=p/R2 if c=='027' and (p/R2).exists() else orig
    return p,orig,parent,p/REVS[c]
def main(action,home,c):
    home=Path(home).resolve();packs,orig,parent,dest=select(home,c)
    oldpin=FIX027 if parent.name==R2 else BASE;newpin=read(HERE/'pins.json')[c][oldpin]
    require(all(p.resolve()==p for p in (packs,orig,parent,dest)),'案件安装路径不可重定向')
    with lock(packs/('.'+REVS[c]+'.install.lock'),True),contextlib.ExitStack() as ctx:
        if action in ('prepare','run-native'):
            ctx.enter_context(parked(parent,c,GUARDS[c]))
            if parent!=orig:ctx.enter_context(parked(orig,c,'A preclusion response supplies no unrelated source/route limit.'))
        if not dest.exists():
            require(action=='prepare','应先完成离线迁移');verify(parent,oldpin)
            if parent!=orig:require((parent/'migration_027.json').is_file(),'缺少 027 前次迁移凭据')
            from migration_new import migrate
            with tempfile.TemporaryDirectory(prefix='.'+REVS[c]+'-',dir=packs) as t:
                tmp=Path(t)/'stage';require(update_code(parent,tmp,c)==newpin,'新版本摘要与发行包不符');verify(tmp,newpin)
                print('[离线重放]',c,'正在核对原校准事件、用量、证据和被拒绝的陪审回复；不调用供应商。',flush=True)
                receipt=migrate(parent,tmp,c);require(isinstance(receipt,dict),'迁移凭据缺失')
                require(receipt.get('old_fingerprint') and receipt.get('new_fingerprint') and receipt['old_fingerprint']!=receipt['new_fingerprint'] and receipt.get('provider_calls')==0,'修订指纹或离线凭据无效')
                case=tmp/'native'/c/FOLDERS[c]
                require((case/'runs').is_dir(),'未保留校准轨迹')
                verify(tmp,newpin);put(tmp/'jury_migration.json',dict(receipt,case=c,parent_release=oldpin,new_release=newpin,source=str(parent)))
                # One continuous append-only case log. State, event journals, grades stay version-separated.
                logs=tmp/'logs';logs.mkdir(exist_ok=True);source_log=plain(parent/'logs'/(c+'.log'));os.link(source_log,logs/(c+'.log'))
                tmp.rename(dest)
                with source_log.open('a',encoding='utf8') as f:f.write('\n[修订接续] '+c+' 后续陪审修订日志续写于此；修订目录 '+str(dest)+'\n')
        verify(dest,newpin);rec=read(plain(dest/'jury_migration.json'))
        require((rec.get('case'),rec.get('parent_release'),rec.get('new_release'),rec.get('provider_calls'))==(c,oldpin,newpin,0),'修订迁移凭据不一致')
        if action=='prepare':
            print('[离线断点就绪]',c,dest,flush=True);return 0
        cmd='run' if action=='run-native' else 'results'
        print('[新版本]',c,'日志：',dest/'logs'/(c+'.log'),flush=True)
        return subprocess.call([sys.executable,'-B','-u',str(dest/'runner.py'),cmd,'--case',c,'--jobs','1','--transport','codex_cli'],cwd=dest)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=('prepare','run-native','results-native'));p.add_argument('--home',type=Path,default=Path.home());p.add_argument('--case',required=True,choices=('027','032'))
    x=p.parse_args()
    try:sys.exit(main(x.action,x.home,x.case))
    except Exception as e:sys.exit(str(e) or type(e).__name__)
