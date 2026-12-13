#!/usr/bin/env python3
"""One case per process so the two original engines cannot share module state."""
from __future__ import annotations
import argparse, hashlib, json, os, re, sys
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))

def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n',encoding='utf-8')
    tmp.replace(path)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['prepare','grade'])
    p.add_argument('--project-root',required=True)
    p.add_argument('--out',required=True)
    p.add_argument('--case')
    p.add_argument('--case-root')
    p.add_argument('--run-dir')
    p.add_argument('--grader',choices=['gpt','seed'])
    p.add_argument('--config')
    a=p.parse_args();out=Path(a.out).resolve()
    if a.mode=='prepare':
        from full_scoring.inputs import build_bundle
        if not all([a.case,a.case_root,a.run_dir]):p.error('prepare requires case/case-root/run-dir')
        bundle=build_bundle(Path(a.project_root).resolve(),a.case,Path(a.case_root).resolve(),Path(a.run_dir).resolve())
        frozen=out/'bundle_fingerprint.json'
        fingerprint=hashlib.sha256(json.dumps(bundle,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        if frozen.exists() and json.loads(frozen.read_text()).get('sha256')!=fingerprint:
            raise ValueError('本场完整评分输入已改变，必须使用新输出目录；原bundle未覆盖')
        if not frozen.exists():save(frozen,{'protocol':bundle['protocol'],'sha256':fingerprint})
        save(out/'bundle.json',bundle)
        save(out/'primary.json',bundle['primary'])
        print(json.dumps({'case':a.case,'run':bundle['run_id'],'script_status':bundle['primary']['status'],'script_percent':bundle['primary'].get('percent'),'model_calls':0},ensure_ascii=False),flush=True)
    else:
        from full_scoring.model_grade import grade
        if not a.grader:p.error('grade requires --grader')
        bundle=json.loads((out/'bundle.json').read_text())
        conf=json.loads(Path(a.config).read_text()) if a.config else {}
        result=grade(bundle,a.grader,out,Path(a.project_root).resolve(),conf)
        print(json.dumps({'case':bundle['case_id'],'run':bundle['run_id'],'grader':a.grader,'status':result.get('status'),'percent':result.get('percent')},ensure_ascii=False),flush=True)
    return 0

if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as e:
        detail=str(e)
        for name in ('PACKY_API_KEY','ARK_API_KEY','LEGAL_BENCHMARK_CODEX_API_KEY'):
            if os.environ.get(name):detail=detail.replace(os.environ[name],'[REDACTED]')
        detail=re.sub(r'(?i)(?:sk-[A-Za-z0-9_-]{16,}|ark-[A-Za-z0-9_-]{16,}|Bearer\s+[^\s\"\']+)', '[REDACTED]', detail)
        problem={'error_type':type(e).__name__,'detail':detail[:2000],'status':'pending','court_modified':False}
        if '--out' in sys.argv:
            try:save(Path(sys.argv[sys.argv.index('--out')+1])/'worker_error.json',problem)
            except (OSError,IndexError):pass
        print('[评分步骤未完成] '+json.dumps(problem,ensure_ascii=False),file=sys.stderr)
        raise SystemExit(2)
