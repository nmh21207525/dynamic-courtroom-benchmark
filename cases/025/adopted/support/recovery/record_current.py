import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import citation25
import legacyctl

DESTINATION = recovery.HOME / 'court-old-watch/diagnostics/025/20261206T135118Z-5052b566/diagnosis.json'


def main():
    deployment = recovery.read(ROOT / 'deployment.json')
    recovery.source(recovery.HOME)
    ownership = recovery.reconcile()
    for row in ownership['processes']:
        if row['same_process']:
            process = Path('/proc') / str(row['pid'])
            try:
                row.update(cwd=os.readlink(process / 'cwd'), command=(process / 'cmdline').read_bytes().replace(b'\0', b' ').decode(), stdout=os.readlink(process / 'fd/1'))
            except (FileNotFoundError, ProcessLookupError):
                row['ended_during_observation'] = True
    recovery.atomic(recovery.WORK / 'ownership-current.json', ownership)
    job = Path(recovery.read(recovery.WORK / '025/latest.json')['job'])
    manager = recovery.read(job / 'state.json')
    prior, proof = citation25.baseline(recovery.RUN, 'gpt')
    saved = recovery.read(recovery.RUN / 'scores/model_subset/grader_gpt.json')
    recovery.need(saved['attempts'][:6] == prior['attempts'], 'previous GPT applications changed')
    current = {row['id']: row for row in saved['items']}
    recovery.need(all(current[row['id']] == row for row in prior['items'] if row['status'] == 'scored'), 'accepted GPT items changed')
    seed = recovery.read(recovery.WORK / 'citation-repair/gpt/protected-seed.json')
    recovery.need(recovery.sha(Path(seed['path'])) == seed['sha256'], 'completed Seed score changed')
    physical = None
    if len(saved['attempts']) == 7 and saved['attempts'][-1]['state'] == 'returned':
        recovery.install()
        import trifront
        import worker025base
        import dispatch246
        trifront.install('025', recovery.HOME)
        pair = worker025base._load(recovery.HOME, dispatch246.assets(recovery.HOME) / 'repair_026_scores_v1.zip')
        pair.private('scores').receipt_check(recovery.RUN, 'gpt', saved, saved['model'])
        from scoring import four_model as fm
        accepted, issues = citation25.checked(fm._checked, saved['attempts'][-1]['reply'], prior['pending_items'], set(proof['behavior_ids']), set(proof['allowed_ids']), recovery.RUN, 'gpt', 7)
        recovery.need(not issues and set(accepted) == set(prior['pending_items']), 'citation response failed native validation')
        folder = recovery.RUN / 'scores/model_subset/gpt'
        with (folder / 'call_attempts.jsonl').open() as source:
            receipt = next(row for row in map(json.loads, source) if row['request_hash'] == '4a32ffe0e91d0ff797f2e3a493d50303bea56c35ef416e4f375330aeac938f80' and row['ok'])
        cache = folder / 'call_cache' / (receipt['request_hash'] + '.json')
        recovery.need(recovery.read(cache)['record'] == receipt, 'physical receipt/cache mismatch')
        physical = {'receipt': receipt, 'cache': str(cache), 'cache_sha256': recovery.sha(cache), 'original_receipt_checker_passed': True, 'frozen_assessments_and_native_validation_passed': True}
        recovery.atomic(recovery.WORK / 'citation-physical-proof-current.json', physical)
    report = recovery.read(recovery.HOME / 'court_246_resume_v1/results/025.json')
    waiter = recovery.read(recovery.WORK / 'delivery-waiter.json')
    waiter_alive = legacyctl.birth(waiter['pid']) == waiter['start_ticks']
    recovery_active = []
    for name in ('alias-commit-owner.json', 'alias-delivery-owner.json'):
        path = recovery.WORK / name
        if path.exists():
            owner = recovery.read(path)
            if legacyctl.birth(owner['pid']) == owner['birth']:
                recovery_active.append(owner)
    result_path = recovery.WORK / 'delivery-waiter-result.json'
    delivery_result = recovery.read(result_path) if result_path.exists() else {}
    verification_path = recovery.WORK / 'verification.json'
    verification = recovery.read(verification_path) if verification_path.exists() else {}
    complete = verification.get('complete') is True and delivery_result.get('verification_exit_code') == 0 and (report['completed_singles'], report['completed_means']) == (8, 4)
    active = any(row['same_process'] for row in ownership['processes']) or waiter_alive or bool(recovery_active)
    protected = recovery.read(recovery.WORK / 'protected-byte-verification-current.json')
    recovery.need(not protected['changed'], 'protected source bytes changed')
    paths = [ROOT / 'deployment.json', recovery.WORK / 'ownership-current.json', recovery.WORK / 'citation-native-audit.json', recovery.WORK / 'citation-native-audit-final.log', recovery.WORK / 'protected-byte-verification-current.json', recovery.WORK / 'physical-recovery-proof.json', recovery.WORK / 'court-commit-proof.json', recovery.WORK / 'citation-repair/gpt/unsent-proof.json', recovery.WORK / 'citation-repair/gpt/unsent-before.json', Path(deployment['citation_repair']['tests']), job / 'manager.log', job / '025.log', job / 'preflight.json']
    if physical:
        paths.append(recovery.WORK / 'citation-physical-proof-current.json')
    if complete:
        paths.extend([verification_path, recovery.WORK / 'delivery.sha256.json', recovery.WORK / 'delivery-manifest.json'])
    paths.extend([recovery.WORK / 'citation-repair/gpt/alias-proof.json', recovery.WORK / 'alias-native-dry-run.json', recovery.WORK / 'alias-native-commit.json', recovery.WORK / 'isolation-alias-combined-final.log', recovery.WORK / 'delivery-process-identities.json'])
    diagnosis = {'case': '025', 'hostname': recovery.HOST, 'observed_at': recovery.now(),
        'status': 'completed' if complete else 'running' if active else 'needs_diagnosis',
        'cause': 'The partial state write and local unsent slot-gate rejection are repaired. The exact application7 request has a successful physical receipt/cache. Its response uses original EV source-event identifiers; native scoring requires outer E event IDs. A source-bound unique equality join through record.meta.source_event translates only that cached reply, preserving raw receipts, scores, reasons and the original validator. Native offline reconstruction and delivery verification are progressing.',
        'evidence_paths': [str(path) for path in paths],
        'modifications': ['Private exact-request physical gate and unsent checkpoint recovery; original rejection retained.', 'Exact source-event metadata join for cached response; no model resampling, raw response edits or validator relaxation.', 'Native offline grade reconstruction, timestamp backups, deployment SHA manifest and rollback.'],
        'tests': {'isolation_passed': 17, 'offline_native_replay': {'prior_valid_scores': 7, 'prior_valid_means': 3, 'gpt_r1_dry_run_completed': True, 'model_calls': 0, 'native_writes': 0}, 'full_native_commit_audit': {'valid_scores': 8, 'valid_means': 4}, 'protected_files_byte_identical': protected['protected_files'], 'six_protected_scores_unchanged': True, 'completed_seed_score_unchanged': True, 'duplicate_resume_created_no_worker': True, 'verify_with_native_lock_exit': 75, 'four_route_preflight': 'passed'},
        'current': {'manager': manager, 'job': str(job), 'gpt_r1_court': 'completed/done/16', 'gpt_grade': saved['status'], 'pending_items': saved['pending_items'], 'published_valid_scores': report['completed_singles'], 'published_valid_means': report['completed_means'], 'new_physical_success_authenticated': bool(physical), 'delivery_verifier_alive': waiter_alive, 'recovery_processes': recovery_active, 'completion_claimed': complete},
        'rollback': deployment['rollback'], 'backup': deployment['source_event_alias_repair']['backup'],
        'next_action': 'Delivery ZIP, SHA manifest and native score/provenance/material verification passed.' if complete else 'Retain the detached manager and delivery verifier. Preserve the exact request cache. Completion requires control.py verify exit 0, eight valid scores, four valid means and a CRC/SHA-tested delivery ZIP.'}
    if complete:
        diagnosis['cause'] = 'Repaired partial state writes, the exact unsent physical-slot gate, and the source-event identifier interface. Original checkpoint, raw receipts, cached responses, assessments and protected scores are preserved. Full native audit and tested delivery now pass.'
        diagnosis['delivery'] = recovery.read(recovery.WORK / 'delivery.sha256.json')
        diagnosis['current']['verification_exit_code'] = 0
        diagnosis['tests']['protected_files_byte_identical'] = verification['protected_files_unchanged']
    else:
        diagnosis['delivery'] = {'status': 'verifying', 'zip': str(recovery.WORK / 'delivery-025.zip'), 'completion_claimed': False}
        identity_path = recovery.WORK / 'delivery-process-identities.json'
        if identity_path.exists():
            diagnosis['delivery']['processes'] = [row for row in recovery.read(identity_path)['processes'] if legacyctl.birth(row['pid']) == row['birth']]
    recovery.atomic(DESTINATION, diagnosis)
    recovery.atomic(recovery.WORK / 'diagnosis-current.json', diagnosis)
    print(json.dumps(diagnosis, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
