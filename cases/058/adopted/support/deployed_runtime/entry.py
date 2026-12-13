"""Launch the original Fresh8 manager/supervisor with a verified recovery policy."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

# Existing managers retain their original child-entry path. Deployment may
# redirect that entry with an audited symlink; imports must follow its target.
sys.path.insert(0, str(Path(__file__).resolve().parent))


def install(root):
    sys.path.insert(0, str(root))
    import freeze
    import run_batch
    import supervisor
    import engine.run
    from engine import llm
    import transport_recovery as recovery
    import judge_recovery as judge
    from call_impl import recovered_call

    folder = Path(__file__).resolve().parent
    manifest = json.loads((folder / 'policy.json').read_bytes())
    if manifest['policy'] != recovery.POLICY or manifest['experiment_id'] != recovery.EXPERIMENT:
        raise RuntimeError('wrong_recovery_policy')
    if manifest.get('judge_truncation_policy') != judge.POLICY:
        raise RuntimeError('wrong_judge_truncation_policy')
    if manifest.get('early_disconnect_policy') != recovery.disconnect.POLICY:
        raise RuntimeError('wrong_early_disconnect_policy')
    if manifest.get('retry_deadline_policy') != recovery.RETRY_DEADLINE_POLICY:
        raise RuntimeError('wrong_retry_deadline_policy')
    for name, expected in manifest['files'].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError('recovery_source_changed')
    if (root != Path('/srv/example-project/legal_benchmark/CourtDec6Fresh8/current').resolve()
            or freeze.ROOT != root or freeze.verify()['version'] != recovery.VERSION
            or json.loads((root / 'config.json').read_bytes())['batch_id'] != recovery.EXPERIMENT):
        raise RuntimeError('wrong_recovery_deployment')
    recovery.ROOT = root
    import postamble_recovery
    if manifest.get('postamble_policy') != postamble_recovery.POLICY or manifest.get('juror_truncation_policy') != judge.JUROR_POLICY:
        raise RuntimeError('wrong_runtime_extension_policy')
    import identity_recovery
    if manifest.get('identity_receipt_policy') != identity_recovery.POLICY:
        raise RuntimeError('wrong_model_receipt_policy')
    import structured_recovery
    structured_recovery.install(root, manifest)
    import hard_deadline
    hard_deadline.install()
    import interface_repair
    interface_repair.install(root)
    postamble_recovery.install()
    import objective_registration
    if manifest.get('objective_registration_policy') != objective_registration.POLICY:
        raise RuntimeError('wrong_objective_registration_policy')
    objective_registration.install(root)
    llm.ResponsesBackend.call = recovery.serialize_call(recovered_call, llm.ResponsesBackend.call)
    old_unknown = run_batch.unknown_dispatch
    old_settle = engine.run.settle_inflight

    def unknown(run):
        recovery.prepare_run(run)
        return old_unknown(run)

    def settle(run, ledger):
        recovery.prepare_run(run)
        return old_settle(run, ledger)

    run_batch.unknown_dispatch = unknown
    engine.run.settle_inflight = settle

    def start_worker(case_id, run_name, mock):
        _, _, log = run_batch.worker_paths(case_id, run_name, mock)
        log.parent.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, '-B', '-u', str(folder / 'entry.py'), str(root / 'run_batch.py'),
                   '--worker', case_id, run_name]
        if mock:
            command.append('--mock')
        with log.open('a') as stream:
            return subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=stream,
                                    stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)

    def background(mock, selected, max_parallel, resume, selected_runs=run_batch.RUNS):
        if run_batch.lock_held(run_batch.LOCK):
            return {'already_running': True, 'pid': run_batch.read_state().get('manager_pid')}
        command = [sys.executable, '-B', '-u', str(folder / 'entry.py'), str(root / 'run_batch.py'),
                   '--foreground', '--max-parallel', str(max_parallel), '--cases', ','.join(selected),
                   '--runs', ','.join(selected_runs)]
        if not resume:
            command.append('--new')
        if mock:
            command.append('--mock')
        log = root / 'runtime_state/manager.log'
        with log.open('a') as stream:
            child = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=stream,
                                     stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
        result = {'pid': child.pid, 'started_epoch': __import__('time').time(), 'log': str(log),
                  'recovery_policy': recovery.POLICY}
        run_batch.atomic(root / 'runtime_state/manager.pid', result)
        return result

    import scheduler_recovery
    if manifest.get('scheduler_policy') != scheduler_recovery.POLICY:
        raise RuntimeError('wrong_scheduler_policy')
    scheduler_recovery.install(run_batch)
    run_batch.start_worker = start_worker
    run_batch.background = background
    structured_recovery.ensure_watcher(root, folder)
    return run_batch, supervisor


if __name__ == '__main__':
    os.umask(0o077)
    target = Path(sys.argv[1]).resolve()
    if target.name not in ('run_batch.py', 'supervisor.py'):
        raise RuntimeError('unsupported_native_entry')
    manager, guardian = install(target.parent)
    sys.argv = [str(target), *sys.argv[2:]]
    module = manager if target.name == 'run_batch.py' else guardian
    raise SystemExit(module.main())
