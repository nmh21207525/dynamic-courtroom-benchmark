#!/usr/bin/env python3
"""No-network adapter around archived native mock runners and scorers."""
from __future__ import annotations
import contextlib,csv,hashlib,importlib.util,io,json,os,runpy,sys,sysconfig,traceback,zipfile
from pathlib import Path
WORK=Path(sys.argv[1]).resolve();BUNDLE=Path(__file__).resolve().parent
V=json.loads((WORK/'source-version.json').read_text());RUNTIME=WORK/'runtime';CASE=RUNTIME/V['case_rel']
def save(p,d):p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2,default=str)+'\n',encoding='utf8')
def load(p):return json.loads(Path(p).read_text(encoding='utf8'))
def install_guard():
 import uuid
 allowed=[WORK,BUNDLE,Path(sysconfig.get_path('stdlib')).resolve(),Path(sysconfig.get_path('platstdlib')).resolve(),Path('/usr/share/zoneinfo')]
 devices={os.path.realpath(x) for x in ['/dev/null','/dev/urandom','/etc/localtime']};denied=[]
 def ok(p):
  p=Path(os.path.realpath(os.fsdecode(p)));return str(p) in devices or any(p==a or a in p.parents for a in allowed)
 def audit(event,args):
  if event.startswith('socket.') or event in ['subprocess.Popen','os.system','os.fork','os.posix_spawn','os.exec']:
   denied.append(event);raise PermissionError('OFFLINE_FORBIDS_NETWORK_OR_CHILD_PROCESS:'+event)
  if event in ['open','os.listdir','os.scandir','os.chdir','os.mkdir','os.remove','os.rmdir','os.rename']:
   for path in args[:2] if event=='os.rename' else args[:1]:
    if isinstance(path,(str,bytes,os.PathLike)) and not ok(path):denied.append('outside:'+os.fsdecode(path));raise PermissionError('OFFLINE_FORBIDS_DEVELOPMENT_PATH:'+os.fsdecode(path))
 sys.addaudithook(audit);return denied
def module(path,name):
 sp=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(sp);sys.modules[name]=m;sp.loader.exec_module(m);return m
def native_score(run):
 result={};native_exports=[]
 scorer=next((WORK/'support'/n for n in V.get('support',{}) if n.endswith('mixed_scoring/worker.py')),None)
 if V['family']=='early003':
  score=module(CASE/'rubric/checks.py','offline_checks');result=score.run_checks(run)
 elif V['family']=='early004':
  sys.path.insert(0,str(scorer.parent.parent))
  from full_scoring.inputs import _native004
  result={'items':_native004(CASE,run,load(CASE/'rubric/rubric.json'))}
 elif V['family']=='fresh':
  from scoring.formal import grade_formal
  result=grade_formal(CASE,run,mock=True)
 else:
  from scoring.grade import grade_case
  result=grade_case(CASE,run,mock=True)
 # Early/historical delivered final scores use a separate retrospective mixed scorer.
 if scorer:
  root=scorer.parent.parent;sys.path.insert(0,str(root))
  from mixed_scoring.worker import prepare
  from full_scoring.inputs import InputError
  try:prepare(root,V['case'],CASE,run,WORK/'offline-mixed-assessment',reuse_root=None)
  except InputError as e:
   assert any(s in str(e) for s in ['离线占位','运行目录必须']),str(e)
   rejected={'mock_refused_as_formal':True,'reason':str(e)}
  else:rejected={'mock_refused_as_formal':False}
  replay=None
  if (WORK/'saved-scoring-fixture.json').is_file():
   fixture=load(WORK/'saved-scoring-fixture.json');saved=WORK/fixture['run_dir']
   replay=prepare(root,V['case'],CASE,saved,WORK/'offline-saved-scoring-replay',reuse_root=None)
  result={'native_mock_assessment':result,'formal_guard':rejected,'sealed_trajectory_scoring_preparation':replay,'model_scoring':'not_requested_offline; original subjective cache/reports remain in topic package'}
 save(WORK/'offline-score.json',{'kind':'OFFLINE_FUNCTIONAL_TEST_NOT_FORMAL_SCORE','source_scoring_entry':str(scorer or 'native scoring module'),'result':result,'real_model_calls':0})
 return result
def main():
 run=CASE/'runs'/('calibration_weak_mock' if V['case']=='025' else 'gpt_r1' if V['family']=='fresh' else 'offline_mock')
 denied=install_guard();os.environ.update(LEGAL_RUN_DIR=str(run),COURT_RUNTIME_STATE=str(RUNTIME/V['python_root']/'runtime_state'),COURT_CASE_ID=V['case'])
 events_before=0
 sys.path.insert(0,str(RUNTIME/V['python_root']));steps={};resume={}
 try:
  if V['family']=='early003':
   sys.path.insert(0,str(CASE/'engine'));runner=module(CASE/'engine/run.py','original_native_run')
   rc=runner.main(['--mock','weak','--jury','mock','--run-id','offline_demo'])
   run=CASE/'runs/offline_demo';summary=load(run/'summary.json');assert rc==0 and summary['status']=='completed'
   resume={'native_entry':'run.py refuses an existing run ID; no resume feature added by this archive'}
  elif V['family']=='early004':
   sys.path.insert(0,str(CASE));from engine.run import main as run_native
   sys.argv=['engine/run.py','--run-dir',str(run),'--profile','weak','--mock','--max-steps','1200'];run_native();summary=load(run/'summary.json');assert summary['stage']=='done'
  else:
   from engine.run import run_one
   kwargs={}
   if V['case']=='025':
    from run_case import content_fingerprint
    kwargs['fingerprint']=content_fingerprint(CASE,'http')[0]
   summary=run_one(CASE,run,profile='weak',mock=True,max_steps=2000,**kwargs)
   assert summary.get('stage')=='done' or summary.get('status') in ['completed','agent_failure'],summary.get('stage')
   eventfile=run/'author_events.jsonl';before=eventfile.read_bytes()
   run_one(CASE,run,profile='weak',mock=True,max_steps=2000,**kwargs)
   after=eventfile.read_bytes();assert before==after,'completed mock replay appended an accepted action'
   resume={'completed_reentry_no_new_events':True}
  eventfile=run/'author_events.jsonl';events=[json.loads(x) for x in eventfile.read_text().splitlines() if x.strip()]
  assert len(events)>1,'no native court advancement'
  score=native_score(run)
  report={'kind':'OFFLINE_FUNCTIONAL_TEST_NOT_FORMAL_RESULT','case':V['case'],'version':V['id'],'runner_family':V['family'],'status':'passed','native_summary':summary,'native_events':len(events),'native_rounds_seen':sorted({str(x.get('round')) for x in events}),'resume':resume,'network_or_external_path_attempts':denied,'paid_model_calls':0,'scoring_note':'Original native mock/objective scorer and original retrospective preparation where supplied. Subjective paid models were not called; no new real formal grades.'}
  assert not denied,denied;save(WORK/'offline-verification.json',report)
  out=WORK/'OFFLINE-RESULT.zip'
  with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
   for base in [run,WORK/'offline-mixed-assessment',WORK/'offline-saved-scoring-replay']:
    if base.exists():
     for p in base.rglob('*'):
      if p.is_file():z.write(p,str(p.relative_to(WORK)))
   for p in [WORK/'offline-score.json',WORK/'offline-verification.json']:z.write(p,p.name)
  with zipfile.ZipFile(out) as z:assert z.testzip() is None
  print(json.dumps({'status':'passed','case':V['case'],'events':len(events),'offline_zip':str(out),'paid_model_calls':0},ensure_ascii=False));return 0
 except BaseException as e:
  save(WORK/'offline-failure.json',{'status':'failed','error':str(e),'traceback':traceback.format_exc(),'denied':denied,'paid_model_calls':0});traceback.print_exc();return 1
if __name__=='__main__':raise SystemExit(main())
