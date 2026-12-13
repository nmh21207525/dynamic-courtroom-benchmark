"""Targeted 027 court adapter revision. Linux/Python >=3.9; no third-party dependencies."""
from pathlib import Path
import argparse, contextlib, fcntl, hashlib, json, os, shutil, subprocess, sys, tempfile
from migration import migrate

SRC='four_cases_027_028_032_033_v1'
DST='027_preclusion_r2'
ORIG='ccb3eb7ae13316f93cdddf318153dc6c564eecc81ccd532c3930ea3261f24729'
NEW='1317677ec264ba5795525dd0029d18ce99eb9004232994696a01a3d953a92ff6'
REL='engine/case027/live_trial.py'
ISSUE='A preclusion response supplies no unrelated source/route limit.'
def h(b): return hashlib.sha256(b).hexdigest()
def digest(p): return h(p.read_bytes())
def load(p): return json.loads(p.read_bytes())
def put(p,d): p.write_bytes((json.dumps(d,ensure_ascii=False,indent=2)+'\n').encode())
def check(ok,msg):
    if not ok: raise ValueError(msg)
def textedit(path, edits):
    b=path.read_bytes(); cr=b'\r\n' in b
    s=b.decode().replace('\r\n','\n')
    for a,v in edits:
        check(s.count(a)==1,'未识别的源代码：'+str(path)+' / '+a[:50]);s=s.replace(a,v)
    path.write_bytes((s.replace('\n','\r\n') if cr else s).encode())
def original_or_new(pack,expected):
    m=pack/'release.json'
    check(m.resolve()==m and m.is_file() and digest(m)==expected,'发行包版本不匹配：'+str(m))
    # Verify integrity checker before importing it. Other case outputs are not read.
    idx=load(m)
    q=pack/'bundle_integrity.py'
    check(q.resolve()==q and digest(q)==idx['files']['bundle_integrity.py'],'校验器不匹配')
    subprocess.run([sys.executable,'-B','-c','from pathlib import Path;from bundle_integrity import verify;verify(Path.cwd())'],cwd=pack,check=True)
    return idx
def clone_code(old,d,idx):
    for rel,expected in idx['files'].items():
        p=old/rel; out=d/rel
        check(p.resolve()==p and p.is_relative_to(old) and not Path(rel).is_absolute(),'非预期发行路径')
        out.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(p,out); check(digest(out)==expected,'复制时文件改变：'+rel)
    rt=d/'native/027'
    a="            elif action=='rule_evidence':"
    b="""                if m['target']=='preclusion':
                    context['notice']=('Decide only the actual prior-issue preclusion motion. Respect the binding prior order and retained matters. '
                        'Explain the decision on that motion. The cited documents can support your reasoning; this motion does not authorize '
                        'a separate document-use ruling or withholding a liability route. Do not order those effects in your reasons.')
                    schema=obj(decision=choice(['grant','grant_limited','deny']),reason=STRING)
""" + a
    c="                source_limits=reply.pop('source_limits');routes=reply.pop('withheld_routes');m=c.s['motions'][target]"
    e="""                m=c.s['motions'][target]
                if m['target']=='preclusion':
                    require(set(reply)=={'decision','reason'},'Unexpected fields on preclusion motion.')
                    source_limits=[];routes=[]
                else:
                    source_limits=reply.pop('source_limits');routes=reply.pop('withheld_routes')"""
    textedit(rt/REL,[(a,b),(c,e)])
    reg=load(rt/'registry.json');reg['cases']['CA-PILOT-027']['adapter_code_sha256'][REL]=digest(rt/REL);put(rt/'registry.json',reg)
    pm=load(rt/'package_manifest.json')
    for item in (REL,'registry.json'): pm['files'][item]=digest(rt/item)
    put(rt/'package_manifest.json',pm)
    # Only the supervisor's case selection and report labels/counts are different.
    textedit(d/'runner.py',[
        ("CASES={'027':'027_Chiu','028':'028_Bannon','032':'032_Matthews','033':'CA-PILOT-033'}","CASES={'027':'027_Chiu'}"),
        ("n==32 and m==16","n==8 and m==4"),("target_singles=32","target_singles=8"),("target_means=16","target_means=4"),
        ('四轮原生庭审 027/028/032/033','四轮原生庭审 027'),('027、028、032、033：','027：'),("str(n)+'/32；","str(n)+'/8；"),("str(m)+'/16。","str(m)+'/4。")])
    idx=dict(idx,files=dict(idx['files']),revision={'id':'027-preclusion-motion-r2','parent_release_sha256':ORIG,'worker_cases':['027']})
    for rel in (f'native/027/{REL}','native/027/registry.json','native/027/package_manifest.json','runner.py'):
        idx['files'][rel]=digest(d/rel)
    put(d/'release.json',idx)
@contextlib.contextmanager
def parked(old):
    from contextlib import ExitStack
    with ExitStack() as s:
        state=load(old/'supervisor/027.json')
        check(state.get('state')=='paused' and state.get('during')=='calibrating' and ISSUE in str(state.get('reason','')),
              '旧版027已不在已知暂停点，请核对状态。')
        for path in (old/'supervisor/027.worker.lock',old/'native/027/027_Chiu/.run.lock'):
            fp=s.enter_context(path.open('rb'))
            try:fcntl.flock(fp,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError('旧版027仍在运行；未创建重复任务。') from None
        yield
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=('prepare','run','status','stop','results'),nargs='?',default='prepare')
    ap.add_argument('--root',type=Path,default=Path('/srv/example-user/court_multiround_v1'))
    args=ap.parse_args(); packs=args.root.resolve()/'casepacks'
    src=packs/SRC; dest=packs/DST
    check(packs.resolve()==packs and dest.resolve()==dest,'安装路径是重定向目录')
    if not dest.exists():
        check(args.action in ('prepare','run'),'尚未安装修订版 027')
        idx=original_or_new(src,ORIG)
        with parked(src), tempfile.TemporaryDirectory(prefix='.build-027-',dir=packs) as temp:
            d=Path(temp)/DST;d.mkdir()
            clone_code(src,d,idx)
            original_or_new(d,NEW)
            audit=migrate(src,d)
            from zipfile import ZipFile
            proof=Path(temp)/'offline_replay.py'
            with ZipFile(Path(sys.argv[0]).resolve()) as archive:proof.write_bytes(archive.read('proof.py'))
            test=subprocess.run([sys.executable,'-I','-B',str(proof),str(d/'native/027'),str(src/'native/027/027_Chiu')],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            if test.returncode:
                raise ValueError('离线重放未通过，未开庭。'+test.stderr[-900:])
            audit['offline_replay']=json.loads(test.stdout.splitlines()[-1].removeprefix('PROOF '))
            print('[离线通过] 原步骤状态一致，事件日志逐字节一致；下一条未缓存的请求是新版 step-2/2。',flush=True)
            put(d/'migration_027.json',audit)
            check(not dest.exists(),'修订目录已存在；再运行同一命令。')
            d.rename(dest)
        print('[已准备] 027 修订目录：',dest,flush=True)
    else:
        original_or_new(dest,NEW)
        check((dest/'migration_027.json').is_file(),'缺少迁移记录；未执行任何模型请求')
    if args.action=='prepare':
        print('[仅离线] 完成；未调用模型。', flush=True);return
    if args.action=='run':
        with parked(src):pass
        cli=Path('/srv/example-user/legal_agent_codex_030/legal_court_agent/.tools/codex')
        if not os.getenv('CODEX_EXECUTABLE') and not shutil.which('codex') and os.access(cli,os.X_OK):
            os.environ['CODEX_EXECUTABLE']=str(cli)
    argv=[sys.executable,'-B','-u',str(dest/'runner.py'),args.action,'--case','027','--jobs','1','--transport','codex_cli']
    os.execv(sys.executable,argv)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.CalledProcessError) as ex:sys.exit('027：'+str(ex))
