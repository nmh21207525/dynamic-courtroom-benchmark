#!/usr/bin/env python3
"""One read-only trajectory per process; persist subset scoring and merged results."""
from __future__ import annotations
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from full_scoring.run_all import save, canonical, read
from mixed_scoring import PROTOCOL

class SubsetLog:
    """Clarify the shared low-level grader's label without changing its protocol."""
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        self.stream.write(text.replace('[全量评分]', '[模型负责项评分]'))
        return len(text)

    def flush(self):
        self.stream.flush()

def fingerprint(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()

def cache_paths(root, bundle, grader):
    root = Path(root)
    case, run = bundle['case_id'], bundle['run_id']
    paths = [root / 'by_case' / case / case / run / ('grader_' + grader + '.json'),
             root / case / run / ('grader_' + grader + '.json')]
    return [p for p in paths if p.is_file()]

def accepted_raw(out, grader):
    selected = out / 'selected_full' / ('grader_' + grader + '.json')
    native = out / 'model_subset' / ('grader_' + grader + '.json')
    if selected.exists() and native.exists():
        raise ValueError('同一评分器同时存在全量提取和子集评分，未选择较高分：' + grader)
    return read(selected) if selected.exists() else read(native)

def reuse_completed_full(out, bundle, mapping, grader, reuse_root):
    """Copy a validated immutable snapshot; never rewrite its full-input identity."""
    from mixed_scoring.core import validate_model_result
    selected = out / 'selected_full' / ('grader_' + grader + '.json')
    own = out / 'model_subset' / ('grader_' + grader + '.json')
    if selected.exists():
        raw = read(selected)
        check = validate_model_result(bundle, mapping, raw, grader)
        if check.get('status') != 'completed' or check.get('source_kind') != 'full_review_projection':
            raise ValueError('已保存的全量评审提取未通过重新校验：' + grader)
        return True
    # Never replace accepted subset work with a newly available alternative grade.
    if own.exists() or not reuse_root:
        return False
    candidates = cache_paths(reuse_root, bundle, grader)
    if len(candidates) > 1:
        raise ValueError('发现多个全量来源，不能自行选择分数：' + grader)
    if not candidates:
        return False
    path = candidates[0]
    raw_bytes = path.read_bytes()
    metadata = {'source_path': str(path.resolve()), 'source_sha256': hashlib.sha256(raw_bytes).hexdigest(),
                'mode': 'selected_from_full_review', 'original_input_preserved': True,
                'new_model_calls': 0, 'note': '从已完成全量评审提取模型负责项目，不声称此前按子集提示重新评分。'}
    try:
        raw = json.loads(raw_bytes)
        check = validate_model_result(bundle, mapping, raw, grader)
    except (ValueError, TypeError, KeyError) as exc:
        save(out / 'reuse_checks' / (grader + '.json'), {**metadata, 'accepted': False,
             'reason': type(exc).__name__, 'detail': '来源未通过结构或身份核验，不作为有效分数复用。'})
        return False
    if check.get('status') != 'completed' or check.get('source_kind') != 'full_review_projection':
        save(out / 'reuse_checks' / (grader + '.json'), {**metadata, 'accepted': False,
             'reason': 'incomplete_or_input_mismatch', 'validation_issues': check.get('validation_issues', [])})
        return False
    save(selected, raw)
    save(out / 'origins' / (grader + '.json'), metadata)
    save(out / 'reuse_checks' / (grader + '.json'), {**metadata, 'accepted': True})
    print('[复用已完成全量评审的模型子集] ' + bundle['case_id'] + ' / ' + bundle['run_id'] + ' / ' + grader,
          flush=True)
    return True

def refresh(out, bundle, mapping):
    from mixed_scoring.core import combine
    from mixed_scoring.report import write_run_report
    origins = {g: read(out / 'origins' / (g + '.json'), {}) for g in ('gpt', 'seed')}
    result = combine(bundle, mapping, accepted_raw(out, 'gpt'), accepted_raw(out, 'seed'), origins)
    save(out / 'combined.json', result)
    write_run_report(out, result)
    return result

def prepare(project_root, case, case_root, run_dir, out, reuse_root=None):
    from full_scoring.inputs import build_bundle
    from mixed_scoring.core import partition, make_model_bundle
    bundle = build_bundle(project_root, case, case_root, run_dir)
    mapping = partition(bundle, case_root)
    model_bundle = make_model_bundle(bundle, mapping)
    identity = {'protocol': PROTOCOL, 'bundle_sha256': fingerprint(bundle),
                'partition_sha256': fingerprint(mapping), 'model_bundle_sha256': fingerprint(model_bundle)}
    path = out / 'input_fingerprint.json'
    if path.exists() and read(path) != identity:
        raise ValueError('案件、完整轨迹或项目划分发生变化；请使用新的输出目录')
    if not path.exists():
        save(path, identity)
    save(out / 'bundle.json', bundle)
    save(out / 'partition.json', mapping)
    save(out / 'model_bundle.json', model_bundle)
    for grader in ('gpt', 'seed'):
        reuse_completed_full(out, bundle, mapping, grader, reuse_root)
    return refresh(out, bundle, mapping)

def grade_one(project_root, out, grader, config, *, client=None):
    from mixed_scoring.core import validate_model_result
    from full_scoring.model_grade import grade
    bundle = read(out / 'bundle.json'); mapping = read(out / 'partition.json')
    existing = accepted_raw(out, grader)
    if existing is not None:
        checked = validate_model_result(bundle, mapping, existing, grader)
        if checked.get('status') == 'completed':
            print('[复用已完成模型部分] ' + bundle['case_id'] + ' / ' + bundle['run_id'] + ' / ' + grader,
                  flush=True)
            return refresh(out, bundle, mapping)
    # Input contains only the model-assigned rubric items. Full records remain intact.
    subset = read(out / 'model_bundle.json')
    count = sum(i['applicable'] is True for i in subset['items'])
    print('[仅评分模型负责项] ' + bundle['case_id'] + ' / ' + bundle['run_id'] + ' / ' + grader
          + '；本次适用模型项 ' + str(count) + '；脚本项不交给模型重复打分。', flush=True)
    save(out / 'origins' / (grader + '.json'), {'mode': 'model_subset_review',
         'model_item_ids': [i['id'] for i in subset['items']],
         'note': '使用本轮模型子集提示评分；完整庭审记录保留。'})
    with contextlib.redirect_stdout(SubsetLog(sys.stdout)):
        grade(subset, grader, out / 'model_subset', project_root, config, client=client)
    return refresh(out, bundle, mapping)

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['prepare', 'grade'])
    p.add_argument('--project-root', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--case')
    p.add_argument('--case-root')
    p.add_argument('--run-dir')
    p.add_argument('--reuse-full-root')
    p.add_argument('--grader', choices=['gpt', 'seed'])
    p.add_argument('--config')
    args = p.parse_args(argv)
    root, out = Path(args.project_root).resolve(), Path(args.out).resolve()
    if args.mode == 'prepare':
        if not all([args.case, args.case_root, args.run_dir]):
            p.error('prepare requires --case --case-root --run-dir')
        result = prepare(root, args.case, Path(args.case_root).resolve(), Path(args.run_dir).resolve(),
                         out, args.reuse_full_root)
    else:
        if not args.grader:
            p.error('grade requires --grader')
        config = read(Path(args.config), {}) if args.config else {}
        result = grade_one(root, out, args.grader, config)
    print(json.dumps({'case': result['case_id'], 'run': result['run_id'], 'status': result['status'],
          'scores': {g: {'status': result['scores'][g]['status'], 'percent': result['scores'][g].get('percent')}
                     for g in ('gpt', 'seed')}}, ensure_ascii=False), flush=True)
    if args.mode == 'grade' and result['scores'][args.grader]['status'] != 'completed':
        return 2
    return 0

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        message = str(exc)
        for name in ('PACKY_API_KEY', 'ARK_API_KEY', 'LEGAL_BENCHMARK_CODEX_API_KEY'):
            if os.environ.get(name):
                message = message.replace(os.environ[name], '[REDACTED]')
        message = re.sub(r'(?i)(?:sk-[A-Za-z0-9_-]{16,}|ark-[A-Za-z0-9_-]{16,}|Bearer\s+[^\s\"\']+)',
                         '[REDACTED]', message)
        problem = {'status': 'pending', 'error_type': type(exc).__name__, 'detail': message[:2000],
                   'court_modified': False}
        if '--out' in sys.argv:
            try:
                save(Path(sys.argv[sys.argv.index('--out') + 1]) / 'worker_error.json', problem)
            except (OSError, IndexError):
                pass
        print('[合并评分步骤未完成] ' + json.dumps(problem, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
