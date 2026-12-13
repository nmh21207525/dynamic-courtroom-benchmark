import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
sys.path.insert(0, str(ROOT))
import recovery25 as recovery
import diagnose_citations


def main():
    evidence = recovery.reconcile()
    recovery.atomic(recovery.WORK / 'citation-deploy-locks.json', evidence)
    recovery.need(not evidence['busy'], 'existing native owner must finish before citation deployment')
    audit = recovery.read(recovery.WORK / 'citation-native-audit.json')
    recovery.need(audit['passed'] and audit['model_calls'] == audit['native_writes'] == 0, 'offline native source replay has not passed')
    test_log = recovery.WORK / datetime.datetime.now(datetime.timezone.utc).strftime('citation-isolation-tests-%Y%m%dT%H%M%S.log')
    with test_log.open('xb') as output:
        test = subprocess.run([sys.executable, '-m', 'unittest', '-v', 'test_citation25', 'test_recovery25'], stdout=output, stderr=subprocess.STDOUT, cwd=ROOT)
    recovery.need(test.returncode == 0, 'citation isolation tests failed')
    backup = recovery.WORK / 'backups' / datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S-citation-deploy')
    backup.mkdir()
    for name in ('launcher.zip', 'deployment.json', 'citation25.py', 'recovery25.py', 'deploy_citations.py', 'test_citation25.py'):
        shutil.copy2(ROOT / name, backup / name)
    shutil.copy2(recovery.WORK / 'authority.json', backup / 'authority.json')
    folder = recovery.WORK / 'citation-repair/gpt'
    raw, proof, data, behavior, allowed = diagnose_citations.analyze()
    if folder.exists():
        import citation25
        current = recovery.read(recovery.RUN / 'scores/model_subset/grader_gpt.json')
        recovery.need(current['attempts'][:6] == json.loads(raw)['attempts'], 'citation authority original attempts changed')
        recovery.need(len(current['attempts']) == 6 or citation25.unsent(recovery.RUN, 'gpt', current), 'citation authority already used or source changed')
    else:
        folder.mkdir(parents=True)
        (folder / 'before.json').write_bytes(raw)
        recovery.atomic(folder / 'proof.json', proof)
    seed_path = recovery.RUN / 'scores/model_subset/grader_seed.json'
    seed = recovery.read(seed_path)
    recovery.need(seed['status'] == 'completed', 'adopt and finish existing Seed scoring first')
    recovery.atomic(folder / 'protected-seed.json', {'path': str(seed_path), 'sha256': recovery.sha(seed_path)})
    from build import build
    built = build()
    authority = recovery.read(recovery.WORK / 'authority.json')
    source_paths = set(authority['source_hashes']) | {str(ROOT / name) for name in ('citation25.py', 'diagnose_citations.py', 'test_citation25.py', 'audit_citations.py', 'deploy_citations.py', 'README.md', 'build.py')}
    source_paths |= {str(folder / name) for name in ('before.json', 'proof.json', 'protected-seed.json')}
    source_paths |= {str(path) for path in folder.glob('unsent-*.json')}
    source_paths.add(str(recovery.WORK / 'citation-native-audit.json'))
    authority.update(issued_at=recovery.now(), citation_repair_protocol=proof['protocol'])
    authority['source_hashes'] = {name: recovery.sha(Path(name)) for name in sorted(source_paths)}
    recovery.atomic(recovery.WORK / 'authority.json', authority)
    deployment = recovery.read(ROOT / 'deployment.json')
    deployment.update(resealed_at=recovery.now(), source_hashes=authority['source_hashes'], launcher_sha256=built['launcher_sha256'])
    deployment['citation_repair'] = {'protocol': proof['protocol'], 'backup': str(backup), 'initial_backup': str(recovery.WORK / 'backups/20261206T133407-citation'),
        'source_snapshot': str(folder / 'before.json'), 'proof': str(folder / 'proof.json'), 'application_numbers': [7], 'scope': ['gpt_r1/gpt'],
        'frozen': 'Every previous attempt, accepted item, and final pending item score/reason; only evidence IDs may change',
        'offline_native_audit': str(recovery.WORK / 'citation-native-audit.json'), 'tests': str(test_log), 'test_exit': test.returncode,
        'rollback': deployment['rollback'], 'restore_files_after_owner_exits': ['launcher.zip', 'recovery25.py', 'build.py', 'deployment.json', 'work/authority.json']}
    deployment['modifications'].append('one source-bound GPT citation-only application; immutable assessment and unmodified native validators; completed Seed grade reused')
    deployment['tests']['exact_unsent_gate_repair'] = {'returncode': test.returncode, 'log': str(test_log),
        'scope': 'exact rejected physical hash only; original assessments, protected scores and native validators preserved',
        'offline_native_audit': str(recovery.WORK / 'citation-native-audit.json')}
    deployment['exact_unsent_gate_repair'] = {'proof': str(folder / 'unsent-proof.json'),
        'snapshot': str(folder / 'unsent-before.json'), 'backup': str(backup),
        'original_rejection_preserved': True, 'additional_application_numbers': [],
        'repair': 'Permit only the same source-bound application 7 physical request rejected locally before transport.'}
    recovery.atomic(ROOT / 'deployment.json', deployment)
    print(json.dumps({'deployed': True, 'launcher_sha256': built['launcher_sha256'], 'proof': str(folder / 'proof.json'), 'tests': test.returncode}))


if __name__ == '__main__':
    main()
