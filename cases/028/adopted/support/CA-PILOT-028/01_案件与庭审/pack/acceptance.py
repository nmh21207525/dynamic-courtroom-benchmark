#!/usr/bin/env python3
"""Read-only offline acceptance for four new cases. Never opens or reuses live runs."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import argparse, datetime as dt, hashlib, json, os, re, subprocess, sys, tempfile, shutil

HERE=Path(__file__).resolve().parent
IDS=('027','028','032','033')
def read(path):return json.loads(path.read_bytes())
def need(condition,message):
    if not condition: raise ValueError(message)
def atomic(path,data):
    t=path.with_suffix('.tmp')
    t.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8');t.replace(path)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

# Source bundles are trusted software; this guard prevents accidental real model calls in the fixture paths.
# Keep parents' environment out entirely, and fail closed if source code invokes provider tools or sockets.
DRIVER="""import os,sys,runpy
def guard(event,args):
    if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system','os.posix_spawn','os.exec'}: raise RuntimeError('offline acceptance blocked outbound access or process invocation: '+event)
sys.addaudithook(guard)
script=sys.argv[1]; sys.argv=sys.argv[1:];sys.path.insert(0,os.path.dirname(script));runpy.run_path(script,run_name='__main__')
"""
def checkset(rt,cid,folder):
    reg=read(rt/'registry.json')['cases']['CA-PILOT-'+cid]
    case=rt/reg['folder']
    schedule=read(case/'world'/'procedure.json')
    ids=[s['stage_id'] for s in schedule]
    counts={s['stage_id']:s['round'] for s in schedule}
    need(len(ids)==len(set(ids)) and sorted(set(counts.values())-{0})==[1,2,3,4],cid+': invalid round plan')
    result={}
    for which in ('reference','weak'):
        run=case/'runs'/('calibration_'+which+'_mock')
        r=read(run/'summary.json');p=r['procedure_completion']
        need(r['status']=='completed' and r['stage']=='done' and r['mock'] is True and r['journal_ok'] is True and r['profile']==which and r['case_id']=='CA-PILOT-'+cid and r.get('error') is None,cid+': invalid native result')
        visited=p['visited_stages']
        need(p['complete'] is True and p['visited_rounds']==[1,2,3,4] and p['expected_stages']==ids and len(visited)>0 and visited==ids[:len(visited)] and visited==p['completed_stages'],cid+': required rounds/stages not completed or native verification failed')
        skipped=ids[len(visited):]
        if skipped:
            need(counts[visited[-1]]==4 and all(counts[x]==4 for x in skipped) and p.get('termination') and p.get('unreached_due_to_lawful_termination')==skipped,cid+': early exit not explained by binding fourth-round disposition')
        need(p.get('expected_rounds') in (4,[1,2,3,4]),cid+': wrong expected rounds')
        need(r.get('tokens_used')==0 and r.get('unknown_usage_calls')==0,cid+': mock carries provider usage')
        result[which]={'visited_rounds':[1,2,3,4],'completed_stages':visited,'unreached_after_effective_disposition':skipped,'status':'offline_only','formal_score':None}
    freeze=read(case/'offline_freeze.json')
    need(freeze.get('mock') is True and not (case/'freeze.json').exists(),cid+': mock freeze contaminated formal namespace')
    return result

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--output',type=Path);a=ap.parse_args()
    from bundle_integrity import verify
    verify(HERE)
    meta=read(HERE/'release.json')
    need(meta['protocol']=='fixed-four-native-v1','wrong release protocol')
    out=(a.output or HERE/'acceptance_runs').expanduser().resolve();out.mkdir(parents=True,exist_ok=True)
    batch=Path(tempfile.mkdtemp(dir=out,prefix='accept-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'))
    print('[离线验收] '+str(batch)+'；不调用 API，不生成模型成绩。',flush=True)
    manifest=meta['files'];results={};errors={}
    with tempfile.TemporaryDirectory(dir=batch,prefix='work-') as d:
        work=Path(d);home=work/'empty_home';home.mkdir()
        env={'PATH':os.defpath,'HOME':str(home),'LANG':'C.UTF-8','LC_ALL':'C.UTF-8','PYTHONIOENCODING':'utf-8','PYTHONUTF8':'1'}
        for rel in [*manifest,'release.json']:
            src=HERE/rel;dest=work/rel
            need(src.is_file() and src==src.resolve() and dest.is_relative_to(work) and dest==dest.resolve(),'unexpected mutable path: '+rel)
            if rel!='release.json':need(digest(src)==manifest[rel],'source changed during copy: '+rel)
            dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest)
        def execute(command,rt,log):
            with log.open('w',encoding='utf-8') as stream:
                p=subprocess.run([sys.executable,'-I','-B','-u','-c',DRIVER,*map(str,command)],cwd=rt,env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT)
                need(p.returncode==0,'exit '+str(p.returncode)+'; inspect '+log.name)
        def one(cid):
            rt=work/'native'/cid
            execute([rt/'run_case.py','calibrate','--case',cid,'--mock','--foreground','--transport','http'],rt,batch/(cid+'.log'))
            pairs=checkset(rt,cid,batch)
            blog=batch/(cid+'-branches.log')
            execute([work/'checks'/(cid+'.py'),'--runtime',rt],rt,blog)
            last=blog.read_text(encoding='utf-8').strip().splitlines()[-1];proof=json.loads(last)
            need(proof.get('status')=='passed' and str(proof.get('case',proof.get('case_id',''))).split('_')[0]==cid and proof.get('provider_calls',0)==0,cid+': invalid or cross-case branch receipt')
            return {'controls':pairs,'edge_tests':proof}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures={pool.submit(one,c):c for c in IDS}
            pending=set(futures)
            while pending:
                finished,pending=wait(pending,timeout=30,return_when=FIRST_COMPLETED)
                if not finished:
                    for f in sorted(pending,key=lambda f:futures[f]):
                        cid=futures[f];branch=batch/(cid+'-branches.log');log=batch/(cid+'.log')
                        stage='等待本地子进程'
                        if branch.exists():stage='核验原生裁定分支'
                        elif log.exists():
                            with log.open('rb') as stream:
                                stream.seek(0,2);stream.seek(max(0,stream.tell()-8192))
                                lines=stream.read().decode('utf-8','replace').splitlines()
                            # Strict static shape: do not echo exception messages, prompts, or native output.
                            stages=[line for line in lines if re.fullmatch(r"\[stage\] [\w/-]+: [\w-]+ -> [\w-]+ \| steps=\d+",line)]
                            if stages:stage=stages[-1][:240]
                        print('[仍在离线验收]',cid,stage,'；本阶段无付费调用。验收日志：',branch if branch.exists() else log,flush=True)
                for future in finished:
                    cid=futures[future]
                    try:
                        results[cid]=future.result()
                        print('[验收通过] '+cid+'：参考、弱路径和原生分支已核对（离线）。',flush=True)
                    except Exception as exc:
                        errors[cid]=str(exc);print('[验收失败] '+cid+' '+str(exc),flush=True)
    record={'protocol':meta['protocol'],'release_sha256':digest(HERE/'release.json'),'status':'passed' if not errors and set(results)==set(IDS) else 'failed','provider_calls':0,'formal_scores':None,'cases':results,'issues':errors}
    atomic(batch/'summary.json',record)
    print('[验收结果]',record['status'],batch/'summary.json',flush=True)
    if record['status']=='passed':print('[说明] 离线通过，不表示已启动正式任务。正式进程启动后请查看：',HERE/'logs',flush=True)
    return 0 if record['status']=='passed' else 1
if __name__=='__main__':raise SystemExit(main())
