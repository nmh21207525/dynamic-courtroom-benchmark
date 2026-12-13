#!/usr/bin/env python3
"""Score existing completed trajectories with the complete rubric; never start a court."""
from __future__ import annotations
import argparse, contextlib, datetime, getpass, hashlib, json, os, shutil, subprocess, sys
from pathlib import Path
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from full_scoring import PROTOCOL
NAMES={'003':'003_Moore','004':'004_Munoz','005':'005_Williams','006':'006_Wilson'}
RUNS=['calibration_reference','calibration_weak','gpt_r1','gpt_r2','seed_r1','seed_r2']

def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def sha(x):return hashlib.sha256(x).hexdigest()
def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.tmp');tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8');tmp.replace(path)
def read(path,default=None):return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else default
def source_digest(path):
    rows=[]
    for p in sorted(path.rglob('*')):
        if p.is_file() and '__pycache__' not in p.parts and not p.name.endswith('.pyc'):
            rows.append([str(p.relative_to(path)),sha(p.read_bytes())])
    return sha(canonical(rows).encode())
def case_source_digest(path):
    """Freeze authoring/world/legal sources without including mutable run outputs."""
    rows=[]
    for p in sorted(path.rglob('*')):
        rel=p.relative_to(path)
        if not p.is_file() or any(x in ('runs','scores','__pycache__') for x in rel.parts):continue
        if str(rel).startswith('rubric/freezes/') or p.name.endswith('.pyc'):continue
        if p.name in {'pipeline.log','usage_ledger.jsonl','active.json','launch.json','last_error.json','STOP_REQUESTED.json','.run.lock','.launch.lock'}:continue
        rows.append([str(rel),sha(p.read_bytes())])
    return sha(canonical(rows).encode())
def code_digest(root):
    paths=list((root/'full_scoring').glob('*.py'))
    for part in ['engines/native_003_004/cases/003_Moore/rubric','engines/native_003_004/cases/004_Munoz/rubric','engines/native_003_004/cases/004_Munoz/engine','engines/fixed_005_006/scoring','engines/fixed_005_006/engine']:
        paths.extend((root/part).glob('*.py'))
    paths.extend(root/'engines/native_003_004'/p for p in ['bridge.py','codex_transport.py'])
    return sha(canonical([[str(p.relative_to(root)),sha(p.read_bytes())] for p in sorted(set(paths))]).encode())
def load_config(root,path=None):
    p=Path(path).expanduser().resolve() if path else root/'local_config.json'
    if not p.exists():
        if path:raise ValueError('配置不存在')
        p=root/'config.example.json'
    cfg=read(p,{})
    allowed={'codex_executable','packy_base_url','ark_base_url'}
    if not isinstance(cfg,dict) or set(cfg)-allowed:raise ValueError('只支持非敏感接入配置，密钥请隐藏输入')
    for k in allowed:
        if k in cfg and not isinstance(cfg[k],str):raise ValueError('配置字段必须为字符串')
    return cfg

def select_jobs(root,cases,runs,case_root=None,run_dir=None):
    if (case_root or run_dir) and len(cases)!=1:raise ValueError('自定义输入只能指定一道题')
    jobs=[]
    for case in cases:
        if case_root:croot=Path(case_root).expanduser().resolve()
        elif case in ('003','004'):croot=root/'results/original/003_004/project/cases'/NAMES[case]
        else:croot=root/'results/original/005_006'/NAMES[case]
        if not (croot/'rubric/rubric.json').is_file():raise ValueError('缺少案件rubric：'+str(croot))
        selected=[Path(run_dir).expanduser().resolve()] if run_dir else [croot/'runs'/(name+'_rerun_v2' if case in ('003','004') else name) for name in runs]
        for path in selected:
            if not path.is_dir() or not (path/'summary.json').is_file() or not (path/'author_events.jsonl').is_file():raise ValueError('缺少完整运行目录：'+str(path))
            jobs.append({'case_id':case,'case_root':str(croot),'run_dir':str(path.resolve()),'run_id':path.name})
    return jobs

def validate_output(root,out,jobs):
    if out==root or root.is_relative_to(out):raise ValueError('输出不能覆盖工程根目录')
    for p in [root/'engines',root/'results',root/'current_results',root/'docs',root/'provenance']:
        if out.is_relative_to(p.resolve()) or p.resolve().is_relative_to(out):raise ValueError('输出不能覆盖原工程或历史结果')
    for job in jobs:
        p=Path(job['case_root']).resolve()
        if out.is_relative_to(p) or p.is_relative_to(out):raise ValueError('评分结果须放到独立目录')
    if out.exists() and any(out.iterdir()) and not (out/'full_scoring_manifest.json').is_file():raise ValueError('非空输出目录不是本协议，使用新目录')

def freeze_manifest(root,out,jobs,config):
    identity={'protocol':PROTOCOL,'cases':[{k:v for k,v in j.items()} for j in jobs],
              'source_fingerprints':{j['case_id']+'/'+j['run_id']:{'case':case_source_digest(Path(j['case_root'])),'run':source_digest(Path(j['run_dir']))} for j in jobs},
              'code_sha256':code_digest(root),'models':{'gpt':'gpt-6-sol','seed':'doubao-seed-evolving'},
              'providers':{k:config.get(k) for k in ['packy_base_url','ark_base_url']},
              'comparison':'same full rubric and program-determined applicability across three scorers',
              'scope':'retrospective_rescoring_no_new_court','outcomes':'original outcome items retained; other items must not use verdict as a quality label'}
    p=out/'full_scoring_manifest.json';old=read(p)
    if old and old.get('identity')!=identity:raise ValueError('来源、规则或协议已改变；请指定新的--out，不能混用旧分数')
    if not old:save(p,{'identity':identity,'created_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'historical_calibration_overwritten':False})
    return identity

class Tee:
    def __init__(self,*streams):self.streams=streams
    def write(self,text):
        for s in self.streams:s.write(text);s.flush()
        return len(text)
    def flush(self):
        for s in self.streams:s.flush()

def worker(root,out,job,mode,env,grader=None,config_path=None):
    cmd=[sys.executable,'-u','-B',str(root/'full_scoring/worker.py'),mode,'--project-root',str(root),'--out',str(out)]
    if mode=='prepare':cmd+=['--case',job['case_id'],'--case-root',job['case_root'],'--run-dir',job['run_dir']]
    else:cmd+=['--grader',grader,'--config',str(config_path)]
    # Stream subprocess logs through parent's tee so one terminal.log is complete.
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,env=env,bufsize=1) as proc:
        for line in proc.stdout:print(line,end='',flush=True)
        return proc.wait()

def do_work(args,root,out,jobs,config,env):
    from full_scoring.report import write_run_report,write_matrix_report
    def reports():
        summaries=[]
        for job in jobs:
            folder=out/job['case_id']/job['run_id'];bundle=read(folder/'bundle.json')
            if not bundle:continue
            models={g:read(folder/f'grader_{g}.json') for g in ('gpt','seed')}
            summaries.append(write_run_report(folder,bundle,{k:v for k,v in models.items() if v is not None}))
        write_matrix_report(out,summaries)
        return summaries
    for job in jobs:
        folder=out/job['case_id']/job['run_id'];folder.mkdir(parents=True,exist_ok=True)
        print('[核对并计算脚本] '+job['case_id']+' / '+job['run_id'],flush=True)
        if worker(root,folder,job,'prepare',env):raise RuntimeError('离线来源核验未完成：'+job['case_id']+'/'+job['run_id'])
        reports()
    if not args.run:
        print('[离线完成] 全量脚本分已保存；GPT、Seed全量评分尚未调用，不能沿用旧子集分。',flush=True)
        return 0
    cfgpath=out/'transport_config.json';save(cfgpath,config)
    for job in jobs:
        folder=out/job['case_id']/job['run_id']
        for grader in args.graders:
            print('[全量模型评分] '+job['case_id']+' / '+job['run_id']+' / '+grader,flush=True)
            rc=worker(root,folder,job,'grade',env,grader,cfgpath)
            if rc:print('[本项仍待处理] 该评分步骤未完成；其余记录继续处理，成功结果保留。',flush=True)
            reports()
    summaries=reports()
    complete=sum(s.get('status')=='completed' for s in summaries)
    print('[汇总] '+str(complete)+'/'+str(len(jobs))+' 条轨迹三份评分完成；详情以逐项报告为准。',flush=True)
    print('[报告] '+str(out/'report.html'),flush=True)
    return 0 if complete==len(jobs) else 2

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project-root',default=str(ROOT))
    p.add_argument('--cases',nargs='+',choices=list(NAMES),default=list(NAMES))
    p.add_argument('--runs',nargs='+',choices=RUNS,default=RUNS)
    p.add_argument('--case-root',help='已有单题数据目录；需要只指定一个--cases')
    p.add_argument('--run-dir',help='已有单条完整轨迹目录')
    p.add_argument('--out',help='独立输出目录；默认 full_results/all_items_v1')
    p.add_argument('--config')
    p.add_argument('--codex-executable')
    p.add_argument('--run',action='store_true',help='调用两个模型；省略时只做离线准备与脚本评分')
    p.add_argument('--graders',nargs='+',choices=['gpt','seed'],default=['gpt','seed'])
    p.add_argument('--prompt-keys',action='store_true')
    a=p.parse_args(argv)
    if len(a.cases)!=len(set(a.cases)) or len(a.runs)!=len(set(a.runs)) or len(a.graders)!=len(set(a.graders)):p.error('不能重复指定案件、轨迹或评分器')
    root=Path(a.project_root).expanduser().resolve();out=(Path(a.out).expanduser() if a.out else root/'full_results/all_items_v1').resolve()
    jobs=select_jobs(root,a.cases,a.runs,a.case_root,a.run_dir);validate_output(root,out,jobs)
    cfg=load_config(root,a.config)
    if a.codex_executable:cfg['codex_executable']=str(Path(a.codex_executable).expanduser().resolve())
    env=os.environ.copy();env['PYTHONDONTWRITEBYTECODE']='1'
    for k,v in [('packy_base_url','PACKY_BASE_URL'),('ark_base_url','ARK_BASE_URL')]:
        if env.get(v):cfg[k]=env[v]
        elif cfg.get(k):env[v]=cfg[k]
    if a.run and 'gpt' in a.graders:
        exe=cfg.get('codex_executable') or env.get('CODEX_EXECUTABLE') or shutil.which('codex')
        if not exe or not shutil.which(exe):raise ValueError('请用 --codex-executable 指定已有官方Codex可执行文件')
        cfg['codex_executable']=exe;env['CODEX_EXECUTABLE']=exe
    freeze_manifest(root,out,jobs,cfg)
    if a.run:
        for g,var in [('gpt','PACKY_API_KEY'),('seed','ARK_API_KEY')]:
            if g not in a.graders:continue
            if a.prompt_keys:env[var]=getpass.getpass(('Packy / GPT' if g=='gpt' else 'Ark / Seed')+' API key（隐藏，仅本进程）: ').strip()
            if not env.get(var):raise ValueError('缺少'+var+'；用--prompt-keys隐藏输入')
    out.mkdir(parents=True,exist_ok=True)
    # Advisory lock protects resume from two concurrent scorers overwriting the same row.
    import fcntl
    with (out/'.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('此输出目录已有评分进程运行') from None
        with (out/'terminal.log').open('a',encoding='utf-8') as log,contextlib.redirect_stdout(Tee(sys.stdout,log)),contextlib.redirect_stderr(Tee(sys.stderr,log)):
            print('[全量评分协议] '+PROTOCOL+'；复用完整庭审，不重新开庭。',flush=True)
            print('[输出] '+str(out),flush=True)
            return do_work(a,root,out,jobs,cfg,env)

if __name__=='__main__':
    try:raise SystemExit(main())
    except (ValueError,RuntimeError,OSError) as e:
        print('[评分入口停止] '+str(e),file=sys.stderr);raise SystemExit(2)
