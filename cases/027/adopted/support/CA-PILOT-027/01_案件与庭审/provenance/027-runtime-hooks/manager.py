"""Ten-case orchestration; native case-specific workers live in fresh processes."""
from __future__ import annotations
import datetime, fcntl, importlib, json, os, re, subprocess, sys, tempfile
from pathlib import Path
import credentials, courts, driver, jurybridge, pairbridge, verified

OLD={'021':'01M7WX71TCK7SGV9X2D8V6M51B','022':'01M7WXBSS3QFJ52CH8ADT1X4YV','023':'01M7WVKEDRW2HJNPQPR9F76B5W','024':'01M7WVJ2C5TER7317ZFEF9MJE1','025':'01M7WWMNQRFSD7QDBX7PZBS676','027':'01M7WVHV9E87MQ67N9M7XT2SMD','032':'01M7WVHTWYS7ZHN82TH1XPWY6F','033':'01M7WVNYHN7Q369N0EKEX0HTZB'}

def safe(x):
    s=str(x or '')
    for k in ('PACKY_API_KEY','ARK_API_KEY'):
        v=os.environ.get(k)
        if v:s=s.replace(v,'[redacted]')
    s=re.sub(r'(?i)(?:sk-|ark-)[a-z0-9_-]{8,}|Bearer\s+[^\s",}]+','[redacted]',s)
    if 'unexpected status ' in s.lower():s=s[s.lower().rfind('unexpected status '):]
    return ' '.join(s.split())[:340]
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
def atom(p,obj):
    p=Path(p)
    with tempfile.NamedTemporaryFile(dir=p.parent,mode='w',encoding='utf-8',delete=False) as f:
        name=f.name;json.dump(obj,f,ensure_ascii=False);f.write('\n')
    os.replace(name,p)
def opts(assets):
    d=Path(assets);return dict(ten_zip=d/'court_ten_resume_v2.zip',repair_zip=d/'repair_026_scores_v1.zip')
def recorded(c,s):
    why=str(s.get('reason') or '')
    ids=re.findall(r'(?i)request id:\s*([0-9A-Z-]+)',why)
    return (c in OLD and s.get('state')=='paused' and set(ids)=={OLD[c]} and 
        re.search(r'\b401\s+Unauthorized\b',why,re.I) is not None and credentials.barrier(why)=='provider_token_policy_disabled')
def legacy_lock(home,c):
    f=Path(home)/'court_length_recovery_v1'/c/'recovery.lock'
    if not f.exists():return False
    if f!=f.resolve():raise ValueError('unexpected recovery lock path')
    with f.open('rb') as h:
        try:fcntl.flock(h,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:return True
    return False
def court_decision(c,s):
    if s['manual_stop']:return 'held','案件有人工停止标记'
    if s['busy']:return 'busy','案件或原启动器持锁'
    if recorded(c,s):return 'ready','已定位到本案旧凭据错误断点'
    if c=='028' and s['state']=='paused' and s.get('during')=='preflight' and 'a case process is already running' in str(s.get('reason','')).lower():
        return 'ready','既有进程已结束；从锁冲突的断点继续'
    if s['state']=='pending_grades':return 'ready','只补原生未完成评分'
    if s['state'] in ('completed','audit_or_aggregation_pending'):return 'audit','仅核验原生结果'
    return 'held',safe(s.get('reason')) or '未匹配已核实的断点：'+str(s.get('state'))
def decide(home,c,raw):
    row={k:raw.get(k) for k in ('singles','means','state','active','log','run','during')}
    disp,reason='held','未识别原生状态'
    try:
        if driver.full(row) and row['active'] is False:disp,reason='audit','原生分数已齐'
        elif c in courts.CASES:
            s=courts.inspect(home,c)
            row.update(log=s['log'],expect=s['supervisor_hash'],state=s['state'],run=s.get('run'),during=s.get('during'))
            if c in courts.LONG and legacy_lock(home,c):disp,reason='busy','原输入修复进程已持锁，等它退出'
            elif c in courts.LONG and (s.get('busy') or s.get('manual_stop')):
                import lengthhandoff
                if lengthhandoff.inspect(home,c):disp,reason='handoff','相同超长输入重复请求；等待交接'
                else:disp,reason=court_decision(c,s)
            else:disp,reason=court_decision(c,s)
        elif c in jurybridge.CASES:
            s=jurybridge.inspect(home,c)
            row.update(log=s.get('log') or row.get('log'),state=s.get('native_state') or s['state'])
            disp={'ready':'ready','complete':'audit','audit_ready':'audit','wait':'busy','blocked':'held'}[s['state']]
            reason=s['reason']
        elif pairbridge.busy(home,c):disp,reason='busy','025/026 原生或独立补评进程持锁'
        elif raw.get('stop_requested'):disp,reason='held','案件有人工停止标记'
        elif c=='025':
            yes,reason=pairbridge.admission025(home);disp='ready' if yes else 'held'
        elif raw.get('state')=='pending_grades' and raw.get('probe_category')=='court_completed_scoring_incomplete':
            disp,reason='ready','四场正式庭审已结束，仅补缺失评分'
        elif raw.get('state') in ('audit_or_aggregation_pending','completed'):disp,reason='audit','核验原生和独立补评分'
        else:reason=safe(raw.get('reason')) or '026 断点不符合仅补评分的条件'
    except (KeyError,OSError,TypeError,ValueError,RuntimeError) as e:
        disp,reason='held','核对未通过：'+safe(e)
    row.update(disposition=disp,reason=safe(reason))
    return row

def nativeguard(rt,case):
    rt=Path(rt).resolve();case=Path(case).resolve()
    if case.parent!=rt:raise ValueError('native runtime mismatch')
    sys.path.insert(0,str(rt))
    mod=importlib.import_module('engine.llm')
    if Path(mod.__file__).resolve()!=rt/'engine/llm.py':raise ValueError('native transport came from another runtime')
    cls=mod.ResponsesBackend; oldreq=cls._request; oldcheck=mod.check_stop
    inhibit=Path(os.environ['COURT_BATCH_INHIBIT'])
    credentials.install_call_gate(mod,inhibit)
    authorized=cls._request
    class Stopped(mod.StopRequested):
        def __init__(self,code):
            mod.BackendError.__init__(self,code,'checkpoint retained; no further request')
    def before(casepath):
        oldcheck(casepath)
        if os.path.lexists(inhibit):raise Stopped('batch_hold')
    def request(self,body):
        try:return authorized(self,body)
        except Exception as e:
            # A confirmed deterministic transport-size rejection is never a transient timeout.
            info=str(e)+' '+str(getattr(e,'evidence',{}).get('stderr_tail','') if isinstance(getattr(e,'evidence',{}),dict) else '')
            if ('Input exceeds the maximum length of ' in info or '"input_error_code":"input_too_large"' in info):
                if hasattr(e,'code'):e.code='input_too_large_terminal'
                else:raise Stopped('input_too_large_terminal') from e
            raise
    cls._request=request;mod.check_stop=before
    def undo():
        cls._request=oldreq;mod.check_stop=oldcheck
    return undo

def case_main(home,epoch,assets,cid,mode,expect):
    home,epoch,assets=map(Path,(home,epoch,assets))
    if cid not in driver.IDS or mode not in ('audit','handoff','work'):raise ValueError('unsupported worker')
    os.environ['COURT_BATCH_INHIBIT']=str(epoch/'inhibit.json')
    if (epoch/'inhibit.json').exists() and mode!='audit':return 3
    if mode=='audit':
        for k in ('PACKY_API_KEY','ARK_API_KEY'):os.environ.pop(k,None)
    try:
        if mode=='handoff':
            import lengthhandoff
            rc=lengthhandoff.run(home,cid,nativeguard)
        elif cid in courts.CASES:
            if mode=='audit':
                r=courts.refresh(home,cid);rc={'completed':0,'pending':4,'deferred':75}[r['status']]
            else:
                if not expect or not re.fullmatch('[a-f0-9]{64}',expect):raise ValueError('no verified checkpoint fingerprint')
                s=courts.inspect(home,cid)
                if legacy_lock(home,cid) or s['busy'] or s.get('supervisor_hash')!=expect:return 75
                d,reason=court_decision(cid,s)
                if d!='ready':raise ValueError('native state changed: '+reason)
                rc=courts.work(home,cid,nativeguard,expected_state_hash=expect)
                if rc==1:rc=4
        elif cid in jurybridge.CASES:
            rc=jurybridge.audit(home,cid) if mode=='audit' else jurybridge.run(home,cid,nativeguard)
        elif mode=='audit':
            rc=0 if driver.full(verified.snapshot(home,audit026=True,**opts(assets))['cases'][cid]) else 4
        else:
            rc=pairbridge.run(home,cid,assets,stop=lambda:(epoch/'inhibit.json').exists())
        atom(epoch/(cid+'.result.json'),dict(rc=rc,mode=mode,time=now()))
        return int(rc)
    except (Exception,KeyboardInterrupt) as ex:
        why=safe(ex);print(f'[未完成] {cid}: {why}',flush=True)
        atom(epoch/(cid+'.result.json'),dict(rc=2,mode=mode,time=now(),reason=why))
        return 2

class Adapter:
    def __init__(self,h,e,z,a):self.home=h;self.epoch=e;self.zip=z;self.assets=a;self.rows={};self.last=None;self.children=set()
    def inventory(self):
        snap=verified.snapshot(self.home,audit026=True,**opts(self.assets))
        self.rows={c:decide(self.home,c,v) for c,v in snap['cases'].items()}
        return self.rows
    def guard(self):return (self.epoch/'inhibit.json').exists()
    def stopping(self):return (self.epoch/'stop.requested').exists()
    def publish(self,status,entry,rows):
        slim={c:{**v,**{'scheduler_state':entry[c]['state'],'detail':entry[c]['reason']}} for c,v in rows.items()}
        n=sum(r.get('singles') or 0 for r in rows.values());m=sum(r.get('means') or 0 for r in rows.values())
        diff=[(c,r['scheduler_state'],r.get('state'),r.get('run'),r.get('singles'),r.get('means'),r.get('detail') or r.get('reason')) for c,r in slim.items()]
        if self.last!=(status,diff):
            prior=dict((x[0],x) for x in self.last[1]) if self.last else {}
            print(f'[{now()}] {status}：已核验 {n}/80 单次，{m}/40 均值',flush=True)
            for x in diff:
                if x!=prior.get(x[0]):print(' ',x[0],x[1],x[2],x[3] or '',x[-1] or '',flush=True)
            self.last=(status,diff)
        atom(self.epoch/'state.json',dict(status=status,time=now(),singles=n,means=m,cases=slim))
    def launch(self,c,mode):
        ld=self.epoch/'logs';ld.mkdir(mode=0o700,exist_ok=True)
        env=os.environ.copy()
        if mode=='audit':
            for k in ('PACKY_API_KEY','ARK_API_KEY'):env.pop(k,None)
        with (ld/(c+'.log')).open('ab',buffering=0) as log:
            child=subprocess.Popen([sys.executable,'-IBu',str(self.zip),'_case','--home',str(self.home),'--epoch',str(self.epoch),'--case',c,'--mode',mode,'--expect',self.rows[c].get('expect') or '-'],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,env=env,close_fds=True)
            self.children.add(child);return child
    def poll(self,p):
        rc=p.poll()
        if rc is not None:self.children.discard(p)
        return rc
    def reason(self,c):
        try:
            d=json.loads((self.epoch/(c+'.result.json')).read_text())
            if d.get('reason'):return safe(d['reason'])
        except (ValueError,OSError):pass
        r=self.rows.get(c,{})
        return safe(r.get('reason'))+'；详见 '+str(r.get('log') or self.epoch/'logs'/(c+'.log'))
    def finalize(self):
        return verified.finalize(self.home,self.home/'court_ten_batch_v1/results',**opts(self.assets))

def execute(home,epoch,archive,assets,jobs):
    a=Adapter(*map(Path,(home,epoch,archive,assets)))
    os.environ['COURT_BATCH_INHIBIT']=str(a.epoch/'inhibit.json')
    print('[十案] 复用各案原有档案；每案仅在核验8个单次成绩和4个均值后记完成。',flush=True)
    try:
        rc=driver.drive(a,jobs=jobs,interval=25)
    except BaseException as exc:
        # Releasing the manager lease while paid workers are still running would make status deceptive.
        hold=a.epoch/'inhibit.json'
        try:
            with hold.open('x') as f: json.dump(dict(category='manager_integrity_hold',time=now()),f)
        except FileExistsError:pass
        reason=safe(exc)
        print('[协调未完成]',reason,flush=True)
        atom(a.epoch/'state.json',dict(status='manager_error',time=now(),reason=reason))
        for child in a.children:child.wait()
        return 2
    if rc==2:
        # A partial report is useful; stale old finals must not masquerade as completed.
        a.finalize()
    return rc

def status(home,assets):
    h=Path(home);base=h/'court_ten_batch_v1';e=None;s={}
    try:
        e=Path(json.loads((base/'latest_epoch.json').read_text())['epoch'])
        if e.parent!=base/'epochs' or e!=e.resolve():raise ValueError('unexpected epoch')
        if (e/'state.json').is_file():s=json.loads((e/'state.json').read_text())
    except FileNotFoundError:pass
    d=verified.snapshot(h,audit026=True,**opts(assets))
    print('案号  单次/8  均值/4  原生状态 / 批次状态')
    for c in driver.IDS:
        r=d['cases'][c];v=s.get('cases',{}).get(c,{})
        print(c,'   ',r['singles'] if r.get('singles') is not None else '—','    ',r['means'] if r.get('means') is not None else '—','  ',r.get('state'),r.get('run') or r.get('during') or '', '/' ,v.get('scheduler_state','—'),safe(v.get('detail') or ''),flush=True)
    print(f"已核验 {d['singles']}/80 个单次成绩，{d['means']}/40 个均值。")
    if e:
        try:
            o=json.loads((e/'owner.json').read_text());proc=Path('/proc')/str(int(o['pid']))/'stat'
            fields=proc.read_text().rsplit(')',1)[1].split()
            alive=fields[0] not in ('Z','X') and fields[19]==str(o.get('start_ticks'))
        except (OSError,KeyError,ValueError,IndexError):alive=False
        print('最近批次：',s.get('status','查看后台日志'),'；后台进程：','运行中' if alive else '已退出','；日志：',e/'manager.log')
        if (e/'inhibit.json').is_file():
            print('暂停原因：',safe(json.loads((e/'inhibit.json').read_text()).get('category')))
        elif s.get('category') or s.get('reason'):print('原因：',safe(s.get('category') or s.get('reason')))
    if (base/'results/report.html').exists():print('报告：',base/'results/report.html')
    return 0
