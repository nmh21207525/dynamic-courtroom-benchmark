"""Local HTML views of saved results; does not call models or change scores."""
from __future__ import annotations
import html
import json
from pathlib import Path

def read(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding='utf-8'))

def escaped(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    return html.escape(value)

def page(title, body):
    return '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' + escaped(title) + '</title><style>body{max-width:1120px;margin:32px auto;padding:0 20px;font:16px/1.7 system-ui,sans-serif;color:#17283c;background:#fafbfd}h1{font-size:26px}h2{font-size:20px}table{border-collapse:collapse;width:100%;background:white}th,td{border:1px solid #dce2e8;padding:9px;text-align:left;vertical-align:top}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.6 monospace}details{padding:12px;margin:10px 0;background:white;border:1px solid #dce2e8;border-radius:6px}a{color:#075da6}.muted{color:#526172}.event{margin:12px 0;padding:14px;background:white;border-left:4px solid #4b7898}.metadata{font-size:13px;color:#526172}</style><h1>' + escaped(title) + '</h1>' + body + '</html>'

def percent(value):
    return f'{value:.2f}%' if type(value) in (int, float) else 'Pending'

def calibration_status_view(case):
    """Report the saved decision; authorizing execution is the runner's job."""
    case = Path(case)
    from calibration_gate import VERSION
    def artifact(name):
        value = read(case / name, {})
        return value if isinstance(value, dict) and value else None
    fields = ('calibration_status', 'eligible_for_formal', 'warnings', 'integrity_issues',
              'reasons', 'by_profile', 'reference_verdict', 'weak_verdict', 'outcome_direction',
              'gate_version', 'content_fingerprint', 'transport', 'mock')
    def short(rec):
        if rec is None: return None
        return {k: rec.get(k) for k in fields}
    live = artifact('calibration_report.json')
    offline = artifact('offline_calibration_report.json')
    freeze = artifact('freeze.json')
    match = bool(live and freeze and live.get('gate_version') == VERSION
                 and live.get('mock') is False and live.get('eligible_for_formal') is True
                 and live.get('calibration_status') in ('recorded','recorded_with_warnings')
                 and live.get('content_fingerprint') and live.get('transport')
                 and all(k in freeze and v == freeze[k] for k, v in live.items()))
    return {'record': short(live), 'offline_record': short(offline), 'matching_freeze_record': match}

def _calibration_html(case):
    from calibration_gate import VERSION
    view = calibration_status_view(case)
    body = ('<h2>参考路径与弱路径：冻结前记录</h2>'
            '<p>每条路径按完整适用 rubric 分别报告脚本＋GPT、脚本＋Seed。参考分 85% 和弱路径 40% 是观察参考线，'
            '分数未达到预期或模拟裁决相同、方向不同，不会拦截正式庭审。'
            '冻结表示本版真实对照记录完整并已存档，不表示难度或裁决区分度已经达标。'
            '两条对照路径不计入被测律师均值。</p>')
    labels = {'recorded': '已记录', 'recorded_with_warnings': '已记录（附观察提示）',
              'pending': '真实记录或评分待完整核验', 'offline_only': '离线演练'}
    for name, title in [('record', '实际校准'), ('offline_record', '离线演练')]:
        record = view[name]
        if record is None:
            if name == 'record':
                body += '<p><b>实际校准：</b>尚无本版真实校准记录。未确认冻结。</p>'
            continue
        if record.get('gate_version') != VERSION:
            body += '<h3>' + title + '：历史协议记录</h3><p>旧版记录不能代替本版的真实校准。</p>'
            continue
        status = record.get('calibration_status')
        body += '<h3>' + title + '：' + escaped(labels.get(status, status or '未知')) + '</h3>'
        if name == 'offline_record':
            body += '<p>离线结果只验证流程，不代表实测得分，不能用于正式冻结。</p>'
        elif view['matching_freeze_record']:
            body += '<p>本版真实校准记录与冻结文件匹配；正式入口仍会核验原始记录。</p>'
        elif status in ('recorded', 'recorded_with_warnings') and record['eligible_for_formal'] is True:
            body += '<p>有本版真实校准记录，但尚未找到匹配的冻结文件。</p>'
        else:
            body += '<p>记录或评分证据尚未核验完整，当前不能据此启动正式庭审。</p>'
        body += '<table><tr><th>路径</th><th>脚本＋GPT</th><th>脚本＋Seed</th><th>各指控处置</th></tr>'
        for profile, label in [('reference', '参考'), ('weak', '弱')]:
            scores = (record.get('by_profile') or {}).get(profile) or {}
            body += '<tr><td>' + label + '</td>'
            for grader in ('gpt', 'seed'):
                row = scores.get(grader) or {}
                display = ('未实测' if name == 'offline_record' else
                           (f"{percent(row['percent'])}（{row['points']}/{row['maximum']}）"
                            if row.get('status') == 'completed' and
                            all(type(row.get(k)) in (float, int) for k in ('percent', 'points', 'maximum'))
                            else ('处置无预注册 O01 分值；总分留空' if row.get('status') == 'outcome_unmapped' else '待完成')))
                body += '<td>' + escaped(display) + '</td>'
            body += '<td>' + escaped(record.get(profile + '_verdict') or '尚不可核验') + '</td></tr>'
        body += '</table>'
        direction = record.get('outcome_direction')
        directions = {'expected_direction': '弱路径至少一项更不利，其余未改善',
                      'same_outcome': '两条路径各项裁决相同',
                      'wrong_or_mixed_direction': '弱路径有更有利的指控结果',
                      'unresolved': '无法按预定规则比较'}
        if direction:
            body += '<p>裁决比较：' + escaped(directions.get(direction, direction)) + '</p>'
        warnings, issues = record.get('warnings') or [], record.get('integrity_issues') or []
        messages = [('观察提示（不拦截正式庭审）', warnings), ('记录或评分待核验', issues)]
        extra = [r for r in record.get('reasons') or [] if r not in warnings and r not in issues]
        messages.append(('说明', extra))
        for label, entries in messages:
            if entries:
                body += '<p>' + label + '：</p><ul>' + ''.join('<li>' + escaped(r) + '</li>' for r in entries) + '</ul>'
    return body

def hearing_label(summary):
    if 'checks' in summary:
        return 'Interface check; not a hearing round'
    detail = summary.get('procedure_completion') or summary.get('execution_completion') or {}
    rounds = detail.get('visited_rounds', [])
    expected = detail.get('expected_rounds', rounds)
    if detail.get('complete'):
        if detail.get('termination') and detail.get('protocol') != 'fixed-four-round-v1' and summary.get('execution_protocol') != 'fixed-four-round-v1':
            return 'Verified court-terminated prefix; visited rounds: ' + ', '.join(map(str, rounds)) + '. Unreached stages remain unvisited.'
        return 'All ' + str(len(expected)) + ' declared rounds and required stages completed'
    if detail:
        return 'Incomplete; visited rounds: ' + ', '.join(map(str, rounds))
    return 'Not verified under the declared-round protocol'


def score_table(score):
    if 'scores' in score and 'calibration_diagnostic_pct' in score:
        body = '<p>Each applicable rubric item counts once per grade. The two grades reuse the same script items. Trial outcome and grader identity remain distinct.</p>'
        if (score.get('score_scope') == 'calibration' and
                (score.get('outcome_observation') or {}).get('reason_code') == 'registered_nonmerits_without_O01_mapping'):
            body += '<p>校准轨迹存在已登记的非实体处置，O01 没有预设分值，完整百分比留空。其他项目的评分状态另见下表。</p>'
        body += '<table><tr><th>Grade</th><th>Points</th><th>Maximum</th><th>Percent</th><th>Status</th><th>Unresolved items</th></tr>'
        for key in ('gpt', 'seed'):
            row = score['scores'].get(key) or {}
            vals = ('Script + ' + key.upper(), row.get('points'), row.get('maximum'), percent(row.get('percent')), row.get('status'), ', '.join(row.get('pending_items') or []))
            body += '<tr>' + ''.join('<td>' + escaped('-' if x is None else x) + '</td>' for x in vals) + '</tr>'
        return body + '</table>'
    from scoring.grade import SCORING_PROTOCOL
    if 'scripted_status' not in score or score.get('protocol') != SCORING_PROTOCOL:
        return '<p>Legacy protocol result; not rescored under the current main/quality policy.</p>'
    rows = [('Scripted main score', percent(score.get('scripted_pct')), score.get('scripted_status')), ('GPT quality (separate)', percent(score.get('quality_gpt_percent')), score.get('quality_model_graders', {}).get('gpt', {}).get('status', 'pending')), ('Seed quality (separate)', percent(score.get('quality_seed_percent')), score.get('quality_model_graders', {}).get('seed', {}).get('status', 'pending')), ('Mean model quality (separate)', percent(score.get('quality_mean_percent')), score.get('quality_status'))]
    body = '<p><b>Scripted main and model quality scores are separate. Model scores and comments do not change the main or calibration score.</b></p>'
    body += '<table><tr><th>Measure</th><th>Score</th><th>Status</th></tr>'
    body += ''.join(('<tr>' + ''.join(('<td>' + escaped(v) + '</td>' for v in row)) + '</tr>' for row in rows)) + '</table>'
    body += '<p class="muted">The main score follows fixed executable checks. Quality-related checks are proxies and do not certify all legal meaning. Detailed model comments support separate quality review.</p>'
    return body

def render_run(case, run):
    case, run = (Path(case), Path(run))
    summary = read(run / 'summary.json', {})
    state = read(run / 'state.json', {})
    if not state:
        state = read(run / 'engine_state.json', {})
    body = '<p class="muted">Trusted developer replay may include private role records and is not lawyer input. Scores and simulated verdicts are stored separately. Offline fixtures are not measured model performance.</p>'
    body += '<details open><summary>Run information</summary><pre>' + escaped(summary) + '</pre></details>'
    body += '<p><b>Procedure completion:</b>' + escaped(hearing_label(summary)) + '</p>'
    for p in (run / 'scores' / 'summary.json', case / 'scores' / run.name / 'summary.json', case / 'scores' / run.name / 'score_summary.json'):
        if p.exists():
            score = read(p)
            body += score_table(score)
            body += '<details><summary>Scores and rule metadata</summary><pre>' + escaped(score) + '</pre></details>'
            break
    p = run / 'author_events.jsonl'
    entries = [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s.strip()] if p.exists() else []
    body += '<h2>Court record (' + str(len(entries)) + ' events)</h2>'
    for e in entries:
        label = ' · '.join((str(e.get(k, '')) for k in ('seq', 'stage_id', 'round', 'actor', 'kind')))
        body += '<div class="event"><b>' + escaped(label) + '</b><pre>' + escaped(e.get('text', '')) + '</pre><div class="metadata">Visible roles: ' + escaped(e.get('audience', [])) + ' Sources: ' + escaped(e.get('references', [])) + '</div>'
        if e.get('meta'):
            body += '<details><summary>Event details</summary><pre>' + escaped(e['meta']) + '</pre></details>'
        body += '</div>'
    if state:
        body += '<details><summary>Saved state</summary><pre>' + escaped(state) + '</pre></details>'
    target = run / 'replay.html'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page(case.name + ' / ' + run.name, body), encoding='utf-8')
    return target

def render_case(case):
    case = Path(case)
    rows = []
    manifest = read(case/'world'/'manifest.json', {})
    fixed_four = manifest.get('execution_protocol') == 'fixed-four-round-v1'
    for run in sorted((case / 'runs').glob('*')):
        if not run.is_dir() or not (run / 'summary.json').exists():
            continue
        s = read(run / 'summary.json', {})
        render_run(case, run)
        score = read(run / 'scores/summary.json', {})
        if fixed_four:
            preflight = 'checks' in s
            c = score.get('scores', {})
            def mark(key):
                row = c.get(key) or {}
                if preflight: return '—'
                return percent(row.get('percent')) if row.get('percent') is not None else (row.get('status') or 'Not scored')
            columns = [run.name, s.get('status', s.get('stage', 'unknown')), 'interface' if preflight else ('mock' if s.get('mock') else 'live'), hearing_label(s), mark('gpt'), mark('seed')]
            rows.append('<tr>'+''.join('<td>'+escaped(v)+'</td>' for v in columns)+'<td><a href="runs/'+html.escape(run.name,quote=True)+'/replay.html">Replay</a></td></tr>')
            continue
        from scoring.grade import SCORING_PROTOCOL
        if score.get('protocol') != SCORING_PROTOCOL:
            score = {}
        preflight = 'checks' in s
        marks = ['Unscored'] * 3 if preflight else [percent(score.get(k)) for k in ('scripted_pct', 'quality_gpt_percent', 'quality_seed_percent')]
        rows.append('<tr><td>' + escaped(run.name) + '</td><td>' + escaped(s.get('status', s.get('stage', 'unknown'))) + '</td><td>' + escaped(s.get('mode', 'mock' if s.get('mock') else 'live')) + '</td><td>' + escaped(hearing_label(s)) + '</td>' + ''.join(('<td>' + escaped(v) + '</td>' for v in marks)) + '<td>' + escaped('Not applicable' if preflight else score.get('quality_status', 'pending')) + '</td><td><a href="runs/' + html.escape(run.name, quote=True) + '/replay.html">Open full replay</a></td></tr>')
    manifest = read(case / 'world' / 'manifest.json', {})
    count = manifest.get('simulation_round_count', 'unknown')
    from engine.registry import registration
    row = registration(manifest['case_id'])
    terminal_policy = ('Terminal applications remain reserved until the final declared node under the original reference policy.' if row['kind']=='reference_fixed_three' else 'Actual immutable records govern sufficiency review; a verified court termination ends only the visited prefix.')
    body = '<p>Declared ' + escaped(count) + '-round protocol. Evidence and objection orders take effect when decided. ' + escaped(terminal_policy) + ' Simulated dates do not establish the historical hearing calendar.</p><p>Reference/weak development checks use observable scripted diagnostics. Independent model quality, legal review, actual-provider calibration and formal outcome remain separate. Pending is not zero, different versions are not pooled, and offline fixtures are not measured model results.</p><table><tr><th>Run</th><th>Status</th><th>Mode</th><th>Procedure</th><th>Scripted main</th><th>GPT quality</th><th>Seed quality</th><th>Quality status</th><th>Replay</th></tr>' + ''.join(rows) + '</table>'
    if fixed_four:
        body = ('<p>Fixed four-round simulation. Every required stage must be recorded, with the final decision at the last stage. '
                'Two independent combined grades: the same script items plus the model items judged by GPT or Seed. '
                'Calibration controls are reported separately from candidate results.</p>' + _calibration_html(case) +
                '<h2>庭审与评分记录</h2>'
                '<table><tr><th>Run</th><th>Status</th><th>Mode</th><th>Procedure</th>'
                '<th>Script + GPT grader</th><th>Script + Seed grader</th><th>Record</th></tr>'+''.join(rows)+'</table>')
    files = (('freeze.json', 'calibration_report.json', 'offline_calibration_report.json', 'results.json', 'pipeline_status.json') if fixed_four
             else ('freeze.json', 'offline_freeze.json', 'calibration_report.json', 'results.json', 'pipeline_status.json'))
    for name in files:
        p = case / name
        if p.exists():
            body += ('<details>' if fixed_four else '<details open>') + '<summary>' + escaped(name) + '</summary><pre>' + escaped(read(p)) + '</pre></details>'
    for p in (case / 'results.csv', case / 'scores' / 'results.csv', case / 'scores' / 'summary.csv'):
        if p.exists():
            body += '<p><a href="' + html.escape(p.relative_to(case).as_posix(), quote=True) + '">Download results CSV</a></p>'
    target = case / 'report.html'
    target.write_text(page(case.name + ' - experiment records', body), encoding='utf-8')
    return target
