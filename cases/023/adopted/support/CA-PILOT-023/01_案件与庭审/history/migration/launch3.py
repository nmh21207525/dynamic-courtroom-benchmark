import argparse,contextlib,fcntl,json,os,shutil,subprocess,sys,tempfile
from pathlib import Path
from derive3 import derive,verify
from migrate3 import migrate

NAMES={'022':'022_Riccardi','023':'023_Sutton_Jackson','024':'024_Andersen'}
REASONS={'022':'Use admitted facts and a separate source-grounded special finding.',
         '023':'Return the complete qualification/continuation group or no answer.',
         '024':'Object to an actual opposing target on its public represented charge or matter and ground.'}
SRC='fixed3_021_024_v2'; DST='fixed3_022_024_recovery_r1'
PAYLOAD=Path(__file__).absolute().with_name('payload')
def check(ok,why):
    if not ok:raise ValueError(why)
def read(p):return json.loads(p.read_bytes())
def save(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',dir=p.parent,delete=False,encoding='utf8') as f:
        json.dump(x,f,indent=2,ensure_ascii=False);f.flush();os.fsync(f.fileno())
    os.replace(f.name,p)
@contextlib.contextmanager
def lock(path,write=False):
    check(path.resolve()==path,'路径被重定向：'+str(path))
    with path.open('a+' if write else 'rb') as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('任务或安装进程仍在使用：'+str(path)) from None
        yield
@contextlib.contextmanager
def old_paused(src,cid):
    with lock(src/'supervisor'/(cid+'.worker.lock')), lock(src/'runtime'/NAMES[cid]/'.run.lock'):
        st=read(src/'supervisor'/(cid+'.json'))
        check(st.get('state')=='paused' and st.get('during')=='calibrating'
              and REASONS[cid] in str(st.get('reason','')),'原案当前不在指定暂停点：'+cid)
        yield

def publish(inbox,case,marker):
    meta=read(inbox/'receipt.json')
    for n in meta['outputs']:
        check('/' not in n and n not in ('.','..',''),'非法目录名')
        a=inbox/'outputs'/n;b=case/n
        check(a.exists()!=b.exists(),'迁移输出冲突，已保留双方记录：'+n)
        if a.exists():a.rename(b)
    save(marker,meta['verification'])
    shutil.rmtree(inbox)

def one(src,dest,cid):
    marker=dest/'migrations'/(cid+'.json');case=dest/'runtime'/NAMES[cid]
    if marker.is_file():return
    inbox=dest/('.verified-import-'+cid)
    with old_paused(src,cid):
        print('[离线核对中]',cid,'正在重建已完成的步骤并核对事件链和律师文书；不调用模型。',flush=True)
        if inbox.exists():publish(inbox,case,marker);return
        with tempfile.TemporaryDirectory(prefix='.offline-'+cid+'-',dir=dest.parent) as td:
            base=Path(td); alt=base/'pack'
            derive(src,alt,PAYLOAD)
            ac=alt/'runtime'/NAMES[cid]
            before={f.name for f in ac.iterdir()}
            proof=migrate(src,alt,cid)
            verify(alt) # confirms that scratch replay changed no immutable input
            extra=sorted(f.name for f in ac.iterdir() if f.name not in before)
            check('runs' in extra,'迁移未生成案件运行记录')
            check(not any((case/n).exists() for n in extra),'目标已有未经本入口登记的结果；未覆盖')
            prepared=base/'verified';(prepared/'outputs').mkdir(parents=True)
            for n in extra:(ac/n).rename(prepared/'outputs'/n)
            save(prepared/'receipt.json',{'outputs':extra,'verification':proof})
            prepared.rename(inbox)
            publish(inbox,case,marker)
def main():
    parser=argparse.ArgumentParser(description='022–024 校准修复与并行续跑；准备/查询均不调用模型。')
    parser.add_argument('action',choices=('prepare','run','status','stop','results'),nargs='?',default='prepare')
    parser.add_argument('--root',type=Path,default=Path('/srv/example-user/court_multiround_v1'))
    parser.add_argument('--case',choices=('all',*NAMES),default='all')
    parser.add_argument('--jobs',type=int,choices=(1,2,3),default=3)
    args=parser.parse_args();root=args.root.resolve();packs=root/'casepacks';src=packs/SRC;dest=packs/DST
    check(packs.resolve()==packs and src.resolve()==src and dest.resolve()==dest,'案件目录不应是软链接')
    todo=list(NAMES) if args.case=='all' else [args.case]
    if args.action in ('prepare','run'):
        with lock(packs/('.'+DST+'.install.lock'),True):
            if not dest.exists():
                with tempfile.TemporaryDirectory(prefix='.revision-install-',dir=packs) as td:
                    alt=Path(td)/'pack';derive(src,alt,PAYLOAD);verify(alt);alt.rename(dest)
            verify(dest)
            managerlock=dest/'supervisor/.manager.lock'
            if managerlock.is_file():
                with lock(managerlock):pass
            for c in todo:
                try:
                    one(src,dest,c)
                    print('[断点就绪]',c,flush=True)
                except (Exception,KeyboardInterrupt) as e:
                    if isinstance(e,KeyboardInterrupt):raise
                    msg=str(e)
                    for v in ('PACKY_API_KEY','ARK_API_KEY'):
                        k=os.getenv(v)
                        if k:msg=msg.replace(k,'[REDACTED]')
                    save(dest/'migration_errors'/(c+'.json'),{'case':c,'error':msg[-1200:]})
                    print('[未启动]',c,msg[-700:],flush=True)
            ready=[c for c in todo if (dest/'migrations'/(c+'.json')).is_file()]
            if args.action=='prepare':return 0 if len(ready)==len(todo) else 2
            eligible=[]
            for c in ready:
                try:
                    with old_paused(src,c):eligible.append(c)
                except (ValueError,RuntimeError,OSError) as e:print('[未启动]',c,str(e),flush=True)
            check(eligible,'没有核对通过且旧进程已退出的案件；未调用模型。')
            if len(eligible)!=len(todo):print('[部分续跑] 仅启动：',','.join(eligible),'；其他题见 migration_errors。',flush=True)
            todo=eligible
    else:
        check(dest.exists(),'尚未准备修订目录：'+str(dest))
        verify(dest)
    if args.action=='status':
        oldstate=src/'supervisor/021.json'
        if oldstate.is_file():
            s=read(oldstate);f=src/'supervisor/021.worker.lock'
            alive=False
            if f.is_file():
                try:
                    with lock(f):pass
                except RuntimeError:alive=True
            print('[021 原版]', 'worker_active='+str(alive),s.get('state'),s.get('run'),flush=True)
    if args.action=='run':
        cli=Path('/srv/example-user/legal_agent_codex_030/legal_court_agent/.tools/codex')
        if not os.getenv('CODEX_EXECUTABLE') and not shutil.which('codex') and os.access(cli,os.X_OK):os.environ['CODEX_EXECUTABLE']=str(cli)
    print('[修订目录]',dest,flush=True)
    return subprocess.call([sys.executable,'-B','-u',str(dest/'run_fixed3.py'),args.action,'--selected',*todo,'--jobs',str(min(args.jobs,len(todo))),'--transport','codex_cli'],cwd=dest)
if __name__=='__main__':
    try:sys.exit(main())
    except (RuntimeError,ValueError,OSError,subprocess.CalledProcessError) as ex:sys.exit('未执行：'+str(ex))
