from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import legacyctl


def main():
    owner = recovery.read(recovery.WORK / 'alias-delivery-owner.json')
    while legacyctl.birth(owner['pid']) == owner['birth']:
        time.sleep(20)
    with (recovery.WORK / 'final-diagnosis.log').open('ab', buffering=0) as output:
        return subprocess.run([sys.executable, str(ROOT / 'record_current.py')], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT).returncode


if __name__ == '__main__':
    raise SystemExit(main())
