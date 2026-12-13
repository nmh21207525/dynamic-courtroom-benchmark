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
    job = Path(recovery.read(recovery.WORK / '025/latest.json')['job'])
    owner = recovery.read(job / 'owner.json')
    recovery.atomic(recovery.WORK / 'delivery-waiter.json', {'pid': __import__('os').getpid(), 'start_ticks': legacyctl.birth(__import__('os').getpid()),
                    'manager_pid': owner['pid'], 'manager_start_ticks': owner['start_ticks'], 'job': str(job), 'time': recovery.now()})
    while legacyctl.birth(owner['pid']) == owner['start_ticks']:
        time.sleep(30)
    state = recovery.read(job / 'state.json')
    if state['status'] != 'completed':
        recovery.atomic(recovery.WORK / 'delivery-waiter-result.json', {'case': '025', 'time': recovery.now(), 'status': 'needs_diagnosis',
                        'manager_state': state['status'], 'next_action': 'inspect actual native failure; retain all receipts; no automatic resend'})
        return 4
    with (recovery.WORK / 'delivery-verification.log').open('ab', buffering=0) as log:
        result = subprocess.run([sys.executable, str(ROOT / 'control.py'), 'verify'], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    recovery.atomic(recovery.WORK / 'delivery-waiter-result.json', {'case': '025', 'time': recovery.now(), 'status': 'completed' if result.returncode == 0 else 'needs_diagnosis',
                    'verification_exit_code': result.returncode, 'verification': str(recovery.WORK / 'verification.json'), 'log': str(recovery.WORK / 'delivery-verification.log')})
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
