"""Offline-only comparison of original grades and case-specific published totals."""
import argparse, csv, hashlib, json, math, runpy, sys
from fractions import Fraction
from pathlib import Path
sys.dont_write_bytecode=True
SELF=Path(__file__).resolve().parent
ROOT=SELF.parent
NATIVE=ROOT/'01_案件与庭审'
CASE='023'
CASE_ROOT=NATIVE/'pack/runtime/023_Sutton_Jackson'
TABLES=ROOT/'02_最终评分'
FORM=('gpt_r1','gpt_r2','seed_r1','seed_r2')
GRADERS=('gpt','seed')
FIELDS=('id','method','max_points','status','score','evidence')
def need(x,msg):
    if not x:raise ValueError(msg)
def unique(rows):
    d=dict(rows);need(len(d)==len(rows),'duplicate JSON key');return d
def load(f):
    with f.open(encoding='utf-8') as r:return json.load(r,object_pairs_hook=unique)
def H(data):
    return hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def sha(p):
    need(p.is_file() and p.resolve()==p,'missing or redirected: '+p.name)
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def keyed(items,k,what):
    d={k(x):x for x in items};need(len(d)==len(items),what+' duplicate rows');return d
def pct_equal(a,b):
    return math.isfinite(float(a)) and math.isfinite(float(b)) and abs(float(a)-float(b))<=1.1e-6
def csvs(n):
    with (TABLES/n).open(encoding='utf-8-sig',newline='') as f:
        rows=list(csv.DictReader(f))
    need(all(r.get('case_id',r.get('case',CASE)) in (CASE,'CA-PILOT-'+CASE,CASE_ROOT.name) and r['status']=='completed' for r in rows),'unexpected row: '+n)
    return rows
def native_copy():
    pins=load(SELF/'ENVIRONMENT.json')
    need(pins['case_id']=='CA-PILOT-'+CASE,'metadata case mismatch')
    for name,rec in pins['frozen_sources'].items():
        p=SELF/name;q=NATIVE/rec['source']
        need(SELF in p.resolve().parents and NATIVE in q.resolve().parents,'untrusted scoring source path')
        need(sha(p)==sha(q)==rec['sha256'],'published scoring copy does not match native: '+name)
    return runpy.run_path(str(SELF/'mixed_bridge_v2.py'))
def published(run):
    a=load(TABLES/'audit'/CASE/(run+'.json'))
    need(a['case_id']=='CA-PILOT-'+CASE and a['run']==run and a['status']=='completed'
         and a['run_type']=='formal' and a['eligible_as_formal'] is True,'wrong saved audit: '+run)
    return a
def compare(calc,saved,run,grader):
    need(calc['status']==saved['status']=='completed','pending: '+run+'/'+grader)
    ni=keyed(calc['items'],lambda x:x['id'],'recomputed items')
    oi=keyed(saved['items'],lambda x:x['id'],'saved items')
    need(set(ni)==set(oi) and all([ni[k].get(f) for f in FIELDS]==[oi[k].get(f) for f in FIELDS] for k in ni),'item/evidence mismatch: '+run+'/'+grader)
    need((calc['points'],calc['possible'])==(saved['points'],saved['possible'])
         and pct_equal(calc['percent'],saved['percent']),'total mismatch: '+run+'/'+grader)
def check(bridge):
    rubric=load(SELF/'rubric/rubric.json')
    need(rubric['case_id']=='CA-PILOT-'+CASE,'wrong rubric')
    rb=keyed(rubric['criteria'],lambda x:x['id'],'rubric')
    single=keyed(csvs('singles.csv'),lambda x:(x.get('run') or x['lawyer']+'_r'+str(x['repeat']),x['grader']),'singles')
    mean=keyed(csvs('means.csv'),lambda x:(x['lawyer'],x['grader']),'means')
    need(set(single)=={(r,g) for r in FORM for g in GRADERS} and set(mean)=={(l,g) for l in GRADERS for g in GRADERS},'formal table incomplete')
    numbers={}
    for run in FORM:
        audit=published(run);base=CASE_ROOT/'runs'/run/'scores'
        need(audit['rubric_sha256']==H(rubric) and audit['protocol']==bridge['PROTOCOL'],'audit rubric/protocol mismatch')
        script=keyed(load(base/'scripted_items.json'),lambda x:x['id'],'script')
        need(set(script)==set(rb),'native script inventory incomplete')
        applicable={i:v['status']!='N/A' for i,v in script.items()}
        sc={i:v for i,v in script.items() if rb[i]['method']=='script' and applicable[i]}
        for grader in GRADERS:
            raw=load(base/('grader_'+grader+'.json'))
            need(raw['status']=='completed' and not raw.get('validation_issues')
                 and raw['provider']==('packy' if grader=='gpt' else 'ark')
                 and raw['input_sha256']==audit['quality_input_hash'],'native model grade unresolved')
            mi0=keyed(raw['items'],lambda r:r['id'],'model')
            need(all(i in rb and rb[i]['method']=='dual_model' and (applicable[i] or (x['status']=='N/A' and x.get('score') is None)) for i,x in mi0.items()),'unexpected model criterion')
            mi={i:x for i,x in mi0.items() if applicable[i]}
            got=bridge['combine'](rubric['criteria'],applicable,sc,mi)
            compare(got,audit['scores'][grader],run,grader)
            row=single[run,grader]
            p,m=got['points'],got['possible']
            need((p,m)==(int(row.get('earned',row.get('points'))),int(row.get('possible',row.get('maximum'))))
                 and pct_equal(got['percent'],row['percent']),'published single mismatch: '+run+'/'+grader)
            numbers[run,grader]=Fraction(100*p,m)
        print(run+': '+' | '.join(g+' '+str(audit['scores'][g]['points'])+'/'+str(audit['scores'][g]['possible']) for g in GRADERS))
    for (l,g),row in mean.items():
        v=(numbers[l+'_r1',g]+numbers[l+'_r2',g])/2
        need(pct_equal(float(v),row.get('mean_percent',row.get('percent'))),'published mean mismatch: '+l+'/'+g)
    print('CA-PILOT-'+CASE+': verified 8/8 singles, 4/4 means; model calls: 0')
def recompute(bridge,run):
    p=published(run)
    a=bridge['derive'](CASE_ROOT.parent,CASE,run)
    need(a['status']=='completed' and a['protocol']==p['protocol'] and a['case_id']==p['case_id'] and a['run']==p['run'],'native offline audit did not complete: '+str(a.get('reason') or a.get('error') or a.get('status')))
    for k in ('freeze_fingerprint','quality_input_hash','source_event_head','rubric_sha256','procedure_completion'):
        need(a.get(k)==p.get(k),'native offline audit differs: '+k)
    for g in GRADERS:compare(a['scores'][g],p['scores'][g],run,g)
    print('CA-PILOT-'+CASE+'/'+run+': native replay recomputation agrees with both published per-item audits; model calls: 0')
def main():
    p=argparse.ArgumentParser(description='只读合并分数复核，0 次模型调用。')
    cmd=p.add_subparsers(dest='cmd');cmd.add_parser('check',help='复核四次正式的逐项合并、积分及均值')
    q=cmd.add_parser('recompute',help='从原始庭审状态和模型回执重做本场原生只读审计');q.add_argument('--run',required=True,choices=FORM)
    a=p.parse_args();bridge=native_copy()
    if a.cmd in (None,'check'):check(bridge)
    else:recompute(bridge,a.run)
if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,OSError,TypeError,ImportError,RuntimeError,ArithmeticError) as e:
        raise SystemExit('复核未通过：'+str(e))
