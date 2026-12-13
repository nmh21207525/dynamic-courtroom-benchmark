"""Court ten: targeted native recovery, with paid work and independent auditing bounded."""
from __future__ import annotations
import argparse, json, os, sys
from pathlib import Path
import app24, hotctl, legacyctl, v4hold

def clean_reason(exc):
    return app24.safe(exc)[:350] or type(exc).__name__

def _global(h):
    return v4hold.diagnose(h)

def _setup(h,*,epoch=None,job=None):
    import resilient, memlimit
    resilient.install()
    memlimit.install(h)
    if epoch is not None and job is not None:
        import juryfix,caseresume,objections,oversize,streamio
        juryfix.install()
        caseresume.install(h)
        objections.install(h)
        oversize.install(h,epoch,job)
        streamio.install(h)
        import integrate_courts
        integrate_courts.install(h,epoch,job)

def memory():
    import memlimit
    try:return memlimit.inspect_memory()
    except (OSError,TypeError,ValueError) as ex:return {'status':'unknown','reason':clean_reason(ex)}

def extras(h):
    info={}
    for tag,name in [('033','oversize')]:
        try:
            module=__import__(name)
            fn=getattr(module,'diagnosis',None) or getattr(module,'diagnose',None)
            if fn:info[tag]=fn(h)
        except (OSError,KeyError,RuntimeError,ValueError,TypeError) as ex:info[tag]={'status':'not_reproduced','reason':clean_reason(ex)}
    import objections
    for c in ('021','022'):info[c]=objections.probe(h,c)
    return info

def finish(h,j,result):
    try:
        import settlev4
        settlev4.start(h,j)
    except (OSError,KeyError,ValueError,RuntimeError,TypeError) as ex:
        print('[结果索引] 稍后可运行 results：',clean_reason(ex),flush=True)
    return result

def go(h):
    import handoff42
    handoff42.switch(h)
    # Do not launch / hand credentials to an older live pool with a different cap.
    prev=hotctl.job_path(h)
    if prev and hotctl.islive(prev):
        rec=legacyctl.read(prev/'owner.json')
        z=Path(sys.argv[0]).resolve()
        import hashlib
        if rec.get('jobs')!=10 or Path(str(rec.get('archive',''))).stem!=hashlib.sha256(z.read_bytes()).hexdigest():
            print('旧管理器仍在运行，保留现有进程；未叠加新任务。请用 check 查看。');return 75
    m=memory()
    print('[内存观测 · 不限制派发]',json.dumps(m,ensure_ascii=False),flush=True)
    report=_global(h)
    print('[本地停止标记]',json.dumps(report,ensure_ascii=False),flush=True)
    if report['status']=='preserved':
        print('无法确认该停止标记属于这次本地故障，未修改、未启动。请保留这行原因。');return 3
    if report['status']=='exact_automatic_audit_hold':
        print('[归档原标记]',json.dumps(v4hold.retire(h),ensure_ascii=False,default=str),flush=True)
    return app24.go(h)

def main(argv=None):
    os.umask(0o077)
    args=list(sys.argv[1:] if argv is None else argv)
    ap=argparse.ArgumentParser(description='十案按原断点恢复，按十案名额派发，共享核验一次一份。')
    ap.add_argument('task',nargs='?',default='check',choices=('check','continue','diagnose','audit','results','times','stop','_child','_supervise','_032','_settle'))
    ap.add_argument('--home',type=Path,default=Path.home());ap.add_argument('--json',action='store_true')
    a,extra=ap.parse_known_args(args);h=a.home.resolve()
    internal=a.task.startswith('_')
    if not internal and extra:ap.error('未知选项: '+' '.join(extra))
    if a.task=='times':
        import times5
        info=times5.diagnose(h)
        if a.json:print(json.dumps(info,ensure_ascii=False,indent=2))
        else:print(*times5.format_lines(info),sep='\n')
        return 0
    if a.task=='stop':return app24.main(args)
    if a.task=='check':
        d=app24.inspect_all(h);d['memory']=memory()
        if a.json:print(json.dumps(d,ensure_ascii=False,indent=2,default=str))
        else:
            app24.show(d);print('[内存]',json.dumps(d['memory'],ensure_ascii=False,default=str),flush=True)
        return 0
    if a.task=='diagnose':
        import ballotdiag,diag027
        d=dict(automatic_hold=_global(h),memory=memory(),**{'027':diag027.diagnose(h),'032':ballotdiag.diagnose(h)})
        d.update(extras(h));print(json.dumps(d,ensure_ascii=False,indent=2,default=str));return 0
    if a.task=='_032':
        _setup(h)
        import ballotv4,streamio
        streamio.install(h);ballotv4.install()
        return finish(h,hotctl.job_path(h),app24.main(args))
    if a.task=='_settle':
        ps=argparse.ArgumentParser();ps.add_argument('--job',type=Path,required=True)
        v=ps.parse_args(extra);_setup(h)
        import settlev4
        return settlev4.run(h,v.job)
    if a.task in ('_supervise','_child'):
        opts=hotctl.parser().parse_args(args)
        # Only the same indexed job is authorized; both native parent and worker repeat the check.
        if (hotctl.job_path(h)!=opts.job or legacyctl.current(h)!=opts.epoch):
            raise ValueError('批次归属不一致。')
        _setup(h,epoch=opts.epoch,job=opts.job)
    else:_setup(h)
    if a.task=='continue':return go(h)
    if a.task=='results':
        import resultsv4
        ans=resultsv4.export(h)
        print(json.dumps(ans,ensure_ascii=False,indent=2,default=str));return 0
    rc=app24.main(args)
    return finish(h,opts.job,rc) if a.task=='_supervise' else rc
