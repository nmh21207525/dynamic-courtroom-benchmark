"""The independent revision grades registered original failures only."""
import fcntl, json, os, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def grade_registered(version):
    from launch_gate import require_case_ready
    from scoring.formal import grade_formal, save
    registry = json.loads((ROOT / 'failure_scoring_registry.json').read_bytes())
    state = ROOT / 'runtime_state'; state.mkdir(mode=0o700, exist_ok=True)
    with (state / 'failure_scoring.lock').open('a+') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Existing failure-scoring worker retained.'); return 0
        results = []
        for relative, registration in registry['runs'].items():
            case = ROOT / 'cases' / registration['case_id']; run = ROOT / relative
            os.environ['COURT_CASE_ID'] = case.name
            require_case_ready(case.name, version)
            save(state / 'failure_scoring.json', {'status': 'grading', 'pid': os.getpid(), 'freeze_version': version,
                'case_id': case.name, 'run': run.name, 'court_termination': 'agent_failure',
                'dual_scoring_completed': False, 'new_lawyer_trials': 0, 'started_epoch': time.time()})
            try: result = grade_formal(case, run)
            except Exception as error:
                from engine.llm import redact
                save(state / 'failure_scoring.json', {'status': 'grading_failure', 'pid': os.getpid(),
                    'freeze_version': version, 'case_id': case.name, 'run': run.name, 'court_termination': 'agent_failure',
                    'dual_scoring_completed': False, 'error_type': type(error).__name__, 'error': redact(error),
                    'error_counts_as_lawyer_loss': False, 'new_lawyer_trials': 0, 'ended_epoch': time.time()})
                raise
            if result['status'] != 'completed' or not result.get('dual_scoring_completed'):
                raise RuntimeError('failure_dual_scores_not_complete')
            results.append({'case_id': case.name, 'run': run.name, 'court_termination': result['court_termination'],
                'actual_termination_round': result['actual_termination_round'], 'dual_scoring_completed': True,
                'scores': {k: {'points': v['points'], 'possible': v['possible']} for k, v in result['graders'].items()}})
        save(state / 'failure_scoring.json', {'status': 'completed', 'pid': os.getpid(), 'freeze_version': version,
            'new_lawyer_trials': 0, 'results': results, 'ended_epoch': time.time()})
        print(json.dumps(results, ensure_ascii=False)); return 0
