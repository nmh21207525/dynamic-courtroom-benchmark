"""Local HTML views of saved results; does not call models or change scores."""
from __future__ import annotations

import html
import json
from pathlib import Path


def read(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def escaped(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    return html.escape(value)


def page(title, body):
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' + escaped(title) + '</title><style>body{max-width:1120px;margin:32px auto;padding:0 20px;font:16px/1.7 system-ui,sans-serif;color:#17283c;background:#fafbfd}h1{font-size:26px}h2{font-size:20px}table{border-collapse:collapse;width:100%;background:white}th,td{border:1px solid #dce2e8;padding:9px;text-align:left;vertical-align:top}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.6 monospace}details{padding:12px;margin:10px 0;background:white;border:1px solid #dce2e8;border-radius:6px}a{color:#075da6}.muted{color:#526172}.event{margin:12px 0;padding:14px;background:white;border-left:4px solid #4b7898}.metadata{font-size:13px;color:#526172}</style><h1>' + escaped(title) + '</h1>' + body + '</html>'


def percent(value):
    return f'{value:.2f}%' if type(value) in (int, float) else '待定'


def hearing_label(summary):
    if "checks" in summary:
        return "接口检查，不计庭审轮次"
    detail = summary.get("execution_completion") or {}
    rounds = detail.get("visited_rounds", [])
    if detail.get("complete"):
        return "三轮及全部必经阶段已完成"
    if detail:
        return "未完成；已进入轮次：" + ", ".join(map(str, rounds))
    return "未按固定三轮协议核验"


def score_table(score):
    from scoring.grade import SCORING_PROTOCOL
    if 'scripted_status' not in score or score.get('protocol') != SCORING_PROTOCOL:
        return '<p>旧协议记录，未按当前主分／质量分口径重算。</p>'
    rows=[('脚本主分',percent(score.get('scripted_pct')),score.get('scripted_status')),
          ('GPT 质量分（另列）',percent(score.get('quality_gpt_percent')),score.get('quality_model_graders',{}).get('gpt',{}).get('status','pending')),
          ('Seed 质量分（另列）',percent(score.get('quality_seed_percent')),score.get('quality_model_graders',{}).get('seed',{}).get('status','pending')),
          ('双模型质量均值（另列）',percent(score.get('quality_mean_percent')),score.get('quality_status'))]
    body='<p><b>脚本主分与模型质量分独立。模型分数及意见不会改变主分或校准分数。</b></p>'
    body+='<table><tr><th>指标</th><th>得分</th><th>状态</th></tr>'
    body+=''.join('<tr>'+''.join('<td>'+escaped(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</table>'
    body+='<p class="muted">主分按固定的本地可执行规则判断；其中质量相关项目为规则代理，不等于对全部法律语义的认证。详细模型评语用于另列质量分析。</p>'
    return body


def render_run(case, run):
    case, run = Path(case), Path(run)
    summary = read(run / "summary.json", {})
    state = read(run / "state.json", {})
    if not state:
        state = read(run / "engine_state.json", {})
    body = '<p class="muted">开发者完整回放，可能包含角色私有记录。此页面不作为律师输入。评分与模拟裁决分别保存；离线结果不能作为模型成绩。</p>'
    body += '<details open><summary>运行信息</summary><pre>' + escaped(summary) + '</pre></details>'
    body += '<p><b>庭审完整性：</b>' + escaped(hearing_label(summary)) + '</p>'
    for p in (run / "scores" / "summary.json", case / "scores" / run.name / "summary.json", case / "scores" / run.name / "score_summary.json"):
        if p.exists():
            score=read(p)
            body += score_table(score)
            body += '<details><summary>评分记录与规则信息</summary><pre>' + escaped(score) + '</pre></details>'
            break
    p = run / "author_events.jsonl"
    entries = [json.loads(s) for s in p.read_text(encoding="utf-8").splitlines() if s.strip()] if p.exists() else []
    body += '<h2>庭审记录（' + str(len(entries)) + ' 条）</h2>'
    for e in entries:
        label = ' · '.join(str(e.get(k, '')) for k in ('seq', 'stage_id', 'round', 'actor', 'kind'))
        body += '<div class="event"><b>' + escaped(label) + '</b><pre>' + escaped(e.get('text', '')) + '</pre><div class="metadata">可见角色：' + escaped(e.get('audience', [])) + '　来源：' + escaped(e.get('references', [])) + '</div>'
        if e.get('meta'):
            body += '<details><summary>事件详情</summary><pre>' + escaped(e['meta']) + '</pre></details>'
        body += '</div>'
    if state:
        body += '<details><summary>保存的状态</summary><pre>' + escaped(state) + '</pre></details>'
    target = run / 'replay.html'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page(case.name + ' / ' + run.name, body), encoding='utf-8')
    return target


def render_case(case):
    case = Path(case)
    rows = []
    for run in sorted((case / 'runs').glob('*')):
        if not run.is_dir() or not (run / 'summary.json').exists():
            continue
        s = read(run / 'summary.json', {})
        render_run(case, run)
        score=read(run/'scores/summary.json',{})
        from scoring.grade import SCORING_PROTOCOL
        if score.get('protocol') != SCORING_PROTOCOL:
            score = {}
        preflight = "checks" in s
        marks = ['不评分'] * 3 if preflight else [percent(score.get(k)) for k in ('scripted_pct', 'quality_gpt_percent', 'quality_seed_percent')]
        rows.append('<tr><td>' + escaped(run.name) + '</td><td>' + escaped(s.get('status', s.get('stage', 'unknown'))) + '</td><td>' + escaped(s.get('mode', 'mock' if s.get('mock') else 'live')) + '</td><td>' + escaped(hearing_label(s)) + '</td>' + ''.join('<td>' + escaped(v) + '</td>' for v in marks) + '<td>' + escaped('不适用' if preflight else score.get('quality_status','pending')) + '</td><td><a href="runs/' + html.escape(run.name, quote=True) + '/replay.html">查看完整回放</a></td></tr>')
    body = '<p>固定三轮协议：前期终局申请保留至第三轮最终节点处理；证据和异议裁定即时生效。这是基准任务流程，不表示复原历史开庭日程。</p><p>参考／弱路径按脚本主分校准。双模型质量评分单独报告，不与主分混合；待定不是0分。不同版本结果不合并，离线结果不能作为模型成绩。</p><table><tr><th>运行</th><th>状态</th><th>模式</th><th>庭审完整性</th><th>脚本主分</th><th>GPT质量分</th><th>Seed质量分</th><th>质量状态</th><th>回放</th></tr>' + ''.join(rows) + '</table>'
    for name in ('freeze.json', 'offline_freeze.json', 'calibration_report.json', 'results.json', 'pipeline_status.json'):
        p = case / name
        if p.exists():
            body += '<details open><summary>' + escaped(name) + '</summary><pre>' + escaped(read(p)) + '</pre></details>'
    for p in (case / 'results.csv', case / 'scores' / 'results.csv', case / 'scores' / 'summary.csv'):
        if p.exists():
            body += '<p><a href="' + html.escape(p.relative_to(case).as_posix(), quote=True) + '">下载结果 CSV</a></p>'
    target = case / 'report.html'
    target.write_text(page(case.name + ' · 实验记录', body), encoding='utf-8')
    return target
