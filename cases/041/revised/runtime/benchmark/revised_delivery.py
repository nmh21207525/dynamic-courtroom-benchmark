"""Collect only this revised experiment, then verify the extracted frozen results."""
import csv,hashlib,io,json,os,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def collect():
    from freeze import verify
    from delivery_helpers import zip_verified
    frozen=verify();rt=ROOT.parent;scope=read(ROOT/'replacement_scope.json');state=ROOT/'runtime_state'
    target=Path(os.environ.get('COURT_DELIVERY_DIR',str(rt/'formal-results/041-revised'))).resolve();target.mkdir(parents=True,exist_ok=True)
    audit=target/'verification';audit.mkdir(exist_ok=True)
    verified=audit/'verification.json'
    if verified.exists():
        record=read(verified);assert sha(Path(record['archive']))==record['sha256'];return record
    reports=[]
    for name in scope['run_names']:
        assert read(state/(name+'.json'))['status']=='completed'
        path=audit/(name+'-audit.json')
        subprocess.run([sys.executable,'-B',str(ROOT/'revised_audit.py'),str(rt),'041',name,str(path)],check=True)
        reports.append(read(path))
    rows=[]
    for h in reports:
        for g,total in h['scores'].items():rows.append({'case_id':'041','lawyer':h['lawyer'],'run':h['run'],'grader':g,
            'points':total['points'],'possible':total['possible'],'percent':total['percent'],
            'court_termination':h['court_termination'],'actual_termination_round':h['actual_termination_round'],
            'actual_termination_stage':h['actual_termination_stage'],'interface_revised_experiment':True})
    assert len(rows)==4 and {(r['lawyer'],r['grader']) for r in rows}=={(l,g) for l in ('gpt','seed') for g in ('gpt','seed')}
    revision=read(ROOT/'interface_revision/revision.json')
    report={'artifact_kind':'formal_041_interface_revised_experiment','case_id':'041','experiment_id':scope['experiment_id'],
        'freeze_version':frozen['version'],'design_rounds':13,'original_possible':64,'scores':rows,'hearings':reports,
        'previous_delivery_sha256':scope['original_delivery_sha256'],'previous_adopted_scores':revision['old_adopted_scores'],
        'comparison_policy':'A separately authorized interface-revised experiment. Both old scores and archives remain valid historical records; do not select by score. Exactly one new hearing per lawyer.',
        'offline_acceptance_is_not_formal_scores':True}
    sources={}
    for rel in frozen['files']:sources['CourtFresh12/benchmark/'+rel]=ROOT/rel
    for rel in ('court','run.py','offline_acceptance.py','README.md','FILES.sha256','operator-history.json','benchmark/freeze/manifest.json'):
        sources['CourtFresh12/'+rel]=rt/rel
    for name in scope['run_names']:
        run=ROOT/'cases/041/runs'/name
        for p in run.rglob('*'):
            if p.is_file() and not p.is_symlink() and p.suffix not in ('.lock','.pyc') and '__pycache__' not in p.parts:sources['CourtFresh12/benchmark/'+p.relative_to(ROOT).as_posix()]=p
    for name in ('replacement_failure_registry.json','interface-acceptance.json','history_clearance.json'):
        p=state/name
        if p.exists():sources['CourtFresh12/benchmark/runtime_state/'+name]=p
    for p in (rt/'acceptance-reports').glob('*'):
        if p.is_file():sources['audit/offline/'+p.name]=p
    credentials=read(Path(os.environ['COURT_CREDENTIAL_FILE']));secrets=[credentials[k].encode() for k in ('PACKY_API_KEY','ARK_API_KEY')]
    table=['# 041 接口提示修订后正式结果','',f'新冻结版本：`{frozen["version"]}`。原设计13轮、原rubric/权重/满分64及连续4次无效动作规则不变。',
        '新实验与旧结果分别保存；不按分数选择。旧GPT采用gpt_replacement_01，旧Seed采用seed_r1，均在庭前round0提前失败。','',
        '|律师|场次|终态|实际终止轮次|GPT评分|Seed评分|','|---|---|---|---:|---:|---:|',
        '|GPT（旧）|gpt_replacement_01|agent_failure|0|3/64|4/64|','|Seed（旧）|seed_r1|agent_failure|0|3/64|5/64|']
    for h in reports:table.append('|'+h['lawyer']+'（新）|'+h['run']+'|'+h['court_termination']+'|'+str(h['actual_termination_round'])+'|'+str(h['scores']['gpt']['points'])+'/64|'+str(h['scores']['seed']['points'])+'/64|')
    table+=['','完整实际轨迹、文书、工具事件、真实服务回执和逐项评分依据位于 CourtFresh12/benchmark/cases/041/runs/。新冻结代码及原材料、rubric随包提供。audit/offline/ 是离线合成验收，不计正式成绩。',
        '若新场提前失败，按实际终止范围评分，未补写后续动作。传输失败和评分器错误单独保留，不作为律师失分。','旧ZIP原件及SHA-256保持不变，关联见FORMAL_CASE_RESULT.json。仅用于非商业学术研究；来源与获准范围见原材料来源说明。']
    stream=io.StringIO();writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    memory={'FORMAL_CASE_RESULT.json':(json.dumps(report,ensure_ascii=False,indent=2)+'\n').encode(),
        'FOUR_SCORES.csv':stream.getvalue().encode('utf-8-sig'),'README-正式结果.md':('\n'.join(table)+'\n').encode()}
    name='CourtFresh12-041-interface-revised-formal-results-'+frozen['version'][:12]+'.zip'
    result=zip_verified(target/name,sources,memory,{'artifact_kind':report['artifact_kind'],'case_id':'041','freeze_version':frozen['version'],'scores':rows},secrets,audit)
    extracted=Path(result['extracted_to'])/'CourtFresh12';rechecked=[]
    for h in reports:
        path=Path(result['extracted_to'])/(h['run']+'-rechecked.json')
        subprocess.run([sys.executable,'-B',str(extracted/'benchmark/revised_audit.py'),str(extracted),'041',h['run'],str(path)],check=True)
        check=read(path);assert check['scores']==h['scores'] and check['binding_sha256']==h['binding_sha256']
        rechecked.append({'run':h['run'],'extracted_runtime_and_score_proofs_verified':True})
    result.update(case_id='041',experiment_id=scope['experiment_id'],scores=rows,hearings=reports,extracted_audits=rechecked)
    verified.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    (target/'正式结果与新旧对照.md').write_text('\n'.join(table)+'\n')
    (target/'SHA256SUMS').write_text(result['sha256']+'  '+name+'\n')
    return result
