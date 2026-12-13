"""Small orchestration wrapper over the senior case engine.

Separate calibrate/run/score commands remain available. `all` runs the existing
source workflow once: reference+weak, score/freeze, GPT twice, Seed twice, report.
"""
from __future__ import annotations
import argparse, contextlib, getpass, hashlib, json, os, subprocess, sys, time
from engine.portable_lock import fcntl, process_alive
from pathlib import Path
ROOT = Path(__file__).resolve().parent
from engine import llm
from engine.run import run_one
from engine.ledger import Ledger

def resolve_case(value):
    from engine.registry import resolve_case as registered_case
    return registered_case(value)


def fixed_four(case):
    from engine.registry import expected_protocol
    return expected_protocol(case) == 'fixed-four-round-v1'

def content_fingerprint(case, transport):
    rows = {}
    for sub in ('world', 'legal_corpus', 'rubric'):
        for p in sorted((case / sub).rglob('*')):
            if p.is_file() and '__pycache__' not in p.parts:
                rows[str(p.relative_to(case))] = hashlib.sha256(p.read_bytes()).hexdigest()
    for base in (ROOT / 'engine', ROOT / 'scoring'):
        for p in sorted(base.rglob('*.py')):
            if '__pycache__' not in p.parts:
                rows[str(p.relative_to(ROOT))] = hashlib.sha256(p.read_bytes()).hexdigest()
    ext=case/'source_reference/case_extension.json'
    for source in sorted((case/'source_reference').rglob('*')):
        if source.is_file(): rows[source.relative_to(case).as_posix()] = hashlib.sha256(source.read_bytes()).hexdigest()
    for name in ['registry.json','reference_runtime.json','shared_runtime_manifest.json']:
        rows[name] = hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    if fixed_four(case):
        rows['calibration_gate.py']=hashlib.sha256((ROOT/'calibration_gate.py').read_bytes()).hexdigest()
    rows['runner'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    rows['config'] = hashlib.sha256((ROOT / 'config.json').read_bytes()).hexdigest()
    return (hashlib.sha256(llm.canonical({'files': rows, 'packy_transport': transport}).encode()).hexdigest(), rows)

@contextlib.contextmanager
def lock(case):
    with (case / '.run.lock').open('a') as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('A case process is already running. Inspect status instead of starting a duplicate.') from None
        try:
            yield
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)

def select_transport(name):
    os.environ['LEGAL_PACKY_TRANSPORT'] = name
    if name == 'codex_cli' and (not os.environ.get('CODEX_EXECUTABLE')):
        candidates = [ROOT / '.tools/codex', Path('/srv/example-user/legal_agent_codex_030/legal_court_agent/.tools/codex')]
        found = next((p for p in candidates if p.is_file()), None)
        if found:
            os.environ['CODEX_EXECUTABLE'] = str(found)
    if name == 'codex_cli':
        print('[transport] Native Codex CLI transport; its wrapper and original HTTP prompts are not asserted equivalent.', flush=True)

def keys(mock):
    if mock:
        return
    for env, prompt in (('PACKY_API_KEY', 'Packy API key'), ('ARK_API_KEY', 'Ark API key')):
        if not os.environ.get(env):
            if not sys.stdin.isatty():
                raise RuntimeError(env + ' is not set; start once in an interactive terminal for hidden credential input.')
            value = getpass.getpass(prompt + ' (hidden; process memory only): ').strip()
            if not value:
                raise RuntimeError('No credential was supplied for ' + env)
            os.environ[env] = value

def preflight(case, transport, mock, fingerprint):
    if mock:
        return
    run = case / 'runs' / 'api_preflight'
    os.environ['LEGAL_RUN_DIR'] = str(run)
    ledger = Ledger(case / 'usage_ledger.jsonl', 30000000, run_dir=run)
    ledger.set_context(fingerprint)
    schema = {'type': 'object', 'properties': {'text': {'type': 'string', 'enum': ['ok']}}, 'required': ['text'], 'additionalProperties': False}
    checks = []
    jobs = [('gpt', lambda: llm.candidate('packy', ledger)), ('seed', lambda: llm.candidate('ark', ledger)), ('environment', lambda: llm.environment('packy', ledger, effort='high')), ('grader_gpt', lambda: llm.scorer('packy', ledger)), ('grader_seed', lambda: llm.scorer('ark', ledger))]
    for role, factory in jobs:
        backend = None
        try:
            backend = factory()
            result = backend.json_call('Only return the JSON object {"text":"ok"}.', 'Connectivity check. No case content.', schema, 'preflight', role=role)
            if result != {'text': 'ok'}:
                raise RuntimeError('preflight_response_mismatch')
            checks.append({'role': role, 'model': backend.model, 'status': 'passed'})
        except llm.StopRequested:
            raise
        except Exception as e:
            checks.append({'role': role, 'model': getattr(backend, 'model', None), 'status': 'failed', 'error': llm.redact(e)})
            llm.atomic(run / 'summary.json', {'status': 'incomplete', 'checks': checks, 'fingerprint': fingerprint, 'transport': transport})
            if not role.startswith('grader_') or fixed_four(case):
                raise
            print(f'[quality adapter pending] {role}: {llm.redact(e)}; main score and candidate proceeding are unchanged.', flush=True)
    status = 'completed' if all((c['status'] == 'passed' for c in checks)) else 'completed_with_quality_pending'
    llm.atomic(run / 'summary.json', {'status': status, 'checks': checks, 'fingerprint': fingerprint, 'transport': transport})

def grade_one(case, run, mock):
    from scoring import grade_case
    os.environ['LEGAL_RUN_DIR'] = str(run)
    result = grade_case(case, run, mock=mock)
    from reporting import render_run, render_case
    render_run(case, run)
    render_case(case)
    if 'scores' in result and 'calibration_diagnostic_pct' in result:
        if result.get('status') == 'court_incomplete':
            raise RuntimeError('Court record did not pass the fixed-round checks; no benchmark score.')
        for grader, row in result.get('scores', {}).items():
            print('[mixed score]', grader, row.get('status'), row.get('percent'), flush=True)
        return result
    if result.get('scripted_status') != 'completed' and result.get('status') != 'offline':
        raise RuntimeError('Some scripted items could not be verified. Records are saved; no complete total is fabricated.')
    if not mock and result.get('quality_status') != 'completed':
        print('[quality pending] The native main result is saved; one or more quality assessments remain pending.', flush=True)
    return result

def outcome(summary):
    verdict = summary.get('verdict')
    if isinstance(verdict, dict):
        return verdict
    return {'verdict': verdict}

def outcome_direction(reference, weak):
    """Compare only matching binary charge verdicts; never infer legal merit."""
    r, w = (outcome(reference), outcome(weak))
    if not r or set(r) != set(w):
        return ('unresolved', 'Reference and weak charge outcomes are incomplete; no separation direction is inferred.')
    rank = {'not_guilty': 0, 'guilty': 1}
    if any((not isinstance(r[k], str) or not isinstance(w[k], str) or r[k] not in rank or (w[k] not in rank) for k in r)):
        return ('unresolved', 'A nonbinary result prevents automatic ordering of the two outcomes.')
    differences = [rank[w[k]] - rank[r[k]] for k in r]
    if any((d < 0 for d in differences)):
        return ('wrong_or_mixed_direction', 'At least one weak-path outcome is more favorable; the expected direction is not established.')
    if any((d > 0 for d in differences)):
        return ('expected_direction', None)
    return ('same_outcome', 'Both paths have the same verdict; outcome separation is not established.')

def calibration_summary(case, results, *, mock, transport, fingerprint, files):
    if fixed_four(case):
        # Grade the exact records that will be frozen, rather than accepting
        # caller-supplied score dictionaries or the old M-item diagnostics.
        record, path = verified_control_record(case, mock, transport, fingerprint)
        llm.atomic(path, record)
        if record['eligible_for_formal'] is True:
            record=dict(record, frozen_at=time.time(), files=files)
            llm.atomic(case/'freeze.json',record)
        from reporting import render_case
        render_case(case)
        print('[calibration record]', record['calibration_status'], '|', path, flush=True)
        for warning in record.get('warnings',[]):print('[observation]',warning,flush=True)
        if not record['eligible_for_formal'] and record['calibration_status']!='offline_only':
            raise RuntimeError('Calibration '+record['calibration_status']+
                '; no freeze or formal proceeding: '+'; '.join(record['reasons']))
        return record
    ref, weak = (results['reference'], results['weak'])

    def number(d):
        value = d.get('calibration_diagnostic_pct', d.get('scripted_pct'))
        return float(value) if type(value) in (int, float) else None
    r, w = (number(ref['score']), number(weak['score']))
    warnings = []
    if r is None or w is None:
        warnings.append('Calibration totals are incomplete; inspect individual items.')
    if r is not None and r < 85:
        warnings.append('Reference diagnostics are below the historical 85 percent reference threshold.')
    if w is not None and w > 40:
        warnings.append('Weak diagnostics exceed the historical 40 percent reference threshold.')
    if r is not None and w is not None and (w >= r):
        warnings.append('Weak diagnostics are not lower than reference diagnostics.')
    direction, direction_warning = outcome_direction(ref['court'], weak['court'])
    if direction_warning:
        warnings.append(direction_warning)
    if mock:
        warnings.append('Offline model fixtures are not real calibration or measured model performance.')
    from engine.registry import expected_protocol
    record = {'protocol': 'fixed-four-round-v1' if expected_protocol(case) == 'fixed-four-round-v1' else 'senior-fixed-three-round-v1', 'case': case.name, 'mock': mock, 'transport': transport, 'content_fingerprint': fingerprint, 'frozen_at': time.time(), 'files': files, 'reference_score': r, 'weak_score': w, 'score_source': 'calibration_diagnostic_pct' if 'calibration_diagnostic_pct' in ref['score'] else 'scripted_pct', 'quality_affects_calibration': False, 'reference_quality_status': ref['score'].get('quality_status'), 'weak_quality_status': weak['score'].get('quality_status'), 'reference_verdict': outcome(ref['court']), 'weak_verdict': outcome(weak['court']), 'outcome_direction': direction, 'calibration_status': 'offline_only' if mock else 'warning' if warnings else 'observed_separation', 'warnings': warnings, 'threshold_policy': 'diagnostic; no per-grader hard lock', 'interpretation': 'Candidate results are exploratory when calibration warnings remain.'}
    llm.atomic(case / ('offline_freeze.json' if mock else 'freeze.json'), record)
    for warning in warnings:
        print('[calibration warning] ' + warning, flush=True)
    return record

def verified_control_record(case, mock, transport, fingerprint):
    from calibration_gate import assess, source_results, VERSION
    common={'protocol':'fixed-four-round-v1','case':case.name,'mock':mock,'transport':transport,
            'content_fingerprint':fingerprint,'gate_version':VERSION}
    path=case/('offline_calibration_report.json' if mock else 'calibration_report.json')
    try:
        data, ids, hashes=source_results(case,fingerprint,transport,mock)
        return {**common,**assess(data,ids,mock=mock),'files_sha256':hashes},path
    except (ValueError,TypeError,KeyError,OSError) as e:
        msg='Saved control records could not be verified: '+llm.redact(e)
        return {**common,'calibration_status':'pending','eligible_for_formal':False,'warnings':[],
                'files_sha256':{},'reasons':[msg],'integrity_issues':[msg]},path

def calibrate(case, transport, mock, fingerprint, files):
    results = {}
    for profile in ('reference', 'weak'):
        name = f'calibration_{profile}' + ('_mock' if mock else '')
        print(f'[calibration] {case.name}/{name}', flush=True)
        run = case / 'runs' / name
        court = run_one(case, run, profile=profile, mock=mock, transport=transport, fingerprint=fingerprint)
        score = grade_one(case, run, mock)
        results[profile] = {'court': court, 'score': score}
    return calibration_summary(case, results, mock=mock, transport=transport, fingerprint=fingerprint, files=files)

def frozen(case, transport, mock, fingerprint):
    p = case / ('offline_freeze.json' if mock else 'freeze.json')
    if not p.exists():
        raise RuntimeError('Run calibrate first and preserve its version-specific development record.')
    d = json.loads(p.read_text())
    if fixed_four(case):
        from calibration_gate import VERSION,RECORDED
        if (mock or d.get('gate_version')!=VERSION or d.get('calibration_status') not in RECORDED
                or d.get('eligible_for_formal') is not True or d.get('mock') is not False):
            raise RuntimeError('No verified live observational calibration freeze for this version. Preserve legacy/mock records and use the version-specific directory.')
        actual,report_path=verified_control_record(case,False,transport,fingerprint)
        if (actual.get('eligible_for_formal') is not True or actual.get('calibration_status') not in RECORDED or not report_path.is_file() or
                json.loads(report_path.read_bytes())!=actual or any(d.get(k)!=v for k,v in actual.items())):
            raise RuntimeError('Calibration freeze no longer matches the two saved, validated control records.')
    if d['content_fingerprint'] != fingerprint or d['transport'] != transport or d['mock'] != mock:
        raise RuntimeError('Case, code or transport differs from the saved record. Use a new run workspace without overwriting prior results.')
    return d

def execute(args, case):
    select_transport(args.transport)
    fp, files = content_fingerprint(case, args.transport)
    with lock(case):
        llm.check_stop(case)
        llm.atomic(case / 'active.json', {'pid': os.getpid(), 'status': 'running', 'command': args.command, 'started_at': time.time(), 'mock': args.mock, 'transport': args.transport})
        try:
            strict=fixed_four(case)
            already_frozen=False
            if strict and not args.mock and args.command in ('all','calibrate'):
                if (case/'freeze.json').exists():
                    frozen(case,args.transport,False,fp)
                    already_frozen=True
                else:
                    existing=case/'calibration_report.json'
                    if existing.exists():
                        from calibration_gate import VERSION, RECORDED
                        old=json.loads(existing.read_bytes())
                        if (old.get('gate_version')!=VERSION or old.get('content_fingerprint')!=fp or
                                old.get('transport')!=args.transport or old.get('mock') is not False):
                            raise RuntimeError('Existing calibration belongs to another version/mode/transport. Use a new run workspace.')
                        if old.get('calibration_status') in RECORDED:
                            # Interrupted after recording but before freezing: rebuild from
                            # saved full controls, without contacting any model or rerolling.
                            actual,_=verified_control_record(case,False,args.transport,fp)
                            if actual.get('eligible_for_formal') is not True or actual!=old:
                                raise RuntimeError('Saved calibration report conflicts with its original evidence. No candidate started.')
                            llm.atomic(case/'freeze.json',dict(actual,frozen_at=time.time(),files=files))
                            already_frozen=True
                        elif old.get('calibration_status')!='pending':
                            raise RuntimeError('Unrecognized calibration record. No candidate started.')
            if args.command in ('all', 'calibrate', 'preflight') and not already_frozen:
                preflight(case, args.transport, args.mock, fp)
            if args.command == 'preflight':
                return
            if args.command in ('all', 'calibrate'):
                freeze_path = case / ('offline_freeze.json' if args.mock else 'freeze.json')
                if already_frozen:
                    print('[reuse] Verified recorded controls and their scores; no calibration reroll.', flush=True)
                elif args.command == 'all' and freeze_path.exists():
                    frozen(case, args.transport, args.mock, fp)
                    print('[reuse] Same-version calibration is already saved; no duplicate calibration is started.', flush=True)
                else:
                    calibrate(case, args.transport, args.mock, fp, files)
                if args.command == 'calibrate' or strict and args.mock:
                    if strict and args.mock: print('[offline only] Calibration smoke complete. No real freeze or candidate runs.',flush=True)
                    return
            if args.command in ('all', 'run'):
                frozen(case, args.transport, args.mock, fp)
                candidates = ('gpt', 'seed') if args.command == 'all' else (args.model,)
                repeats = (1, 2) if args.command == 'all' else (args.repeat,)
                for candidate in candidates:
                    for repeat in repeats:
                        run = case / 'runs' / f"{candidate}_r{repeat}{('_mock' if args.mock else '')}"
                        print(f'[court] {case.name}/{run.name}', flush=True)
                        run_one(case, run, candidate='packy' if candidate == 'gpt' else 'ark', mock=args.mock, seed=7 + repeat, transport=args.transport, fingerprint=fp)
                        grade_one(case, run, args.mock)
            elif args.command == 'score':
                if not args.run_id:
                    raise RuntimeError('score requires --run-id')
                if Path(args.run_id).name != args.run_id:
                    raise RuntimeError('run-id must be a directory name')
                run = case / 'runs' / args.run_id
                rc = json.loads((run / 'run_config.json').read_text())
                if rc.get('mock') != args.mock or rc.get('transport') != args.transport:
                    raise RuntimeError('Scoring mode and transport must match the recorded proceeding.')
                grade_one(case, run, args.mock)
            from scoring import summarize_case
            summarize_case(case)
            from reporting import render_case
            report = render_case(case)
            print(f'[completed] {case.name}; court and available scores saved; see each grader’s status in the report: {report}', flush=True)
        except BaseException as e:
            llm.atomic(case / 'last_error.json', {'time': time.time(), 'error': llm.redact(e), 'type': type(e).__name__})
            raise
        finally:
            llm.atomic(case / 'active.json', {'pid': os.getpid(), 'status': 'inactive', 'ended_at': time.time()})

def status(case):
    p = case / 'active.json'
    active = json.loads(p.read_text()) if p.exists() else {}
    running = False
    if active.get('status') == 'running':
        try:
            running = process_alive(active['pid'])
        except (OSError, KeyError):
            pass
    rows = []
    for p in sorted((case / 'runs').glob('*/summary.json')):
        d = json.loads(p.read_text())
        score = p.parent / 'scores/summary.json'
        sd = json.loads(score.read_text()) if score.exists() else {}
        rows.append({'run': p.parent.name, 'status': d.get('status'), 'stage': d.get('stage'), 'mock': d.get('mock'), 'execution_protocol': d.get('execution_protocol'), 'execution_completion': d.get('execution_completion'), 'score_saved': score.exists(), 'scripted_pct': sd.get('scripted_pct'), 'scripted_status': sd.get('scripted_status'), 'quality_status': sd.get('quality_status')})
        if 'scores' in sd:
            rows[-1].update(calibration_diagnostic_pct=sd.get('calibration_diagnostic_pct'),
                combined={name: {k: row.get(k) for k in ('status','points','maximum','percent')}
                          for name,row in sd['scores'].items()})
    extra={}
    if fixed_four(case):
        from reporting import calibration_status_view
        extra['calibration']=calibration_status_view(case)
    return {**extra, 'case': case.name, 'active': running, 'stop_requested': (case / 'STOP_REQUESTED.json').exists(), 'runs': rows, 'log': str(case / 'pipeline.log'), 'report': str(case / 'report.html')}

def background(args, case):
    with (case / '.launch.lock').open('a') as launch_lock:
        fcntl.flock(launch_lock.fileno(), fcntl.LOCK_EX)
        with lock(case):
            pass
        command = [sys.executable, '-u', str(Path(__file__).resolve()), 'all', '--case', case.name, '--transport', args.transport, '--foreground']
        if args.mock:
            command.append('--mock')
        with (case / 'pipeline.log').open('a') as f:
            proc = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True, creationflags=(subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0))
        llm.atomic(case / 'launch.json', {'pid': proc.pid, 'command': 'all', 'mock': args.mock, 'transport': args.transport, 'started_at': time.time()})
        for _ in range(100):
            p = case / 'active.json'
            active = json.loads(p.read_text()) if p.exists() else {}
            if active.get('pid') == proc.pid:
                break
            if proc.poll() is not None:
                if proc.returncode != 0:
                    raise RuntimeError('Background launch failed; inspect ' + str(case / 'pipeline.log'))
                break
            time.sleep(0.05)
        fcntl.flock(launch_lock.fileno(), fcntl.LOCK_UN)
    print(f"[background] PID={proc.pid}; log {case / 'pipeline.log'}", flush=True)
    print('Use status to inspect this job, stop for a safe pause and resume to continue. Records survive terminal closure.', flush=True)

def resume_transport(case,launch,explicit,mock):
    """Foreground runs have no launch.json. Never silently switch providers on resume."""
    if explicit is not None:return explicit
    modes={'http','codex_cli'}; transports=set()
    gates=(('offline_calibration_report.json',) if mock else ('calibration_report.json','freeze.json'))
    paths=[case/name for name in gates]
    paths.extend(sorted((case/'runs').glob('*/run_config.json')))
    if not mock:paths.append(case/'runs/api_preflight/summary.json')
    for p in paths:
        if not p.is_file():continue
        data=json.loads(p.read_bytes())
        if data.get('mock',False) is not mock:continue
        if data.get('transport') not in modes:
            raise ValueError('Invalid archived transport in '+str(p))
        transports.add(data['transport'])
    if len(transports)>1: raise ValueError('Conflicting archived transport settings. Select the correct case workspace.')
    if transports:return next(iter(transports))
    if launch and launch.get('mock',False) is mock and launch.get('transport') in modes:
        return launch['transport']
    return json.loads((ROOT/'config.json').read_bytes()).get('packy_transport','http')

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command', choices=('all', 'calibrate', 'run', 'score', 'status', 'stop', 'resume', 'preflight', 'report'))
    ap.add_argument('--case', required=True)
    ap.add_argument('--model', choices=('gpt', 'seed'), default='gpt')
    ap.add_argument('--repeat', type=int, choices=(1, 2), default=1)
    ap.add_argument('--run-id')
    ap.add_argument('--transport', choices=('http', 'codex_cli'), default=None)
    ap.add_argument('--mock', action='store_true')
    ap.add_argument('--foreground', action='store_true')
    args = ap.parse_args(argv)
    case = resolve_case(args.case)
    if args.command == 'status':
        print(json.dumps(status(case), ensure_ascii=False, indent=2))
        return
    if args.command == 'stop':
        llm.atomic(case / 'STOP_REQUESTED.json', {'requested_at': time.time()})
        print('A stop request is saved. Pause after the current response or during a transport retry; retain all records.')
        return
    if args.command == 'report':
        from reporting import render_case
        print(render_case(case))
        return
    if args.command == 'resume':
        launch = json.loads((case / 'launch.json').read_text()) if (case / 'launch.json').exists() else {}
        if launch.get('mock'):
            args.mock = True
        if fixed_four(case):
            args.transport=resume_transport(case,launch,args.transport,args.mock)
        elif args.transport is None:
            args.transport=launch.get('transport','http')
        with lock(case):
            (case / 'STOP_REQUESTED.json').unlink(missing_ok=True)
        args.command = 'all'
    if args.transport is None:
        args.transport = json.loads((ROOT / 'config.json').read_text()).get('packy_transport', 'http')
    select_transport(args.transport)
    keys(args.mock)
    if args.command == 'all' and (not args.foreground):
        llm.check_stop(case)
        background(args, case)
    else:
        execute(args, case)
if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as e:
        print('[paused] ' + llm.redact(e or 'User interruption; saved records are resumable'), file=sys.stderr)
        sys.exit(2)
