"""Read-only reports for a mutually exclusive script/model rubric partition."""
from __future__ import annotations

import csv
import html
import json
import math
from pathlib import Path
import re

from . import PROTOCOL

LABELS = {'gpt': '脚本＋GPT评分器', 'seed': '脚本＋Seed评分器'}
SOURCE_LABELS = {
    'full_review_projection': '从已完成的全量评审提取模型负责项目；未重新进行子集评审',
    'model_subset_review': '仅对模型负责项目进行内容评审',
    'not_started': '尚未取得模型评分',
    'rejected': '已有模型结果未通过来源或项目核验',
}
STYLE = """body{font-family:system-ui,-apple-system,sans-serif;margin:0;padding:28px;background:#f4f7fa;color:#183044}main{max-width:1450px;margin:auto}h1{font-size:26px}h2{font-size:19px;margin-top:28px}p,li{line-height:1.65}.notice{padding:13px 17px;background:#fff3d6;border-left:4px solid #b88016;margin:16px 0}.cards{display:grid;grid-template-columns:1fr 1fr;gap:15px}.card{background:white;border:1px solid #d8e3eb;border-radius:8px;padding:17px}.score{font-size:29px;font-weight:700}.scroll{overflow:auto;background:white}table{border-collapse:collapse;width:100%;font-size:14px}th,td{border-bottom:1px solid #dce5ec;padding:11px;vertical-align:top;text-align:left}th{background:#e5edf3;white-space:nowrap}td.item{min-width:230px}td.rating{min-width:250px;max-width:420px}small,.muted{color:#607382}a{color:#165b8c}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eff3f7;padding:8px}details{margin-top:7px}.badge{display:inline-block;padding:2px 6px;background:#e9eff4;border-radius:4px;font-size:12px}.pending{color:#986300}@media(max-width:700px){body{padding:12px}.cards{grid-template-columns:1fr}}"""


def _save(path, value):
    path = Path(path);path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    tmp.replace(path)


def _text(value):
    if value is None:return ''
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _e(value):return html.escape(_text(value), quote=True)
def _percent(value):return '待定' if value is None else f'{value:.2f}%'


def _page(title, body):
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>'+_e(title)+'</title><style>'+STYLE+'</style><main>'+body+'</main></html>'


def _canonical(combined):
    if combined.get('protocol') != PROTOCOL:raise ValueError('不能把其他评分协议当作分项合并成绩。')
    if not combined.get('case_id') or not combined.get('run_id'):raise ValueError('缺少案件或运行标识。')
    items = combined.get('items')
    if not isinstance(items, list) or not items:raise ValueError('缺少完整rubric清单。')
    expected = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id'] or item['id'] in expected:
            raise ValueError('完整rubric存在非法或重复项目。')
        expected.add(item['id'])
        if item.get('applicable') is not None and type(item.get('applicable')) is not bool:raise ValueError('适用性必须由程序确定。')
        if item.get('maximum', 2) != 2:raise ValueError('当前协议每项满分必须为2。')
    mapping = combined.get('mapping', {})
    script = mapping.get('script_ids', []);model = mapping.get('model_ids', [])
    if not isinstance(script, list) or not isinstance(model, list):raise ValueError('项目归属必须是列表。')
    if len(set(script)) != len(script) or len(set(model)) != len(model):raise ValueError('项目归属重复。')
    if set(script) & set(model) or set(script) | set(model) != expected:raise ValueError('脚本项与模型项必须互斥且覆盖全部rubric。')
    return items, set(script), set(model)


def _normalize(combined, grader, items, script_ids):
    raw = combined.get('scores', {}).get(grader, {})
    if not isinstance(raw, dict):raw = {}
    issues = []
    source_rows = raw.get('items', [])
    if not isinstance(source_rows, list):source_rows = [];issues.append('缺少逐项评分列表')
    mapped = {};duplicate = set();expected = {x['id'] for x in items}
    for r in source_rows:
        if not isinstance(r, dict) or r.get('id') not in expected:
            issues.append('存在未注册评分项');continue
        if r['id'] in mapped:duplicate.add(r['id'])
        mapped[r['id']] = r
    rows = [];earned = 0;pending = [];na = [];scored = 0
    unknown = any(x.get('applicable') is None for x in items)
    maximum = None if unknown else sum(2 for x in items if x.get('applicable') is True)
    for item in items:
        ident = item['id'];owner = 'script' if ident in script_ids else 'model'
        row_grader = 'script' if ident in script_ids else grader
        r = dict(mapped.get(ident, {}))
        row = {'id': ident, 'title': item.get('title', ident), 'source': owner, 'grader': row_grader, 'maximum': 2,
               'reason': r.get('reason', ''), 'evidence': r.get('evidence', []), 'score': None}
        if item.get('applicable') is False:
            row.update(status='not_applicable',reason=item.get('applicability_reason', '程序预定不适用'))
            na.append(ident)
        elif item.get('applicable') is None:
            row.update(status='pending',reason='程序尚未确定适用性');pending.append(ident)
        elif ident in duplicate:
            row.update(status='pending',reason='评分项目重复');pending.append(ident)
        elif (r.get('status') == 'scored' and r.get('source') == owner and r.get('grader') == row_grader
              and type(r.get('score')) is int and 0 <= r['score'] <= 2):
            row.update(status='scored',score=r['score']);earned += r['score'];scored += 1
        else:
            row.update(status='not_started' if not r or r.get('status') == 'not_started' else 'pending')
            if not row['reason']:row['reason']='缺少已通过核验的该项评分'
            pending.append(ident)
        rows.append(row)
    if duplicate:issues.append('评分项目重复：'+','.join(sorted(duplicate)))
    complete = not pending and not issues and maximum is not None and maximum > 0
    computed = 100 * earned / maximum if complete else None
    # A summary cannot override its per-item values or hide a pending source.
    if complete:
        checks = (raw.get('status') == 'completed' and raw.get('maximum') == maximum
                  and raw.get('points') == earned and type(raw.get('percent')) in (float, int)
                  and math.isfinite(raw['percent']) and abs(raw['percent'] - computed) <= .011)
        if not checks:
            complete = False;computed = None;issues.append('汇总与逐项分数或状态不一致')
    return {'label': LABELS[grader], 'status': 'completed' if complete else 'pending',
            'points': earned if complete else None, 'earned_valid_points': earned, 'maximum': maximum,
            'percent': computed, 'total_items': len(items), 'applicable_items': sum(x.get('applicable') is True for x in items),
            'scored_items': scored, 'pending_items': pending, 'na_items': na, 'validation_issues': issues,
            'items': rows}


def _validate(combined):
    items, script_ids, model_ids = _canonical(combined)
    scores = {g: _normalize(combined, g, items, script_ids) for g in ('gpt','seed')}
    gm = {x['id']: x for x in scores['gpt']['items']};sm = {x['id']: x for x in scores['seed']['items']}
    differing = [i for i in script_ids if (gm[i]['status'],gm[i]['score']) != (sm[i]['status'],sm[i]['score'])]
    if differing:
        for rating in scores.values():
            rating.update(status='pending',points=None,percent=None)
            rating['validation_issues'].append('两份成绩中的公共脚本项不同：'+','.join(sorted(differing)))
    return items, script_ids, model_ids, scores


def _kind(run):
    if str(run).startswith('calibration_'):return 'calibration', None, None
    match = re.match(r'^(gpt|seed)_r([12])(?:_|$)', str(run))
    return ('formal',match.group(1),int(match.group(2))) if match else ('other',None,None)


def _cell(row):
    if row is None:return '<span class="muted">由脚本评分，不重复计分</span>'
    status = row.get('status')
    label = 'NA · 不计分母' if status == 'not_applicable' else (str(row['score'])+'/2' if status == 'scored' else '待定')
    return '<strong>'+_e(label)+'</strong><p>'+_e(row.get('reason'))+'</p><details><summary>来源编号</summary><pre>'+_e(row.get('evidence',[]))+'</pre></details>'


def write_run_report(out, combined):
    out = Path(out);out.mkdir(parents=True, exist_ok=True)
    items, script_ids, model_ids, scores = _validate(combined)
    run_type, lawyer, repeat = _kind(combined['run_id'])
    summary = {**combined, 'scores': scores,
               'status': 'completed' if all(x['status']=='completed' for x in scores.values()) else 'pending',
               'run_type':run_type,'lawyer':lawyer,'repeat':repeat,
               'report':str((out/'report.html').resolve()),'script_item_count':len(script_ids),
               'model_item_count':len(model_ids),'total_items':len(items)}
    _save(out/'summary.json',summary)
    maps = {g:{r['id']:r for r in scores[g]['items']} for g in scores}
    csv_rows=[];html_rows=[]
    for item in items:
        ident=item['id'];is_script=ident in script_ids;g=maps['gpt'][ident];s=maps['seed'][ident]
        csv_rows.append({'id':ident,'title':item.get('title',ident),'owner':'script' if is_script else 'model',
                         'applicable':item.get('applicable'),'maximum':2,
                         'script_score':g['score'] if is_script else None,'script_status':g['status'] if is_script else '',
                         'gpt_model_score':None if is_script else g['score'],'gpt_model_status':'' if is_script else g['status'],
                         'seed_model_score':None if is_script else s['score'],'seed_model_status':'' if is_script else s['status'],
                         'script_gpt_combined_item':g['score'],'script_seed_combined_item':s['score']})
        rubric_detail='<details><summary>评分依据与适用条件</summary><pre>'+_e({k:item.get(k) for k in ('criterion','anchors','source_refs','applicability_reason')})+'</pre></details>'
        html_rows.append('<tr><td class="item"><strong>'+_e(ident)+' · '+_e(item.get('title',ident))+'</strong>'+rubric_detail+'</td><td>'+('脚本' if is_script else 'GPT、Seed分别判断')+'</td><td class="rating">'+(_cell(g) if is_script else '<span class="muted">模型负责，不采用脚本代理分</span>')+'</td><td class="rating">'+_cell(None if is_script else g)+'</td><td class="rating">'+_cell(None if is_script else s)+'</td></tr>')
    with (out/'items.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(csv_rows[0]));w.writeheader();w.writerows(csv_rows)
    title=f"{combined['case_id']} · {combined['run_id']} 分项合并评分"
    body='<h1>'+_e(title)+'</h1><p>每个rubric项目只计一次。两份成绩共享相同脚本项，模型负责项分别采用GPT或Seed评分。</p>'
    body+='<div class="notice">本报告是对已有轨迹的事后重评分；未重新开庭。脚本条件与模型判断均可能有局限，两个模型一致不等于法律结论正确。</div>'
    body+='<div class="cards">'
    for grader,rating in scores.items():
        source = combined.get('model_ratings',{}).get(grader,{})
        kind=source.get('source_kind','not_started') if isinstance(source,dict) else 'not_started'
        body+='<div class="card"><strong>'+LABELS[grader]+'</strong><div class="score">'+_percent(rating['percent'])+'</div><p>已确认得分 '+str(rating['earned_valid_points'])+'；共同适用满分 '+_e(rating['maximum'])+'。待定 '+str(len(rating['pending_items']))+' 项。</p><small>'+_e(SOURCE_LABELS.get(kind,kind))+'</small>'
        if rating['validation_issues']:body+='<pre>'+_e(rating['validation_issues'])+'</pre>'
        body+='</div>'
    body+='</div><p>合并百分比＝100 ×（脚本负责项得分＋对应模型负责项得分）÷全部适用项满分。不能把两个部分的百分比直接相加或简单平均。</p>'
    body+='<p>脚本项目 '+str(len(script_ids))+' 项；模型项目 '+str(len(model_ids))+' 项。表中保留不适用项目及其原因；待定评分不补0、不删除分母。</p>'
    body+='<p><a href="items.csv">逐项CSV</a> · <a href="summary.json">机器可读汇总</a></p><div class="scroll"><table><thead><tr><th>Rubric项目</th><th>负责方式</th><th>公共脚本分</th><th>GPT模型项</th><th>Seed模型项</th></tr></thead><tbody>'+''.join(html_rows)+'</tbody></table></div>'
    warnings=list(combined.get('warnings',[]))
    if str(combined['case_id'])=='003':warnings.append('003原参考路径81.9未达到85目标的历史校准警告保留；当前重评分不追认为校准通过。本次合并不执行原003额外的严重错误百分比罚则，不能宣称完全复刻原最终分。')
    if warnings:body+='<h2>说明</h2><ul>'+''.join('<li>'+_e(x)+'</li>' for x in warnings)+'</ul>'
    body+='<details><summary>评分来源记录</summary><pre>'+_e(combined.get('provenance',{}))+'</pre></details>'
    (out/'report.html').write_text(_page(title,body),encoding='utf-8')
    return summary


def write_matrix_report(root, summaries):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    seen=set();rows=[]
    for summary in summaries:
        key=(summary.get('case_id'),summary.get('run_id'))
        if key in seen:raise ValueError('汇总包含重复案件/运行。')
        seen.add(key)
        items,script,model,scores=_validate(summary)
        kind,lawyer,repeat=_kind(summary['run_id'])
        row={'case_id':summary['case_id'],'run_id':summary['run_id'],'run_type':kind,'lawyer':lawyer,'repeat':repeat,
             'script_item_count':len(script),'model_item_count':len(model),'total_items':len(items),
             'maximum':scores['gpt']['maximum'],'status':'completed' if all(x['status']=='completed' for x in scores.values()) else 'pending',
             'report':summary.get('report','')}
        for g in ('gpt','seed'):
            row[g+'_combined_status']=scores[g]['status'];row[g+'_combined_points']=scores[g]['points'];row[g+'_combined_percent']=scores[g]['percent']
        if row['report']:
            p=Path(row['report'])
            if not p.is_absolute():p=root/p
            try:row['report']=p.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:row['report']=''
        rows.append(row)
    means=[]
    for case in sorted({x['case_id'] for x in rows}):
        for lawyer in ('gpt','seed'):
            group=[x for x in rows if x['case_id']==case and x['run_type']=='formal' and x['lawyer']==lawyer]
            if not group:continue
            complete_repeats=len(group)==2 and {x['repeat'] for x in group}=={1,2}
            m={'case_id':case,'lawyer':lawyer,'formal_runs':len(group),'calibration_excluded':True}
            for g in ('gpt','seed'):
                ok=complete_repeats and all(x[g+'_combined_status']=='completed' for x in group)
                m[g+'_combined_mean']=sum(x[g+'_combined_percent'] for x in group)/2 if ok else None
            means.append(m)
    result={'protocol':PROTOCOL,'status':'completed' if rows and all(x['status']=='completed' for x in rows) else 'pending',
            'rows':rows,'formal_means':means,'cross_case_average':None,
            'note':'同一项目只计一次；两次正式运行平均，校准不参与。模型项从已完成全量评审提取时，在单场报告标明来源。'}
    _save(root/'summary.json',result)
    fields=['case_id','run_id','run_type','lawyer','repeat','script_item_count','model_item_count','total_items','maximum','status',
            'gpt_combined_status','gpt_combined_points','gpt_combined_percent','seed_combined_status','seed_combined_points','seed_combined_percent','report']
    with (root/'results.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    body='<h1>四题分项合并评分</h1><p>每份成绩由公共脚本项与对应模型负责项组成。GPT、Seed在下表列名中指评分器；被测律师身份另列。</p>'
    body+='<div class="notice">分工：003脚本21＋模型23；004脚本52＋模型12；005／006脚本43＋模型17。适用性按程序预定条件处理。新合并分不覆盖旧分，不能与旧评分口径直接当作能力提升比较。</div>'
    body+='<p><a href="results.csv">下载CSV</a> · <a href="summary.json">汇总JSON</a></p><h2>正式律师运行均值</h2><p>只在同一题、同一律师两次正式运行均完整时计算；不含参考和弱路径，不计算跨题排行榜。</p><div class="scroll"><table><tr><th>案件</th><th>被测律师</th><th>脚本＋GPT评分器</th><th>脚本＋Seed评分器</th></tr>'
    for m in means:body+='<tr><td>'+_e(m['case_id'])+'</td><td>'+_e(m['lawyer'])+'</td><td>'+_percent(m['gpt_combined_mean'])+'</td><td>'+_percent(m['seed_combined_mean'])+'</td></tr>'
    body+='</table></div><h2>逐场记录（含校准）</h2><div class="scroll"><table><tr><th>案件／运行</th><th>用途</th><th>脚本＋GPT评分器</th><th>脚本＋Seed评分器</th><th>共同适用满分</th><th>详情</th></tr>'
    for r in rows:
        link='<a href="'+_e(r['report'])+'">逐项依据</a>' if r['report'] else ''
        body+='<tr><td>'+_e(r['case_id'])+' / '+_e(r['run_id'])+'</td><td>'+('校准，不入模型均值' if r['run_type']=='calibration' else '正式运行' if r['run_type']=='formal' else '其他')+'</td><td>'+_percent(r['gpt_combined_percent'])+'</td><td>'+_percent(r['seed_combined_percent'])+'</td><td>'+_e(r['maximum'])+'</td><td>'+link+'</td></tr>'
    body+='</table></div><p>003原参考路径未达到85目标的历史警告保留；合并评分不改变原校准结论。本协议没有叠加003原额外百分比罚则。所有评分方法均有判断局限。</p>'
    (root/'report.html').write_text(_page('四题分项合并评分',body),encoding='utf-8')
    return result
