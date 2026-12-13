#!/usr/bin/env python3
"""Score existing cases using disjoint script/model partitions; never reopen court."""
from __future__ import annotations
import argparse
import contextlib
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from full_scoring.run_all import (NAMES, RUNS, select_jobs, load_config, save, read, Tee,
                                  canonical, code_digest, case_source_digest, source_digest)
from mixed_scoring import PROTOCOL

def build_jobs(native_root, fixed_root, cases):
    jobs = []
    for case in cases:
        source = native_root / 'cases' / NAMES[case] if case in ('003', '004') else fixed_root / NAMES[case]
        jobs.extend(select_jobs(ROOT, [case], RUNS, str(source)))
    return jobs

def validate_output(out, jobs, reuse_root=None):
    protected = [ROOT / p for p in ('engines', 'full_scoring', 'mixed_scoring', 'docs', 'provenance')]
    protected.extend(Path(j['case_root']) for j in jobs)
    if reuse_root:
        protected.append(Path(reuse_root))
    if out == ROOT or ROOT.is_relative_to(out):
        raise ValueError('输出目录不能覆盖评分工程根目录')
    for path in protected:
        path = path.resolve()
        if out.is_relative_to(path) or path.is_relative_to(out):
            raise ValueError('新合并结果必须与原案件、全量结果及代码分开放置')
    if out.exists() and any(out.iterdir()) and not (out / 'mixed_manifest.json').is_file():
        raise ValueError('非空输出目录不属于本合并协议；请换一个新的 --out')

def freeze(out, jobs, config, reuse_root):
    extra = [ROOT / 'run_mixed.py', *sorted((ROOT / 'mixed_scoring').glob('*.py'))]
    identity = {'protocol': PROTOCOL, 'jobs': jobs,
                'source_fingerprints': {j['case_id'] + '/' + j['run_id']:
                    {'case': case_source_digest(Path(j['case_root'])), 'run': source_digest(Path(j['run_dir']))}
                    for j in jobs},
                'base_code_sha256': code_digest(ROOT),
                'mixed_code_sha256': hashlib.sha256(canonical([
                    [str(p.relative_to(ROOT)), hashlib.sha256(p.read_bytes()).hexdigest()] for p in extra]).encode()).hexdigest(),
                'providers': {k: config.get(k) for k in ('packy_base_url', 'ark_base_url')},
                'reuse_full_root': str(reuse_root) if reuse_root else None,
                'method': 'disjoint_item_merge_no_extra_severe_error_percentage_penalty',
                'scope': 'retrospective_rescoring_no_new_court'}
    path = out / 'mixed_manifest.json'
    if path.exists() and read(path) != identity:
        raise ValueError('来源、规则、接入地址或复用设置已改变；请使用新的 --out')
    if not path.exists():
        save(path, identity)

def command(job, out, args, mode, config_path=None, grader=None):
    folder = out / job['case_id'] / job['run_id']
    cmd = [sys.executable, '-u', '-B', str(ROOT / 'mixed_scoring/worker.py'), mode,
           '--project-root', str(ROOT), '--out', str(folder)]
    if mode == 'prepare':
        cmd += ['--case', job['case_id'], '--case-root', job['case_root'], '--run-dir', job['run_dir']]
        if args.reuse_full_root and not args.no_reuse_full:
            cmd += ['--reuse-full-root', str(Path(args.reuse_full_root).expanduser().resolve())]
    else:
        cmd += ['--grader', grader, '--config', str(config_path)]
    return cmd

def invoke(cmd, env):
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, env=env, bufsize=1) as proc:
        for line in proc.stdout:
            print(line, end='', flush=True)
        return proc.wait()

def refresh(out, jobs):
    from mixed_scoring.report import write_matrix_report
    summaries = []
    for job in jobs:
        raw = read(out / job['case_id'] / job['run_id'] / 'summary.json')
        if raw:
            summaries.append(raw)
    write_matrix_report(out, summaries)
    return summaries

def pending_graders(summaries):
    return {g for s in summaries for g in ('gpt', 'seed') if s['scores'][g]['status'] != 'completed'}

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--native-root', default='/srv/example-user/legal_senior_003_004_v2_runner')
    p.add_argument('--fixed-root', default='/srv/example-user/legal_senior_3round_fixed_v1')
    p.add_argument('--cases', nargs='+', choices=list(NAMES), default=list(NAMES))
    p.add_argument('--out', default=str(ROOT / 'mixed_results/v1'))
    p.add_argument('--config')
    p.add_argument('--codex-executable')
    p.add_argument('--run', '--online', action='store_true', help='仅对缺失的模型负责项目调用模型')
    p.add_argument('--prompt-keys', action='store_true')
    p.add_argument('--reuse-full-root', default='/srv/example-user/legal_full_scoring_lite/full_results/existing_v1')
    p.add_argument('--no-reuse-full', action='store_true', help='禁用从已完成全量评审中提取项目，使用独立新输出')
    args = p.parse_args(argv)
    if len(args.cases) != len(set(args.cases)):
        p.error('案件不能重复')
    jobs = build_jobs(Path(args.native_root).expanduser().resolve(),
                      Path(args.fixed_root).expanduser().resolve(), args.cases)
    out = Path(args.out).expanduser().resolve()
    reuse_root = Path(args.reuse_full_root).expanduser().resolve() if args.reuse_full_root and not args.no_reuse_full else None
    validate_output(out, jobs, reuse_root)
    config = load_config(ROOT, args.config)
    if args.codex_executable:
        config['codex_executable'] = str(Path(args.codex_executable).expanduser().resolve())
    env = os.environ.copy(); env['PYTHONDONTWRITEBYTECODE'] = '1'
    for key, name in [('packy_base_url', 'PACKY_BASE_URL'), ('ark_base_url', 'ARK_BASE_URL')]:
        if env.get(name):
            config[key] = env[name]
    out.mkdir(parents=True, exist_ok=True)
    with (out / '.mixed.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('此输出目录已有合并评分进程运行') from None
        freeze(out, jobs, config, reuse_root)
        with (out / 'terminal.log').open('a', encoding='utf-8') as log:
            with contextlib.redirect_stdout(Tee(sys.stdout, log)), contextlib.redirect_stderr(Tee(sys.stderr, log)):
                print('[合并协议] 脚本项与模型项互斥，每项只计一次；不重新开庭。', flush=True)
                print('[输出] ' + str(out), flush=True)
                for job in jobs:
                    rc = invoke(command(job, out, args, 'prepare'), env)
                    refresh(out, jobs)
                    if rc:
                        raise RuntimeError('离线核验未完成：' + job['case_id'] + '/' + job['run_id'] + '；尚未开始本轮模型请求')
                summaries = refresh(out, jobs)
                needed = pending_graders(summaries)
                if args.run and needed:
                    if 'gpt' in needed:
                        exe = config.get('codex_executable') or env.get('CODEX_EXECUTABLE') or shutil.which('codex')
                        if not exe or not shutil.which(exe):
                            raise ValueError('请用 --codex-executable 指定已有官方Codex可执行文件')
                        config['codex_executable'] = exe
                    for grader, label, var in [('gpt', 'Packy / GPT', 'PACKY_API_KEY'), ('seed', 'Ark / Seed', 'ARK_API_KEY')]:
                        if grader not in needed:
                            continue
                        if args.prompt_keys:
                            env[var] = getpass.getpass(label + ' API key（隐藏，仅本进程）: ').strip()
                        if not env.get(var):
                            raise ValueError('缺少' + var + '；请使用 --prompt-keys')
                    config_path = out / 'transport_config.json'; save(config_path, config)
                    for job in jobs:
                        for grader in ('gpt', 'seed'):
                            current = read(out / job['case_id'] / job['run_id'] / 'combined.json')
                            if current['scores'][grader]['status'] == 'completed':
                                continue
                            print('[补评模型负责项目] ' + job['case_id'] + ' / ' + job['run_id'] + ' / ' + grader, flush=True)
                            rc = invoke(command(job, out, args, 'grade', config_path, grader), env)
                            refresh(out, jobs)
                            if rc:
                                print('[保留待定] 本评分尚未完成；已接受项目保存，继续其他记录。', flush=True)
                summaries = refresh(out, jobs)
                complete = sum(s['status'] == 'completed' for s in summaries)
                if not args.run and complete < len(jobs):
                    print('[离线完成] 尚缺的模型部分保留待定；加 --run --prompt-keys 才调用模型。', flush=True)
                print('[汇总] ' + str(complete) + '/' + str(len(jobs)) + '条轨迹的两份合并成绩完成。', flush=True)
                print('[报告] ' + str(out / 'report.html'), flush=True)
                print('[CSV] ' + str(out / 'results.csv'), flush=True)
                return 0 if not args.run or complete == len(jobs) else 2

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        print('[合并评分停止] ' + str(exc), file=sys.stderr)
        raise SystemExit(2)
