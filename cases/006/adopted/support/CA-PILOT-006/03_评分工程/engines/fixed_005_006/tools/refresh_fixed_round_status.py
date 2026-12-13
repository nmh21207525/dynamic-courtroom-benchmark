#!/usr/bin/env python3
"""Verify fixed-round results, repair a display alias, and list grader issues.

No model calls. Only derived run summaries and HTML are written; score files,
court records, case assets, engine code and freeze records remain unchanged.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib
import json
from pathlib import Path
import sys

RUNS = ('calibration_reference', 'calibration_weak', 'gpt_r1', 'gpt_r2', 'seed_r1', 'seed_r2')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def atomic(path, data):
    tmp = path.with_name(path.name + '.status-fix.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def refresh(root, case_name='006_Wilson'):
    root = Path(root).resolve()
    if case_name not in ('005_Williams', '006_Wilson'):
        raise RuntimeError('不支持的案件目录')
    case = root / case_name
    if not (root / 'engine/world.py').is_file() or not (case / 'world').is_dir():
        raise RuntimeError('请指定固定三轮版本的项目根目录')
    sys.path.insert(0, str(root))
    from engine.world import World, EXECUTION_PROTOCOL
    from engine.journal import Journal
    from reporting import render_case
    from engine.llm import redact
    if EXECUTION_PROTOCOL != 'fixed-three-round-v1':
        raise RuntimeError('执行协议不匹配；未修改文件')
    with (case / '.run.lock').open('a') as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('案件仍在运行，请完成后执行；未修改文件') from None
        world = World(case / 'world')
        updates, rows = [], []
        # Validate all six first. A missing/inconsistent run leaves every file intact.
        for name in RUNS:
            run = case / 'runs' / name
            required = ('summary.json', 'state.json', 'author_events.jsonl', 'scores/summary.json')
            if any(not (run / p).is_file() for p in required):
                raise RuntimeError(name + '：运行记录不完整；未修改文件')
            summary = read(run / 'summary.json')
            state, score = read(run / 'state.json'), read(run / 'scores/summary.json')
            journal = Journal(run / 'author_events.jsonl')
            if not journal.verify():
                raise RuntimeError(name + '：事件日志哈希校验失败；未修改文件')
            completion = world.execution_completion(state, journal.entries)
            if not completion['complete'] or summary.get('status') != 'completed':
                raise RuntimeError(name + '：未完成固定三轮，不能修成完成状态')
            if score.get('scripted_status') != 'completed':
                raise RuntimeError(name + '：脚本主分未完成；未修改文件')
            recorded = summary.get('procedure_completion') or summary.get('execution_completion')
            if recorded != completion or score.get('execution_completion') != completion:
                raise RuntimeError(name + '：已保存的完整性检查与现有轨迹不一致；未修改文件')
            updates.append((run / 'summary.json', {**summary, 'execution_completion': completion}))
            pending = {}
            for grader in ('gpt', 'seed'):
                p = run / 'scores' / ('grader_' + grader + '.json')
                result = read(p) if p.exists() else {'status': 'missing_file'}
                if result.get('status') != 'completed':
                    pending[grader] = {k: result.get(k) for k in
                                      ('status', 'error_type', 'error_code', 'detail', 'validation_issues')}
            rows.append({'run': name, 'visited_rounds': completion['visited_rounds'],
                         'all_required_stages_completed': True, 'scripted_pct': score.get('scripted_pct'),
                         'quality_status': score.get('quality_status'), 'pending_graders': pending})
        changed = 0
        for path, updated in updates:
            old = path.read_bytes()
            if read(path).get('execution_completion') == updated['execution_completion']:
                continue
            backup = path.with_name('summary.before-status-alias-' + hashlib.sha256(old).hexdigest()[:12] + '.json')
            if not backup.exists():
                backup.write_bytes(old)
            atomic(path, updated)
            changed += 1
        report = render_case(case)
        freeze = read(case / 'freeze.json') if (case / 'freeze.json').exists() else {}
        result = {'status': 'verified_and_report_refreshed', 'model_calls': 0,
                  'summary_aliases_added': changed, 'runs': rows,
                  'calibration': {k: freeze.get(k) for k in
                                  ('calibration_status', 'reference_verdict', 'weak_verdict', 'warnings')},
                  'scores_changed': False, 'report': str(report)}
        print(redact(json.dumps(result, ensure_ascii=False, indent=2)))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--case', choices=('005', '006'), default='006')
    args = parser.parse_args()
    refresh(args.project_root, {'005': '005_Williams', '006': '006_Wilson'}[args.case])


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('核验未通过：' + str(exc), file=sys.stderr)
        raise SystemExit(2)
