"""Verify real calibration records. Score levels and outcome differences are descriptive."""
from pathlib import Path
from fractions import Fraction
import json
import hashlib

VERSION = 'observational-calibration-full-mixed-v1'
RECORDED = ('recorded', 'recorded_with_warnings')
EXECUTION = 'fixed-four-round-v1'
GRADERS = ('gpt', 'seed')
PROFILES = ('reference', 'weak')
# This is an ordering for the experiment's defense outcomes only. Procedural
# dismissals and preliminary set-asides are not findings on the merits.
RANK = {'not_guilty':0, 'court_acquittal':0, 'hung':1, 'no_unanimous_verdict':1, 'guilty':2}
FILES = ('run_config.json','summary.json','state.json','author_events.jsonl','scores/summary.json')

def direction(r, w, ids):
    if not ids or any(not isinstance(m,dict) or set(m)!=set(ids) or
                      any(not isinstance(v,str) or v not in RANK for v in m.values())
                      for m in (r,w)):
        return 'unresolved'
    deltas=[RANK[w[k]]-RANK[r[k]] for k in ids]
    if any(d<0 for d in deltas): return 'wrong_or_mixed_direction'
    return 'expected_direction' if any(d>0 for d in deltas) else 'same_outcome'

def assess(results, charge_ids, *, mock=False):
    """Report indicators; only real, verified measurements can release the case."""
    from scoring.mixed_four import unmapped_control_outcome_only
    seen={}; rates={}; judgments={}; pending=[]; warnings=[]
    for profile in PROFILES:
        entry=results.get(profile,{})
        court=entry.get('court',{}); score=entry.get('score',{})
        completion=court.get('execution_completion') or {}
        if (court.get('status')!='completed' or completion.get('complete') is not True or
                completion.get('visited_rounds')!=[1,2,3,4] or
                court.get('mock') is not mock or score.get('mock') is not mock):
            pending.append(f'{profile}: incomplete four-round court or mismatched execution mode.')
        # The presentation-level verdict collapses procedural dismissals into
        # acquittals. Only the exact final dispositions can support this report.
        final=(court.get('flags') or {}).get('verdict_dispositions')
        judgments[profile]=final
        known_merits=(bool(charge_ids) and isinstance(final,dict) and set(final)==set(charge_ids)
                      and all(isinstance(v,str) and v in RANK for v in final.values()))
        # Sole unscorable item may be O01 for a verified legal procedural
        # outcome. The scorer retains the full denominator and withholds its
        # percent. No simulation verdict is promoted to a merits decision.
        unmapped=(not mock and not known_merits and
                  unmapped_control_outcome_only(score, final, charge_ids))
        if not known_merits and not unmapped and not mock:
            pending.append(f'{profile}: final dispositions are absent, invalid or lack verified supporting item and event records.')
        if unmapped:
            warnings.append(f'{profile}: the verified procedural outcome has no O01 score; all other applicable items were evaluated. The full combined percentages are unavailable.')
        seen[profile]={};rates[profile]={}
        for grader in GRADERS:
            row=(score.get('scores') or {}).get(grader) or {}
            p,m=row.get('points'),row.get('maximum')
            ok=(row.get('status')=='completed' and type(p) is int and type(m) is int
                and 0<=p<=m and m>0 and not row.get('pending_items') and not row.get('validation_issues'))
            seen[profile][grader]={'status':'completed' if ok else 'outcome_unmapped' if unmapped else 'pending',
              'points':p if ok else None,'maximum':m if type(m) is int and m>0 else None,
              'percent':round(100*p/m,6) if ok else None}
            if ok:rates[profile][grader]=Fraction(p,m)
            elif not unmapped: pending.append(f'{profile}/{grader}: applicable items or validated grade missing.')
        maxima={v['maximum'] for v in seen[profile].values() if v['status'] in ('completed','outcome_unmapped')}
        if len(maxima)>1: pending.append(f'{profile}: graders do not share the applicable denominator.')
    for grader in GRADERS:
        ref=rates['reference'].get(grader); weak=rates['weak'].get(grader)
        if ref is not None and ref<Fraction(85,100):
            warnings.append(f'{grader}: reference full score is below the 85% descriptive target.')
        if weak is not None and weak>Fraction(40,100):
            warnings.append(f'{grader}: weak full score exceeds the 40% descriptive reference value.')
        if weak is not None and ref is not None and weak>=ref:
            warnings.append(f'{grader}: weak score is not lower than the reference score.')
    d=direction(judgments['reference'],judgments['weak'],charge_ids)
    if d!='expected_direction':
        warnings.append('The simulated charge outcomes do not demonstrate separation: '+d+'. This is not a release criterion.')
    status=('offline_only' if mock else 'pending' if pending else
            'recorded_with_warnings' if warnings else 'recorded')
    reasons=pending+warnings
    if mock: reasons.insert(0,'Offline fixtures cannot authorize a real court.')
    return {'gate_version':VERSION,'calibration_status':status,'by_profile':seen,
            'eligible_for_formal':status in RECORDED,'warnings':warnings,'integrity_issues':pending,
            'reference_verdict':judgments['reference'],'weak_verdict':judgments['weak'],
            'outcome_direction':d,'reasons':reasons,'reference_target_percent':85,'weak_reference_percent':40,
            'score_source':'partitioned_rubric_per_grader','quality_affects_calibration':False,
            'threshold_policy':'The 85%/40% reference values, score ordering and verdict direction are descriptive only. Do not reject or reroll valid records to improve these indicators.'}

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def read(path):
    return json.loads(path.read_bytes())

def source_results(case, fp, transport, mock):
    """Rebuild gate inputs from the two actual run directories and bind their files."""
    case=Path(case);manifest=read(case/'world/manifest.json')
    ids=[c['charge_id'] for c in manifest['charges']]
    if not ids or len(set(ids))!=len(ids): raise ValueError('Invalid charge registration')
    data={}; digests={}
    for profile in PROFILES:
        run='calibration_'+profile+('_mock' if mock else ''); path=case/'runs'/run
        cfg=read(path/'run_config.json');court=read(path/'summary.json')
        score=read(path/'scores/summary.json');state=read(path/'state.json')
        expect={'execution_protocol':EXECUTION,'profile':profile,'mock':mock,'transport':transport,'content_fingerprint':fp,'candidate':None}
        if (any(cfg.get(k)!=v or court.get(k)!=v for k,v in expect.items()) or
                cfg.get('case')!=case.name or score.get('run')!=run or court.get('run')!=run or
                court.get('case_id')!=manifest['case_id'] or score.get('case_id')!=manifest['case_id'] or
                score.get('execution_protocol')!=EXECUTION or score.get('profile')!=profile or
                score.get('mock') is not mock or score.get('fingerprint')!=fp or
                score.get('protocol')!='partitioned-rubric-merged-v1' or
                state.get('execution_protocol')!=EXECUTION or court.get('journal_ok') is not True):
            raise ValueError(f'{run}: calibration inputs belong to another protocol, case, profile, mode or revision.')
        archived=state.get('case_extension',{}).get('court_state',{}).get('verdict')
        if (not isinstance(archived,dict) or archived!=state.get('flags',{}).get('verdict_dispositions') or
                archived!=court.get('flags',{}).get('verdict_dispositions')):
            raise ValueError(f'{run}: inconsistent typed final dispositions in court and state.')
        from engine.journal import Journal
        from engine.world import World
        journal=Journal(path/'author_events.jsonl')
        if not journal.entries or not journal.verify():
            raise ValueError(f'{run}: invalid journal hash chain.')
        complete=World(case/'world').execution_completion(state,journal.entries)
        if (complete.get('complete') is not True or complete.get('visited_rounds')!=[1,2,3,4] or
                court.get('execution_completion')!=complete or score.get('execution_completion')!=complete):
            raise ValueError(f'{run}: all required stages of four rounds were not verified.')
        for f in FILES: digests[run+'/'+f]=sha(path/f)
        if not mock:
            from scoring.mixed_four import _real_environment
            if (state.get('flags',{}).get('injected_backend_fixture') or
                    court.get('flags',{}).get('injected_backend_fixture') or not _real_environment(path,transport,state)):
                raise ValueError(f'{run}: authenticated live environment evidence is missing or fixture flags are present.')
            if score.get('score_scope')!='calibration' or score.get('is_formal_result') is not False:
                raise ValueError(f'{run}: expected a real control evaluation, never a candidate score.')
            from scoring.mixed_four import partition, combine
            from scoring.checks import normalize_events, normalize_state, applicable
            rubric=read(case/'rubric/rubric.json'); mapping=partition(rubric)
            if score.get('mapping')!=mapping:
                raise ValueError(f'{run}: combined rows do not match the registered ownership mapping.')
            world=World(case/'world');events=normalize_events(journal.entries);normalized=normalize_state(state,events,world)
            opp={i['id']:applicable(i,events,normalized) for i in rubric['criteria']}
            script=read(path/'scores/scripted_items.json'); scripts={r['id']:r for r in script}
            if len(scripts)!=len(script):raise ValueError(f'{run}: duplicated script items.')
            model={}
            for grader in GRADERS:
                f='scores/model_subset/grader_'+grader+'.json'
                if (path/f).is_file():
                    digests[run+'/'+f]=sha(path/f);model[grader]=read(path/f)
            digests[run+'/scores/scripted_items.json']=sha(path/'scores/scripted_items.json')
            rebuilt=combine(rubric,mapping,opp,scripts,model,allow_total=True)
            if rebuilt!=score.get('scores'):
                raise ValueError(f'{run}: saved totals or assigned rows differ from the registered item-by-item scores.')
            # Recompute narrow procedural exception from the authenticated
            # court files as well; do not trust a label on a pending item.
            if score.get('outcome_observation') is not None:
                from scoring.mixed_four import procedural_outcome_evidence
                if score['outcome_observation'] != procedural_outcome_evidence(world,state,events):
                    raise ValueError(f'{run}: unverified outcome-only observation.')
            if all(x['status']=='completed' for x in rebuilt.values()) and score.get('is_calibration_result') is not True:
                raise ValueError(f'{run}: missing live calibration score attestation.')
        data[profile]={'court':court,'score':score}
    return data,ids,digests
