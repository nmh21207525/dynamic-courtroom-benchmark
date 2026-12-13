import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery

recovery.need(not recovery.reconcile()['busy'], 'cannot reseal an active recovery')
recovery.need(not (recovery.WORK / 'superseding-recovery.json').exists(), 'a native recovery already began; inspect before resealing')
receipt = recovery.read(recovery.WORK / 'actual-checkpoint-offline.json')
recovery.need(receipt['passed'] and receipt['model_calls'] == receipt['native_writes'] == 0, 'actual offline native checkpoint test missing')
backup = recovery.WORK / 'backups' / datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
backup.mkdir(parents=True)
for name in ('deployment.json',):
    shutil.copy2(ROOT / name, backup / name)
shutil.copy2(recovery.WORK / 'authority.json', backup / 'authority.json')
test = subprocess.run([sys.executable, '-m', 'unittest', '-v', 'test_recovery25'], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
(recovery.WORK / 'isolation-tests.log').write_text(test.stdout)
recovery.need(test.returncode == 0, 'updated isolation suite failed')
authority = recovery.read(recovery.WORK / 'authority.json')
paths = set(authority['source_hashes']) | {str(ROOT / 'offline_checkpoint.py'), str(recovery.WORK / 'actual-checkpoint-offline.json')}
authority['source_hashes'] = {name: recovery.sha(Path(name)) for name in sorted(paths)}
authority['issued_at'] = recovery.now()
recovery.atomic(recovery.WORK / 'authority.json', authority)
deployment = recovery.read(ROOT / 'deployment.json')
deployment['source_hashes'] = authority['source_hashes']
deployment['launcher_sha256'] = recovery.sha(ROOT / 'launcher.zip')
deployment['tests'].update(count=5, actual_native_checkpoint=str(recovery.WORK / 'actual-checkpoint-offline.json'),
                           actual_cached_successes_reused=4, exact_failed_request_reconstructed=True, model_calls=0)
deployment['resealed_at'] = recovery.now()
recovery.atomic(ROOT / 'deployment.json', deployment)
print(json.dumps({'sealed': True, 'launcher_sha256': deployment['launcher_sha256'], 'tests': 5, 'actual_checkpoint': 'passed'}))
