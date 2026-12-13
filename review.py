#!/usr/bin/env python3
"""Private source review edition. Read local assets only from a verified topic ZIP."""
from __future__ import annotations
import argparse,hashlib,io,json,os,shutil,subprocess,sys,time,zipfile
from pathlib import Path,PurePosixPath
ROOT=Path(__file__).resolve().parent
BAD={'runs','call_cache','transport_attempts','runtime_state','formal_results','formal_scores','scores','__pycache__','.git','node_modules','.venv','provenance'}
NAMES={'usage_ledger.jsonl','quality_usage_ledger.jsonl','last_error.json','launch.json','active.json','STOP_REQUESTED.json','.run.lock','.launch.lock','pipeline.log'}
def read(p):return json.loads(Path(p).read_text(encoding='utf8'))
def save(p,d):p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(8388608),b''):h.update(b)
 return h.hexdigest()
def versions():return [read(ROOT/safe(v)) for v in read(ROOT/'catalog.json')['versions']]
def select(case,label=None):
 rows=[v for v in versions() if v['case']==case and (not label or v['label']==label or v['id']==label)]
 if len(rows)!=1:raise ValueError('Specify --variant: '+', '.join(v['label'] for v in rows))
 return rows[0]
def find_package(v,folder):
 folder=Path(folder).resolve()
 candidates=[folder] if folder.is_file() else list(folder.rglob(v['zip_name']))
 for p in candidates:
  if p.is_file() and sha(p)==v['package_sha256']:return p
 raise ValueError('Matching topic ZIP not found: '+v['zip_name']+' SHA256='+v['package_sha256'])
def safe(rel):
 p=PurePosixPath(rel)
 if p.is_absolute() or '..' in p.parts:raise ValueError('unsafe path '+rel)
 return str(p)
def static_file(rel):
 p=Path(rel)
 return not any(x in BAD for x in p.parts) and p.name not in NAMES and p.suffix not in ['.pyc','.zip','.log','.bin']
def verify(v):
 root=ROOT/safe(v['view_dir'])
 for name,digest in v['repository_hashes'].items():
  path=root/safe(name)
  if path.is_symlink() or not path.is_file() or sha(path)!=digest:
   raise ValueError('Missing or modified source: '+str(path))
 return len(v['repository_hashes'])
def prepare(v,packages,out):
 verify(v)
 if not v['complete_source']:
  raise ValueError('Historical source incomplete: '+', '.join(v.get('missing_source_files',[])))
 out=Path(out).resolve()
 if out.exists() and any(out.iterdir()):raise ValueError('Choose a new empty --out directory.')
 out.mkdir(parents=True,exist_ok=True);runtime=out/'runtime';runtime.mkdir(exist_ok=True)
 package=find_package(v,packages);outer=zipfile.ZipFile(package)
 z=zipfile.ZipFile(io.BytesIO(outer.read(v['nested']))) if v.get('nested') else outer
 def extract(prefix,dest):
  for item in z.infolist():
   if item.is_dir() or not item.filename.startswith(prefix):continue
   rel=item.filename[len(prefix):]
   if not rel or not static_file(rel):continue
   path=dest/safe(rel);path.parent.mkdir(parents=True,exist_ok=True)
   with z.open(item) as a,path.open('wb') as b:shutil.copyfileobj(a,b,4*1024*1024)
 if v['runtime_prefix']:extract(v['runtime_prefix'],runtime)
 for mapping in v.get('data_map',[]):extract(mapping['archive_prefix'],runtime/safe(mapping['destination']))
 # Small sealed formal-trajectory fixture for read-only scoring preparation.
 if v['family'] in ['early003','early004'] or v['case'] in ['005','006']:
  starts=v['runtime_prefix']+v['case_rel']+'/runs/'
  choices=[]
  for n in z.namelist():
   if n.startswith(starts) and n.endswith('/summary.json') and '/scores/' not in n and '/interrupted_steps/' not in n:
    runname=n[len(starts):].split('/')[0]
    if runname.startswith(('gpt_','seed_')):choices.append((n,runname))
  if choices:
   name,runname=sorted(choices)[0];runprefix=name[:-len('summary.json')]
   dest=runtime/v['case_rel']/'runs'/runname
   allowed={'summary.json','state.json','engine_state.json','author_events.jsonl','jury_record.json','jury_votes.json','evidence.json','evidence_log.json','verdict.json','transcript.md','jury_deliberation.json'}
   for zi in z.infolist():
    if zi.is_dir() or not zi.filename.startswith(runprefix):continue
    rel=zi.filename[len(runprefix):]
    if rel not in allowed and not rel.startswith('artifacts/'):continue
    path=dest/safe(rel);path.parent.mkdir(parents=True,exist_ok=True)
    with z.open(zi) as a,path.open('wb') as b:shutil.copyfileobj(a,b)
   save(out/'saved-scoring-fixture.json',{'run_dir':str(dest.relative_to(out)),'source_member':runprefix,'mode':'sealed_trajectory_no_new_model_calls'})
 # Preserve frozen inputs. Host-redacted code is for reading only.
 for folder,prefix,mapping in [('runtime',runtime,v['files']),('support',out/'support',v['support'])]:
  for rel,h in mapping.items():
   name=folder+'/'+safe(rel)
   if name in v['repository_hashes'] and name not in v['display_only']:
    payload=(ROOT/safe(v['view_dir'])/name).read_bytes()
   else:
    member=(v['runtime_prefix'] if folder=='runtime' else '')+rel
    try:payload=z.read(member)
    except KeyError:raise ValueError('Missing frozen member: '+member)
   if hashlib.sha256(payload).hexdigest()!=h:raise ValueError('Frozen file mismatch: '+name)
   dst=prefix/safe(rel);dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(payload)
   if dst.suffix in ['.sh','.py'] or dst.name in ['court','runner']:dst.chmod(0o755)
 if z is not outer:z.close()
 outer.close()
 save(out/'OFFLINE_ONLY.json',{'purpose':'offline_code_review_only','source_version':v['id'],'topic_zip_sha256':v['package_sha256'],'paid_model_calls':0})
 save(out/'source-version.json',v)
 return out
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['list','verify','prepare','offline','native-acceptance']);p.add_argument('--case');p.add_argument('--variant');p.add_argument('--packages',default=str(ROOT.parent));p.add_argument('--out');a=p.parse_args()
 if a.action=='verify':
  rows=versions(); n=sum(verify(v) for v in rows)
  print('Source verification OK:',len({v['case'] for v in rows}),'cases,',len(rows),'variants,',n,'file mappings. No trial or scoring was run.')
  return 0
 if a.action=='list':
  for v in versions():print(v['case'],v['label'],v['reported_version'] or v['source_set_sha256'],v['family'],'archived_source_complete='+str(v['complete_source']))
  return 0
 if not a.case:p.error('--case is required')
 v=select(a.case.zfill(3),a.variant)
 out=Path(a.out or ROOT/'work'/(v['id']+'-'+time.strftime('%Y%m%dT%H%M%S')))
 out=prepare(v,a.packages,out)
 if a.action=='prepare':print(out);return 0
 if sys.version_info<(3,11):raise RuntimeError('Use Python 3.11 or newer for the archived sources.')
 env={'PATH':os.defpath,'TMPDIR':str(out),'LC_ALL':'C','PYTHONHASHSEED':'0'}
 if a.action=='native-acceptance' or v['case'] in ['015','016']:
  if not (out/'runtime/offline_acceptance.py').is_file():raise ValueError('This release has no native offline acceptance entry')
  runtime=out/'runtime';(runtime/'OFFLINE_SYNTHETIC').write_text('offline_synthetic',encoding='ascii')
  results=[]
  for action,name in [('screen','gpt_r1'),('interrupt','gpt_r1'),('hear','gpt_r1'),('replay','gpt_r1'),('hear','seed_r1'),('replay','seed_r1'),('export','gpt_r1')]:
   c=subprocess.run([sys.executable,'-I','-S','-B',str(runtime/'offline_acceptance.py'),action,v['case'],name],cwd=runtime,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
   expected=86 if action=='interrupt' else 0
   if c.returncode!=expected:
    save(out/'offline-failure.json',{'action':action,'exit':c.returncode,'stderr':c.stderr,'mode':'OFFLINE_SYNTHETIC','paid_model_calls':0});print(c.stderr,file=sys.stderr);return 1
   if action!='interrupt':results.append({'action':action,'run':name,'result':json.loads(c.stdout)})
  report={'kind':'OFFLINE_SYNTHETIC_NOT_FORMAL_RESULT','status':'passed','case':v['case'],'version':v['id'],'paid_model_calls':0,'native_full_dual_lawyer_dual_grader_export':True,'native_actions':results}
  save(out/'offline-verification.json',report)
  with zipfile.ZipFile(out/'OFFLINE-RESULT.zip','w',zipfile.ZIP_DEFLATED) as z:
   z.write(out/'offline-verification.json','OFFLINE_TEST_ONLY.json')
   for p in (runtime/v['case_rel']/'runs').rglob('*'):
    if p.is_file():z.write(p,str(p.relative_to(runtime)))
   for p in (runtime/'benchmark/formal_results').rglob('*.zip'):z.write(p,'native-export/'+p.name)
  print(json.dumps({'status':'passed','case':v['case'],'native_full_dual_scoring_and_export':True,'offline_zip':str(out/'OFFLINE-RESULT.zip'),'paid_model_calls':0}));return 0
 else:
  result=subprocess.run([sys.executable,'-I','-S','-B',str(ROOT/'offline_worker.py'),str(out)],cwd=out,env=env)
 return result.returncode
if __name__=='__main__':
 try:raise SystemExit(main())
 except (ValueError,RuntimeError,OSError) as e:print(str(e),file=sys.stderr);raise SystemExit(2)
