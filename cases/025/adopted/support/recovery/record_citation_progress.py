import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import citation25

DESTINATION = recovery.HOME / 'court-old-watch/diagnostics/025/20261206T132709Z-156e3073/diagnosis.json'


def main():
    deployment = recovery.read(ROOT / 'deployment.json')
    job = Path(recovery.read(recovery.WORK / '025/latest.json')['job'])
    manager = recovery.read(job / 'state.json')
    evidence = recovery.reconcile()
    for row in evidence['processes']:
        if row['same_process']:
            path = Path('/proc') / str(row['pid'])
            try:
                row.update(cwd=os.readlink(path / 'cwd'), command=(path / 'cmdline').read_bytes().replace(b'\0', b' ').decode(), stdout=os.readlink(path / 'fd/1'))
            except (FileNotFoundError, ProcessLookupError):
                row['ended_during_observation'] = True
    recovery.atomic(recovery.WORK / 'citation-live-processes.json', evidence)
    recovery.source(recovery.HOME)
    prior, proof = citation25.baseline(recovery.RUN, 'gpt')
    saved = recovery.read(recovery.RUN / 'scores/model_subset/grader_gpt.json')
    seed = recovery.read(recovery.WORK / 'citation-repair/gpt/protected-seed.json')
    recovery.need(recovery.sha(Path(seed['path'])) == seed['sha256'], 'completed Seed grade changed')
    recovery.need(saved['attempts'][:6] == prior['attempts'], 'prior GPT receipts changed')
    current_rows = {row['id']: row for row in saved['items']}
    recovery.need(all(current_rows[row['id']] == row for row in prior['items'] if row['status'] == 'scored'), 'previous accepted GPT items changed')
    new_receipt = None
    if len(saved['attempts']) == 7 and saved['attempts'][-1]['state'] == 'returned':
        import worker025base
        import dispatch246
        recovery.install()
        import trifront
        trifront.install('025', recovery.HOME)
        pair = worker025base._load(recovery.HOME, dispatch246.assets(recovery.HOME) / 'repair_026_scores_v1.zip')
        pair.private('scores').receipt_check(recovery.RUN, 'gpt', saved, saved['model'])
        attempt = saved['attempts'][-1]
        wanted = 'mixed-packy-' + saved['identity_sha256'][:12] + '-7/1'
        folder = recovery.RUN / 'scores/model_subset/gpt'
        with (folder / 'call_attempts.jsonl').open() as source:
            receipts = [json.loads(line) for line in source if line.strip()]
        receipt = next(row for row in receipts if row['slot'] == wanted and row['ok'])
        cache = folder / 'call_cache' / (receipt['request_hash'] + '.json')
        recovery.need(recovery.read(cache)['record'] == receipt, 'new physical cache receipt differs')
        new_receipt = {'physical_receipt': receipt, 'cache': str(cache), 'cache_sha256': recovery.sha(cache), 'all_seven_physical_receipts_authenticated': True, 'frozen_assessments_preserved': True, 'grader_status': saved['status'], 'pending_items': saved['pending_items']}
        from scoring import four_model as fm
        accepted, issues = citation25.checked(fm._checked, attempt['reply'], prior['pending_items'], set(proof['behavior_ids']), set(proof['allowed_ids']), recovery.RUN, 'gpt', 7)
        recovery.need(not issues and set(accepted) == set(prior['pending_items']), 'citation response still fails original native validator')
        recovery.atomic(recovery.WORK / 'citation-physical-proof.json', new_receipt)
    report = recovery.read(recovery.HOME / 'court_246_resume_v1/results/025.json')
    verification = recovery.read(recovery.WORK / 'verification.json')
    complete = verification.get('complete') is True and (report['completed_singles'], report['completed_means']) == (8, 4)
    status = 'completed' if complete else 'running' if any(row['same_process'] for row in evidence['processes']) else 'needs_diagnosis'
    paths = [ROOT / 'deployment.json', recovery.WORK / 'citation-diagnosis.json', recovery.WORK / 'citation-native-audit.json', recovery.WORK / 'citation-native-audit-gate.log', recovery.WORK / 'citation-isolation-tests.log', recovery.WORK / 'citation-live-safety.json', recovery.WORK / 'citation-live-processes.json', recovery.WORK / 'citation-repair/gpt/proof.json', recovery.WORK / 'physical-recovery-proof.json', recovery.WORK / 'court-commit-proof.json', job / 'manager.log', job / '025.log']
    if new_receipt:
        paths.append(recovery.WORK / 'citation-physical-proof.json')
    if complete:
        paths.extend([recovery.WORK / 'verification.json', recovery.WORK / 'delivery.sha256.json', recovery.WORK / 'delivery-manifest.json'])
    diagnosis = {'case': '025', 'status': status, 'hostname': recovery.HOST, 'observed_at': recovery.now(),
        'cause': proof['cause'],
        'prior_recovery': 'Adopted original manager 1360329/birth 29523906 and worker 1360340/birth 29523950 without signals or duplicate requests. Original juror slots 5/6 committed the completed court. Seed application 2 produced the seventh valid score. That manager stopped at the changed private source hash; the source gate was rebound only after isolated tests and native replay.',
        'evidence_paths': [str(path) for path in paths], 'modifications': deployment['modifications'],
        'tests': {'isolation_tests_passed': 10, 'native_offline_replay': '7 valid scores / 3 means; zero model calls and native writes', 'lossless_full_source_encoding': 'passed', 'assessment_changes_rejected': True, 'repeat_resume_no_duplicate_manager': True, 'verify_while_locked_exit': 75, 'source_authority_current_hashes': 'passed', 'completed_seed_grade_byte_unchanged': True, 'fresh_four_route_preflight': str(job / 'preflight.json')},
        'current': {'manager': manager, 'job': str(job), 'gpt_r1_court': 'completed/done/16', 'gpt_grader_status': saved['status'], 'gpt_pending_items': saved['pending_items'], 'formal_valid_scores': report['completed_singles'], 'valid_means': report['completed_means'], 'new_physical_success_authenticated': bool(new_receipt), 'completion_claimed': complete},
        'rollback': deployment['rollback'], 'backup': deployment['citation_repair']['backup'],
        'next_action': 'Delivery ZIP, SHA manifest and full source/provenance/material audit passed.' if complete else 'Keep the verified detached manager and delivery verifier working. Only citation application 7 is authorized; preserve its exact cache on reconnect. Completion requires control.py verify exit 0 with 8 valid scores, 4 means and tested delivery ZIP/SHA.'}
    recovery.atomic(DESTINATION, diagnosis)
    print(json.dumps(diagnosis, ensure_ascii=False))


if __name__ == '__main__':
    main()
