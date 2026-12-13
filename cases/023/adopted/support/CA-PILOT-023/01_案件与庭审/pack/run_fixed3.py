#!/usr/bin/env python3
"""Strict fixed-three, 022–024 recovery supervisor. 'status', 'stop', 'results' never call a model."""
from __future__ import annotations
import argparse, contextlib, csv, datetime as dt, fcntl, getpass, html, json, os, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
ROOT=Path(__file__).resolve().parent
RT=ROOT/'runtime'; OUT=ROOT/'results'; LOGS=ROOT/'logs'; STATE=ROOT/'supervisor'
CASES={'022':'022_Riccardi','023':'023_Sutton_Jackson','024':'024_Andersen'}
GRADERS=('gpt','seed')
FORMALS=('gpt_r1','gpt_r2','seed_r1','seed_r2')
CONTROLS=('calibration_reference','calibration_weak')
def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def atomic(p,text):
    p.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.'+p.name+'.',dir=p.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf8',newline='') as f:f.write(text);f.flush();os.fsync(f.fileno())
        os.replace(name,p)
    finally:
        if os.path.exists(name):os.unlink(name)
def save(p,d):atomic(p,json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
def get(p):
    return json.loads(p.read_bytes()) if p.is_file() else {}
def event(cid,state,**extra):
    d=dict(case=cid,state=state,time=now(),**extra)
    save(STATE/(cid+'.json'),d)
    print(f'[{cid}] {state}: '+str({k:v for k,v in extra.items() if k!="scores"}),flush=True)
def safe_error(ex):
    import re
    msg=str(ex)
    for k in ('PACKY_API_KEY','ARK_API_KEY'):
        val=os.environ.get(k)
        if val:msg=msg.replace(val,'[REDACTED]')
    return re.sub(r'(?i)\b(?:sk-|ark-)[\w-]{8,}|Bearer\s+[^\s",}]+','[REDACTED]',msg)[-2300:]
def verify():
    from bundle_integrity import verify as check
    if check(ROOT) is False:raise ValueError('immutable bundle verification failed')
def cred():
    for k in ('PACKY_API_KEY','ARK_API_KEY'):
        if not os.getenv(k,'').strip():
            if not sys.stdin.isatty():raise ValueError(f'{k} is missing; start interactively from a terminal')
            v=getpass.getpass(k+' (hidden; process memory only): ').strip()
            if not v:raise ValueError('missing '+k)
            os.environ[k]=v
def lock_manager():
    STATE.mkdir(exist_ok=True)
    f=(STATE/'.manager.lock').open('a+')
    try:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        raise RuntimeError('Manager is still active. Use status; do not launch again.') from None
    return f
def child(args,**kw):
    return subprocess.run([sys.executable,'-B','-u',str(Path(__file__).resolve()),*args],**kw)
def worker_lock(cid):
    f=(STATE/(cid+'.worker.lock')).open('a+')
    try:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:f.close();raise RuntimeError('Case worker already active') from None
    return f
def worker_active(cid):
    if not (STATE/(cid+'.worker.lock')).exists():return False
    try:
        with worker_lock(cid):return False
    except RuntimeError:return True

def audit(cid,run):
    cmd=[sys.executable,'-B',str(ROOT/'mixed_bridge_v2.py'),'--runtime',str(RT),'--case',cid,'--run',run]
    p=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    if p.returncode not in (0,3):raise ValueError('mixed verifier failed: '+safe_error(p.stderr))
    try:d=json.loads(p.stdout)
    except ValueError:raise ValueError('mixed verifier returned unreadable JSON') from None
    if d.get('case_id')!='CA-PILOT-'+cid or d.get('run')!=run:raise ValueError('crossed case/run identity')
    if (d.get('status')=='completed')!=(p.returncode==0):raise ValueError('inconsistent mixed audit')
    scores=d.get('scores',{})
    for g in GRADERS:
        s=scores.get(g,{})
        if s.get('status')=='completed':
            if not(type(s.get('points')) is int and type(s.get('possible')) is int and 0<=s['points']<=s['possible'] and s['possible']>0
               and type(s.get('percent')) in (float,int) and abs(s['percent']-100*s['points']/s['possible'])<=0.000001):
                raise ValueError('invalid combined score')
    save(OUT/'audit'/cid/(run+'.json'),d)
    return d
def scorepair(d):
    return {g:d['scores'][g]['percent'] for g in GRADERS}
def calibration(case,fp,ref,weak,protocol):
    for d in (ref,weak):
        if d.get('status')!='completed' or d.get('freeze_fingerprint')!=fp or d.get('run_type')!='calibration':raise ValueError('combined calibration pending: inspect results/audit and native grader records')
    reasons=[]
    for g in GRADERS:
        r=scorepair(ref)[g];w=scorepair(weak)[g]
        if r<85:reasons.append(g+': reference below 85%')
        if w>40:reasons.append(g+': weak above 40%')
        if w>=r:reasons.append(g+': weak not below reference')
    if protocol.get('outcome_direction')!='expected_direction':reasons.append('outcome direction: '+str(protocol.get('outcome_direction')))
    d={'protocol':'fixed3-v2-combined-calibration','transport':protocol['transport'],'fingerprint':fp,
       'evidence_heads':[ref.get('source_event_head'),weak.get('source_event_head')],
       'reference':scorepair(ref),'weak':scorepair(weak),'warnings':reasons,
       'status':'exploratory_warning' if reasons else 'passed','exclude_from_model_means':True}
    p=case/'fixed3_calibration.json'
    if p.exists() and get(p)!=d:raise ValueError('frozen calibration association changed; refusing to start formal run')
    save(p,d);return d
def work(cid,transport):
    verify()
    sys.path.insert(0,str(RT))
    import run_case as base
    case=base.resolve_case(cid)
    if case!=RT/CASES[cid]:raise ValueError('incorrect case/runtime mapping')
    base.select_transport(transport);fp,files=base.content_fingerprint(case,transport)
    a=case/'runs'/'api_preflight'/'summary.json'
    with worker_lock(cid):
        def native(fn,*args,**kw):
            with base.lock(case):
                base.llm.check_stop(case)
                return fn(*args,**kw)
        def ensure_grade(name):
            run=case/'runs'/name
            if (case/'freeze.json').exists() and (run/'scores'/'summary.json').exists():
                if audit(cid,name)['status']=='completed':
                    print(f'[{cid}] reuse verified grades {name}',flush=True);return
            native(base.grade_one,case,run,False)
        try:
            event(cid,'preflight')
            prior=get(a)
            if not(prior.get('status')=='completed' and prior.get('fingerprint')==fp and prior.get('transport')==transport):
                native(base.preflight,case,transport,False,fp)
            prior=get(a)
            if not(prior.get('status')=='completed' and prior['fingerprint']==fp and prior['transport']==transport and {c['role'] for c in prior['checks'] if c['status']=='passed'}=={'gpt','seed','environment','grader_gpt','grader_seed'}):raise ValueError('all five real preflight checks must pass')
            if not (case/'freeze.json').exists():
                event(cid,'calibrating')
                native(base.calibrate,case,transport,False,fp,files)
            freeze=native(base.frozen,case,transport,False,fp)
            for name in CONTROLS:ensure_grade(name)
            control=calibration(case,fp,*(audit(cid,n) for n in CONTROLS),freeze)
            event(cid,'calibration_verified',diagnostic=control['status'],warnings=control['warnings'])
            pending=[]
            for name in FORMALS:
                event(cid,'court_start_or_resume',run=name);run=case/'runs'/name
                # Native validates a completed chain and identities before accepting it.
                native(base.run_one,case,run,candidate='packy' if name.startswith('gpt') else 'ark',mock=False,
                       seed=7+int(name[-1]),transport=transport,fingerprint=fp)
                event(cid,'grading',run=name)
                ensure_grade(name)
                d=audit(cid,name)
                if d['status']!='completed':pending.append(name)
                print(f"[{cid}] {name}: {d['status']} {scorepair(d)}",flush=True)
            event(cid,'completed' if not pending else 'pending_grades',pending=pending);return int(bool(pending))
        except (Exception,KeyboardInterrupt) as ex:
            prior=get(STATE/(cid+'.json'));event(cid,'paused',during=prior.get('state'),run=prior.get('run'),reason=safe_error(ex))
            return 2
def track(d):
    # Only the bridge-verified World.execution_completion is authoritative here.
    c=d.get('procedure_completion') or {}
    unknown=dict(session_path='pending',verified_rounds=None,merits_ended_stage=None,post_disposition_stage_count=None)
    if not isinstance(c,dict) or c.get('complete') is not True or c.get('protocol')!='strict-three-session-v2' or c.get('visited_rounds')!=[1,2,3]:return unknown
    stages=c.get('completed_stages');post=c.get('post_disposition_stages');cut=c.get('merits_cutoff');original=c.get('merits_visited_stages')
    if not (isinstance(stages,list) and len(stages)==len(set(stages))==16 and stages==c.get('visited_stages') and
            isinstance(post,list) and isinstance(original,list) and stages==original+post):return unknown
    if cut is None and not post:
        return dict(session_path='native_schedule_no_post_disposition',verified_rounds=3,merits_ended_stage=stages[-1],post_disposition_stage_count=0)
    if isinstance(cut,dict) and cut.get('stage_id') in stages and original and cut['stage_id']==original[-1] and post:
        return dict(session_path='native_merits_then_record_tasks',verified_rounds=3,merits_ended_stage=cut['stage_id'],post_disposition_stage_count=len(post))
    return unknown

def aggregate(saved,when=None):
    import io
    rows=[];means=[]
    for cid in CASES:
        for name in FORMALS:
            lawyer,repeat=name.split('_r')
            d=saved.get((cid,name),{})
            for g in GRADERS:
                s=d.get('scores',{}).get(g,{})
                valid=s.get('status')=='completed'
                rows.append(dict(case_id=cid,run=name,lawyer=lawyer,repeat=int(repeat),grader=g,
                          status='completed' if valid else 'pending' if d and d.get('status')!='not_started' else 'not_started',
                          earned=s['points'] if valid else None,possible=s.get('possible'),percent=s.get('percent') if valid else None,
                          calibration=get(RT/CASES[cid]/'fixed3_calibration.json').get('status'),**track(d),
                          details=f'audit/{cid}/{name}.json' if d and d.get('status')!='not_started' else None))
        for lawyer in GRADERS:
            for g in GRADERS:
                rr=[s for s in rows if s['case_id']==cid and s['lawyer']==lawyer and s['grader']==g and s['status']=='completed']
                avg=sum((Fraction(s['earned']*100,s['possible']) for s in rr),Fraction())/2 if len(rr)==2 else None
                means.append(dict(case_id=cid,lawyer=lawyer,grader=g,completed_repeats=len(rr),status='completed' if avg is not None else 'pending',
                                  mean_percent=round(float(avg),6) if avg is not None else None))
    def dump_table(name,tab):
        o=io.StringIO(newline='');wr=csv.DictWriter(o,fieldnames=list(tab[0]));wr.writeheader();wr.writerows(tab);atomic(OUT/name,'\ufeff'+o.getvalue())
    dump_table('singles.csv',rows);dump_table('means.csv',means)
    n=sum(s['status']=='completed' for s in rows);m=sum(s['status']=='completed' for s in means)
    summary=dict(status='completed' if n==24 and m==12 else 'incomplete',verified_singles=n,target_singles=24,verified_means=m,target_means=12,
                 updated_at=when or now(),formal_runs_per_case=4,exclude_calibrations=True,notes='Blank means no verified score; not zero. Mean uses both runs and no calibration.')
    save(OUT/'status.json',summary)
    def table(tab):
        return '<table><tr>'+''.join('<th>'+html.escape(k)+'</th>' for k in tab[0])+'</tr>'+''.join('<tr>'+''.join('<td>'+('—' if x is None else html.escape(str(x)))+'</td>' for x in row.values())+'</tr>' for row in tab)+'</table>'
    atomic(OUT/'report.html','<!doctype html><meta charset="UTF-8"><title>固定三轮 022–024</title><style>body{font:16px system-ui;margin:2em;color:#18364b}table{border-collapse:collapse}td,th{padding:.4em;border:1px solid #bccad4}th{background:#eff4f7}</style><h1>022–024：两种律师、两次运行、两份合并成绩</h1><p>已核验单次：'+str(n)+'/24；均值：'+str(m)+'/12。缺分留空，校准不计均值。每案三轮是排定的模拟程序单元，不代表三轮均为有争议的实体审理。路径 native_merits_then_record_tasks 表示实体案件先终结，后续仅为新协议的律师记录任务；post_disposition_stage_count 统计实际替代阶段（含轮间准备），原无机会发生的庭审动作不挪作已完成。</p><h2>两次运行均值 (%)</h2>'+table(means)+'<h2>逐次结果</h2>'+table(rows))
    return summary
def refresh():
    scores={}
    for c,folder in CASES.items():
        for run in FORMALS:
            path=RT/folder/'runs'/run/'summary.json'
            if path.is_file():scores[c,run]=audit(c,run)
    return aggregate(scores)
def manager(cases,jobs,transport):
    LOGS.mkdir(exist_ok=True);OUT.mkdir(exist_ok=True);STATE.mkdir(exist_ok=True)
    save(STATE/'manager.json',dict(state='active',pid=os.getpid(),cases=cases,jobs=jobs,started=now()))
    def execute(cid):
        with (LOGS/(cid+'.log')).open('a',encoding='utf8',buffering=1) as log:
            print(f'\n[batch {now()}] {cid} starting/resuming',file=log,flush=True)
            r=child(['_worker','--case',cid,'--transport',transport],stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
            return cid,r.returncode
    with ThreadPoolExecutor(max_workers=jobs) as pool:codes=dict(pool.map(execute,cases))
    try:status=refresh()
    except Exception as ex:
        save(STATE/'manager.json',dict(state='audit_failed',pid=os.getpid(),ended=now(),codes=codes,error=safe_error(ex)));raise
    selected_complete=all(c==0 for c in codes.values())
    save(STATE/'manager.json',dict(state='completed' if selected_complete else 'incomplete',pid=os.getpid(),ended=now(),cases=cases,codes=codes,**status))
    print(json.dumps(status,ensure_ascii=False),flush=True)
    return int(not selected_complete)
def get_status():
    try:
        with lock_manager():active=False
    except RuntimeError:active=True
    workers={c:worker_active(c) for c in CASES}
    return dict(active=active or any(workers.values()),manager_active=active,workers_active=workers,manager=get(STATE/'manager.json'),cases={c:get(STATE/(c+'.json')) for c in CASES},
                latest_verified_result=get(OUT/'status.json'),logs=str(LOGS),report=str(OUT/'report.html'))
def main(args=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=('run','status','stop','results','_manager','_worker'))
    p.add_argument('--case',choices=('all',*CASES),default='all');p.add_argument('--jobs',type=int,choices=range(1,4),default=3)
    p.add_argument('--selected',nargs='+',choices=tuple(CASES))
    p.add_argument('--transport',choices=('codex_cli','http'),default='codex_cli');p.add_argument('--foreground',action='store_true')
    a=p.parse_args(args)
    if a.selected is not None and (a.case!='all' or len(set(a.selected))!=len(a.selected) or a.command=='_worker'):
        p.error('--selected requires distinct cases and cannot be combined with a single --case or _worker')
    cases=list(a.selected) if a.selected else (list(CASES) if a.case=='all' else [a.case])
    if a.command=='status':
        snap=get_status()
        for key in ('cases','workers_active'):snap[key]={c:snap[key][c] for c in cases}
        print(json.dumps(snap,ensure_ascii=False,indent=2));return 0
    if a.command=='stop':
        for c in cases:save(RT/CASES[c]/'STOP_REQUESTED.json',{'requested_at':time.time()})
        print('已申请安全暂停。正在调用时会在允许的边界保存检查点。');return 0
    if a.command=='_worker':
        if a.case=='all':p.error('worker requires one case')
        return work(a.case,a.transport)
    if a.command=='_manager':
        fd=os.environ.pop('COURT4_MANAGER_LOCK_FD',None)
        # Same inode and flock-bound open file description inherited from parent.
        if not fd or os.fstat(int(fd)).st_ino!=(STATE/'.manager.lock').stat().st_ino:raise RuntimeError('management lock missing; use run')
        try:return manager(cases,a.jobs,a.transport)
        finally:os.close(int(fd))
    with lock_manager() as lock:
        verify()
        active=[c for c in (CASES if a.command=='results' else cases) if worker_active(c)]
        if active:raise RuntimeError('Existing case workers still active: '+','.join(active)+'; use status, do not create overlapping jobs.')
        if a.command=='results':print(json.dumps(refresh(),ensure_ascii=False,indent=2));return 0
        if a.command!='run':p.error('unknown command')
        # Preflight flags and imports must be verified before soliciting credentials.
        cred()
        for c in cases:
            (RT/CASES[c]/'STOP_REQUESTED.json').unlink(missing_ok=True)
        if a.foreground:return manager(cases,a.jobs,a.transport)
        LOGS.mkdir(exist_ok=True)
        with (LOGS/'manager.log').open('a',encoding='utf8') as log:
            proc=subprocess.Popen([sys.executable,'-B','-u',str(Path(__file__).resolve()),'_manager',
                         '--selected',*cases,'--jobs',str(a.jobs),'--transport',a.transport],
                stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True,
                pass_fds=(lock.fileno(),),env={**os.environ,'COURT4_MANAGER_LOCK_FD':str(lock.fileno())})
        print(f'[后台] PID={proc.pid}；案件：{",".join(cases)}；最大并发 {a.jobs}。',flush=True)
        print(f'[日志] {LOGS}/<案号>.log；用 status 查看。成绩：{OUT}/report.html',flush=True)
        return 0
if __name__=='__main__':
    try:sys.exit(main())
    except (Exception,KeyboardInterrupt) as e:
        print('[未完成] '+safe_error(e or '中断'),file=sys.stderr);sys.exit(2)
