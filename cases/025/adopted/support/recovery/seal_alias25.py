import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery


def main():
    recovery.need(not recovery.reconcile()['busy'], 'native alias replay must finish before deployment')
    dry = recovery.read(recovery.WORK / 'alias-native-dry-run.json')
    recovery.need(dry['passed'] and dry['model_calls'] == dry['native_writes'] == 0 and dry['summary']['status'] == 'completed', 'isolated native alias replay missing')
    log_path = recovery.WORK / 'isolation-alias-combined-final.log'
    with log_path.open('xb') as output:
        tested = subprocess.run([sys.executable, '-m', 'unittest', '-v', 'test_citation25', 'test_recovery25', 'test_alias25'], cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)
    recovery.need(tested.returncode == 0, 'alias isolation suite failed')
    from build import build
    built = build()
    authority = recovery.read(recovery.WORK / 'authority.json')
    paths = set(authority['source_hashes'])
    paths.update(str(ROOT / name) for name in ('alias25.py', 'prepare_alias25.py', 'restore_alias25.py', 'seal_alias25.py', 'test_alias25.py'))
    paths.update(str(recovery.WORK / name) for name in ('alias-native-dry-run.json', 'alias-isolation-result.json', 'citation-repair/gpt/alias-before.json', 'citation-repair/gpt/alias-proof.json'))
    authority.update(issued_at=recovery.now(), alias_protocol='025-exact-source-event-alias-v1')
    authority['source_hashes'] = {name: recovery.sha(Path(name)) for name in sorted(paths)}
    recovery.atomic(recovery.WORK / 'authority.json', authority)
    deployment = recovery.read(ROOT / 'deployment.json')
    backup = recovery.read(recovery.WORK / 'alias-backup.json')['backup']
    deployment.update(resealed_at=recovery.now(), source_hashes=authority['source_hashes'], launcher_sha256=built['launcher_sha256'])
    deployment['source_event_alias_repair'] = {'protocol': authority['alias_protocol'], 'backup': backup, 'proof': str(recovery.WORK / 'citation-repair/gpt/alias-proof.json'), 'snapshot': str(recovery.WORK / 'citation-repair/gpt/alias-before.json'), 'dry_run': str(recovery.WORK / 'alias-native-dry-run.json'), 'tests': str(log_path), 'test_exit': tested.returncode, 'network_calls': 0, 'new_model_applications': 0, 'commit_command': [sys.executable, str(ROOT / 'restore_alias25.py'), '--commit'], 'rollback': deployment['rollback']}
    deployment['modifications'].append('Exact cached application7 source_event-to-event_id metadata join; raw receipts and assessments unchanged; original validator and native provenance replay retained')
    recovery.atomic(ROOT / 'deployment.json', deployment)
    recovery.source(recovery.HOME)
    print(json.dumps({'sealed': True, 'launcher_sha256': built['launcher_sha256'], 'tests': tested.returncode, 'offline_only': True}))


if __name__ == '__main__':
    main()
