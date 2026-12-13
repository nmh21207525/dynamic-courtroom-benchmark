"""Restore frozen count metadata and derive totals from unchanged grader replies."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

POLICY = 'fresh8-frozen-count-registration-v1-20261210'
COUNTS = {'050': ('C01',), '051': ('C01',), '052': ('C01', 'C02')}


def registry(root):
    result = {}
    for cid, expected in COUNTS.items():
        path = Path(root) / 'cases' / cid / 'world/manifest.json'
        manifest = json.loads(path.read_bytes())
        counts = tuple(row['charge_id'] for row in manifest['charges'])
        if manifest['case_id'] != 'CA-PILOT-' + cid or counts != expected:
            raise RuntimeError('frozen_count_manifest_mismatch:' + cid)
        result[manifest['case_id']] = counts
    return result


def install_registry(root):
    from engine import output_exports
    expected = registry(root)
    previous = getattr(output_exports, 'FINAL_JURY_COUNTS', {})
    for cid, counts in expected.items():
        if cid in previous and tuple(previous[cid]) != counts:
            raise RuntimeError('conflicting_final_count_registration:' + cid)
    output_exports.FINAL_JURY_COUNTS = {**previous, **expected}
    return expected


def legacy_snapshot(case, run):
    from engine import output_exports
    from scoring import formal
    original = getattr(output_exports, 'FINAL_JURY_COUNTS', None)
    # The original export has no registration attribute. Restore it exactly
    # while computing the old binding, in this single-threaded repair process.
    if original is not None:
        del output_exports.FINAL_JURY_COUNTS
    try:
        return formal._snapshot(case, run)
    finally:
        if original is not None:
            output_exports.FINAL_JURY_COUNTS = original


def validate_delta(old, new):
    from scoring import formal
    if (old['mock'] or new['mock'] or not old['completion'].get('complete')
            or old['completion'] != new['completion']):
        raise RuntimeError('count_repair_requires_verified_native_completion')
    changed = {key for key in set(old['binding']) | set(new['binding'])
               if old['binding'].get(key) != new['binding'].get(key)}
    if changed != {'objective_sha256'} or old['payload'] != new['payload']:
        raise RuntimeError('count_repair_changed_nonobjective_input')
    before = {row['id']: row for row in old['objective']}
    after = {row['id']: row for row in new['objective']}
    if (set(before) != set(after) or 'O01' not in before
            or any(before[key] != after[key] for key in before if key != 'O01')
            or before['O01']['status'] != 'pending' or before['O01'].get('score') is not None
            or after['O01']['status'] != 'scored' or not after['O01'].get('evidence')
            or before['O01']['max_points'] != after['O01']['max_points']):
        raise RuntimeError('count_repair_not_missing_O01_registration')
    if (formal.digest(old['objective']) != old['binding']['objective_sha256']
            or formal.digest(new['objective']) != new['binding']['objective_sha256']):
        raise RuntimeError('count_repair_objective_binding_mismatch')


def tree_hashes(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob('*')) if p.is_file()}


def prepare(run, old, new):
    """Create a derived directory; preserve the original immutable round files."""
    from scoring import formal
    validate_delta(old, new)
    out = run / 'formal_scores'
    if formal.load(out / 'binding.json') != old['binding']:
        raise RuntimeError('count_repair_old_binding_mismatch')
    before = {name: formal._accepted(out, old['binding_sha256'], name, old)
              for name in formal.GRADERS}
    staging = run / ('.formal_scores_count_registration_' + new['binding_sha256'])
    if staging.exists():
        # An uncommitted staging copy is never used as original model evidence.
        shutil.rmtree(staging)
    shutil.copytree(out, staging)
    formal.save(staging / 'binding.json', new['binding'])
    formal.save(staging / 'objective-items.json', new['objective'])
    for name in formal.GRADERS:
        for folder in sorted((staging / name / 'rounds').glob('[0-9]*')):
            plan = formal.load(folder / 'plan.json')
            plan['binding_sha256'] = new['binding_sha256']
            formal.save(folder / 'plan.json', plan)
            result = formal.load(folder / 'result.json')
            if result is not None:
                result['plan_sha256'] = formal.digest(plan)
                formal.save(folder / 'result.json', result)
        grade = formal.load(staging / ('grader_' + name + '.json'))
        if grade is not None:
            grade['binding_sha256'] = new['binding_sha256']
            formal.save(staging / ('grader_' + name + '.json'), grade)
        after = formal._accepted(staging, new['binding_sha256'], name, new)
        if before[name][:5] != after[:5]:
            raise RuntimeError('count_repair_changed_accepted_assessment')
        if bool(before[name][5]) != bool(after[5]):
            raise RuntimeError('count_repair_changed_pending_round')
    summary = formal.load(staging / 'summary.json', {})
    summary['binding_sha256'] = new['binding_sha256']
    summary.pop('summary_sha256', None)
    summary['graders'] = {}
    for name, accepted in before.items():
        items, severe, history, proofs, issues, pending = accepted
        if not pending and not issues and set(items) == {i['id'] for i in new['subjective']}:
            summary['graders'][name] = formal._total(new, {
                'items': [items[i['id']] for i in new['subjective']],
                'severe_errors': list(severe.values())}, 'combined_rubric')
    summary['status'] = 'completed' if len(summary['graders']) == len(formal.GRADERS) else 'grading'
    if summary['status'] == 'completed':
        summary['summary_sha256'] = formal.digest(summary)
    formal.save(staging / 'summary.json', summary)
    proof = {'policy': POLICY, 'case': run.parents[1].name, 'run': run.name,
             'original_binding_sha256': old['binding_sha256'], 'binding_sha256': new['binding_sha256'],
             'original_files': tree_hashes(out), 'derived_files': tree_hashes(staging),
             'changed_binding_fields': ['objective_sha256'], 'model_requests': 0,
             'raw_responses_and_receipts_unchanged': True,
             'objective_before': old['objective'], 'objective_after': new['objective']}
    formal.save(staging / 'count_registration_derivation.json', proof)
    return staging, proof


def complete_transaction(run, transaction):
    from scoring import formal
    out = run / 'formal_scores'
    stage = run / transaction['staging_name']
    history = run / 'formal_score_history' / POLICY / transaction['original_binding_sha256']
    # Validate identity before every rename, including restart after either rename.
    old_binding = transaction['original_binding_sha256']
    new_binding = transaction['binding_sha256']
    if out.exists() and formal.digest(formal.load(out / 'binding.json')) == old_binding:
        if tree_hashes(out) != transaction['original_files']:
            raise RuntimeError('count_repair_original_changed_before_commit')
        if history.exists():
            raise RuntimeError('count_repair_history_already_exists')
        history.parent.mkdir(parents=True, exist_ok=True)
        os.rename(out, history)
    if not out.exists():
        if not history.is_dir() or tree_hashes(history) != transaction['original_files']:
            raise RuntimeError('count_repair_original_history_missing')
        if formal.digest(formal.load(stage / 'binding.json')) != new_binding:
            raise RuntimeError('count_repair_staged_binding_changed')
        actual = tree_hashes(stage)
        actual.pop('count_registration_derivation.json', None)
        if actual != transaction['derived_files']:
            raise RuntimeError('count_repair_staged_files_changed')
        os.rename(stage, out)
    if (formal.digest(formal.load(out / 'binding.json')) != new_binding
            or tree_hashes(history) != transaction['original_files']):
        raise RuntimeError('count_repair_commit_identity_mismatch')
    formal.save(run / 'count_registration_repair.json', {
        **transaction, 'status': 'committed', 'history': str(history), 'committed_epoch': time.time()})


def repair(case, run):
    from scoring import formal
    if case.name not in COUNTS:
        return False
    transaction_path = run / 'count_registration_transaction.json'
    transaction = formal.load(transaction_path)
    if transaction and not (run / 'count_registration_repair.json').exists():
        complete_transaction(run, transaction)
    out = run / 'formal_scores'
    binding = formal.load(out / 'binding.json')
    if binding is None:
        return False
    new = formal._snapshot(case, run)
    if binding == new['binding']:
        return False
    old = legacy_snapshot(case, run)
    stage, proof = prepare(run, old, new)
    transaction = {**proof, 'staging_name': stage.name, 'prepared_epoch': time.time()}
    formal.immutable(transaction_path, transaction)
    complete_transaction(run, transaction)
    return True


def install(root):
    from scoring import formal
    install_registry(root)
    original = formal.grade_formal

    def grade(case, run, mock=False, score_mode='combined_rubric'):
        case, run = formal._paths(case, run, mock=mock)
        if not mock:
            repair(case, run)
        return original(case, run, mock=mock, score_mode=score_mode)

    formal.grade_formal = grade
