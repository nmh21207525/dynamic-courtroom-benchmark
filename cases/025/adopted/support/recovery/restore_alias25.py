import argparse
import contextlib
import fcntl
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
sys.path.insert(0, str(ROOT))
import recovery25 as recovery
import alias25


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--commit', action='store_true')
    options = parser.parse_args()
    def offline(event, args):
        if event.startswith('socket.') or event in ('subprocess.Popen', 'os.system', 'os.fork', 'os.posix_spawn'):
            raise RuntimeError('source alias restoration is offline')
    sys.addaudithook(offline)
    import pairbridge
    evidence = recovery.reconcile()
    recovery.need(not evidence['busy'], 'adopt existing native owner before alias restoration')
    with contextlib.ExitStack() as locks:
        for path in (*pairbridge._pairlocks(recovery.HOME), recovery.CASE / '.launch.lock', recovery.CASE / '.run.lock'):
            handle = locks.enter_context(path.open('rb'))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        recovery.install()
        import trifront
        import worker025base
        import dispatch246
        import case25
        import grade25
        trifront.install('025', recovery.HOME)
        pair = worker025base._load(recovery.HOME, dispatch246.assets(recovery.HOME) / 'repair_026_scores_v1.zip')
        native, case, vendor, detail, attestation = pair.bind_case(recovery.CASE.parent, '025', recovery.HOME / 'court_hub_fixed4_v4/pair_final_v2')
        native.select_transport('codex_cli')
        vendor.install_025_hook(native, case, detail[0], detail[1])
        pairbridge._add_025_score_codec(pair)
        length = pair.private('length')
        length.install_length_guard(native, case, vendor)
        pair.private('budget_policy').install(native, case)
        case25.install_court_codec(native, vendor, case, case25.FirstWire(case, {'status': 'completed'}), length)
        from scoring import four_model as fm
        from scoring import mixed_four as mixed
        saved_path = recovery.RUN / 'scores/model_subset/grader_gpt.json'
        raw = saved_path.read_bytes()
        baseline = (alias25.BASE / 'alias-before.json').read_bytes()
        recovery.need(raw == baseline, 'alias checkpoint changed; do not repeat offline restoration')
        saved = json.loads(raw)
        peer_path = recovery.RUN / 'scores/model_subset/grader_seed.json'
        peer_sha = recovery.sha(peer_path)
        prior_summary = recovery.read(recovery.RUN / 'scores/summary.json')
        writes = {}
        replayed = {}
        ordinary_compare = grade25.compare
        def compare(snapshot, replay):
            if snapshot != saved:
                return ordinary_compare(snapshot, replay)
            recovery.need(replay['attempts'] == saved['attempts'] and replay['identity_sha256'] == saved['identity_sha256'], 'alias replay changed request provenance')
            recovery.need(replay['status'] == 'completed' and not replay['pending_items'] and not replay['validation_issues'], 'alias replay incomplete')
            current = {row['id']: row for row in replay['items']}
            recovery.need(all(current[row['id']] == row for row in saved['items'] if row['status'] == 'scored'), 'alias replay changed accepted item')
            for row in saved['attempts'][-1]['reply']['items']:
                recovery.need(all(current[row['id']][key] == row[key] for key in ('id', 'score', 'reason')), 'alias replay changed frozen assessment')
            replayed.update(replay)
        def capture(path, value):
            recovery.need(Path(path).is_relative_to(recovery.RUN / 'scores'), 'offline proposal outside selected score directory')
            writes[str(path)] = value
        with grade25.installed(pair, case, lambda: False), patch.object(grade25, 'compare', compare), patch.object(fm, 'save', capture), patch.object(mixed, 'save', capture), patch.object(mixed, 'write_csv', lambda *args: None), patch.object(mixed, 'summarize_fixed', lambda *args: None):
            result = mixed.grade_fixed(case, recovery.RUN, graders=(), mock=False)
        recovery.need(replayed and result['status'] == 'completed', 'offline reconstruction did not complete')
        recovery.need(result['scores']['seed'] == prior_summary['scores']['seed'] and recovery.sha(peer_path) == peer_sha, 'offline reconstruction changed valid Seed score')
        pair.private('scores').receipt_check(recovery.RUN, 'gpt', replayed, replayed['model'])
        proposal = {'protocol': alias25.VERSION, 'case': '025', 'time': recovery.now(), 'passed': True, 'model_calls': 0, 'native_writes': 0, 'source_snapshot_sha256': alias25.digest(raw), 'replayed': replayed, 'summary': result, 'proposed_writes': writes, 'completed_seed_sha256': peer_sha}
        dry_path = recovery.WORK / 'alias-native-dry-run.json'
        if not options.commit:
            recovery.atomic(dry_path, proposal)
            print(json.dumps({'passed': True, 'native_writes': 0, 'model_calls': 0, 'status': result['status']}))
            return
        tested = recovery.read(dry_path)
        recovery.need(tested['passed'] and tested['model_calls'] == tested['native_writes'] == 0 and all(tested[key] == proposal[key] for key in ('source_snapshot_sha256', 'replayed', 'summary', 'proposed_writes', 'completed_seed_sha256')), 'commit differs from isolated native reconstruction')
        backup = Path(recovery.read(recovery.WORK / 'alias-backup.json')['backup'])
        recovery.need((backup / 'native-scores/model_subset/grader_gpt.json').read_bytes() == raw, 'native rollback snapshot missing')
        fm.save(saved_path, replayed)
        for name, value in writes.items():
            mixed.save(Path(name), value)
        rows = [dict(row, combined_grader=grader) for grader, score in result['scores'].items() for row in score['items']]
        mixed.write_csv(recovery.RUN / 'scores/items.csv', rows, ['combined_grader', 'id', 'title', 'owner', 'status', 'score', 'max_points', 'evidence', 'reason'])
        with grade25.installed(pair, case, lambda: False):
            audit = worker025base._audit(recovery.HOME, pair, recovery.CASE.parent)
        recovery.need((audit['completed_singles'], audit['completed_means']) == (8, 4), 'committed alias grade failed full native audit')
        previous = recovery.read(recovery.HOME / 'court_246_resume_v1/results/025.json')
        for category in ('singles', 'means'):
            for original, current in zip(previous[category], audit[category]):
                if original['status'] == 'completed':
                    recovery.need(all(current.get(key) == original.get(key) for key in ('points', 'maximum', 'percent', 'mean_percent')), 'previous score changed during full native audit')
        worker025base.atom(recovery.HOME / 'court_246_resume_v1/results/025.json', audit)
        recovery.need(recovery.sha(peer_path) == peer_sha, 'valid Seed score changed after commit')
        recovery.atomic(recovery.WORK / 'alias-native-commit.json', {'protocol': alias25.VERSION, 'time': recovery.now(), 'passed': True, 'model_calls': 0, 'audit': audit, 'source_snapshot_sha256': alias25.digest(raw), 'saved_snapshot_sha256': recovery.sha(saved_path), 'backup': str(backup)})
        print(json.dumps({'committed': True, 'model_calls': 0, 'valid_scores': 8, 'valid_means': 4}))


if __name__ == '__main__':
    main()
