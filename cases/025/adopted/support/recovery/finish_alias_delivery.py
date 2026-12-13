import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import legacyctl


def main():
    owner = recovery.read(recovery.WORK / 'alias-commit-owner.json')
    while legacyctl.birth(owner['pid']) == owner['birth']:
        time.sleep(20)
    proof_path = recovery.WORK / 'alias-native-commit.json'
    recovery.need(proof_path.exists() and recovery.read(proof_path)['passed'], 'offline alias commit did not finish; retain evidence without retries')
    recovery.need(not recovery.reconcile()['busy'], 'native owner still holds restoration locks')
    resumed = subprocess.run([sys.executable, str(ROOT / 'control.py'), 'resume'], stdin=subprocess.DEVNULL)
    recovery.need(resumed.returncode == 0, 'original manager did not resume')
    return subprocess.run([sys.executable, str(ROOT / 'finish_delivery.py')], stdin=subprocess.DEVNULL).returncode


if __name__ == '__main__':
    raise SystemExit(main())
