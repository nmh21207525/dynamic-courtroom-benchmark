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

def hearing_label(summary):
    if 'checks' in summary:
        return 'Interface check; not a hearing round'
    detail = summary.get('procedure_completion') or summary.get('execution_completion') or {}
    rounds = detail.get('visited_rounds', [])
    expected = detail.get('expected_rounds', rounds)
    if detail.get('complete'):
        if detail.get('termination'):
            return 'Verified court-terminated prefix; visited rounds: ' + ', '.join(map(str, rounds)) + '. Unreached stages remain unvisited.'
        return 'All ' + str(len(expected)) + ' declared rounds and required stages completed'
    if detail:
        return 'Incomplete; visited rounds: ' + ', '.join(map(str, rounds))
    return 'Not verified under the declared-round protocol'


def score_table(score):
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
    for run in sorted((case / 'runs').glob('*')):
        if not run.is_dir() or not (run / 'summary.json').exists():
            continue
        s = read(run / 'summary.json', {})
        render_run(case, run)
        score = read(run / 'scores/summary.json', {})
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
    for name in ('freeze.json', 'offline_freeze.json', 'calibration_report.json', 'results.json', 'pipeline_status.json'):
        p = case / name
        if p.exists():
            body += '<details open><summary>' + escaped(name) + '</summary><pre>' + escaped(read(p)) + '</pre></details>'
    for p in (case / 'results.csv', case / 'scores' / 'results.csv', case / 'scores' / 'summary.csv'):
        if p.exists():
            body += '<p><a href="' + html.escape(p.relative_to(case).as_posix(), quote=True) + '">Download results CSV</a></p>'
    target = case / 'report.html'
    target.write_text(page(case.name + ' - experiment records', body), encoding='utf-8')
    return target
