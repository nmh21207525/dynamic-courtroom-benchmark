import contextlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import stream25


class BoundPendingSlot(Exception):
    pass


def main():
    def offline(event, args):
        if event.startswith('socket.') or event in ('subprocess.Popen', 'os.system', 'os.fork', 'os.posix_spawn'):
            raise RuntimeError('actual checkpoint test is offline')

    sys.addaudithook(offline)
    sys.path.insert(0, str(recovery.CASE.parent))
    import worker025base
    pair = worker025base._load(recovery.HOME, recovery.HOME / 'repair_026_scores_v1.zip')
    stream25.bind_pair(pair, recovery.CASE)
    native, case, vendor, detail, attestation = pair.bind_case(recovery.CASE.parent, '025', recovery.HOME / 'court_hub_fixed4_v4/pair_final_v2')
    native.select_transport('codex_cli')
    recovery.attach_cache()
    pair.install_retry_budget(native, case)
    vendor.install_025_hook(native, case, detail[0], detail[1])
    pair.private('length').install_length_guard(native, case, vendor)
    pair.private('budget_policy').install(native, case)
    import adapter25
    import case25
    adapter25.install()
    length = pair.private('length')
    case25.install_court_codec(native, vendor, case, case25.FirstWire(case, {'status': 'completed'}), length)
    from engine.engine import Engine
    from engine.world import World
    from engine.journal import Journal
    from engine.ledger import Ledger
    from engine import llm

    with tempfile.TemporaryDirectory(prefix='actual-checkpoint-offline-', dir=ROOT) as folder:
        folder = Path(folder)
        shutil.copy2(recovery.RUN / 'author_events.jsonl', folder / 'author_events.jsonl')
        state = type('OfflineState', (), {})()
        state.path = folder / 'state.json'
        state.d = stream25.load(recovery.RUN / 'state.json', threshold=0)
        used = []
        pending = []

        def reuse(ledger, **record):
            recovery.need(record.get('ok') is True and record['slot'] in ('step-15/1', 'step-15/2', 'step-15/3', 'step-15/4'), 'unexpected cached request during checkpoint replay')
            used.append(record['request_hash'])

        def write(path, value):
            if Path(path) == recovery.RUN / 'inflight_request.json':
                expected = ('5213c5d092146470d69c97d08b94e8c1a4615db9c68957bd48eebe3c94f53993', 'step-15/5', 'R_JUROR_05', 2)
                actual = tuple(value.get(key) for key in ('request_hash', 'slot', 'role', 'attempt'))
                recovery.need(actual == expected, 'offline reconstructed failed request differs from original receipt')
                pending.append(value)
                raise BoundPendingSlot()
            raise RuntimeError('offline replay attempted native write: ' + str(path))

        with patch.dict(os.environ, {'PACKY_API_KEY': 'offline-private-placeholder-credential', 'LEGAL_PACKY_TRANSPORT': 'codex_cli'}), \
             patch.object(Ledger, 'add', reuse), patch.object(llm, 'atomic', write), \
             patch.object(llm, 'append', side_effect=RuntimeError('offline duplicate native log write')), \
             patch.object(llm.ResponsesBackend, '_request', side_effect=RuntimeError('offline model dispatch')):
            ledger = Ledger(case / 'usage_ledger.jsonl', 30_000_000, run_dir=recovery.RUN)
            ledger.set_context('step-15')
            defense = llm.candidate('packy', ledger)
            environment = llm.environment('packy', ledger, effort='high')
            engine = Engine(World(case / 'world'), state, Journal(folder / 'author_events.jsonl'),
                            defense_backend=defense, env_backend=environment, judge_backend=environment, mock=False, seed=8)
            engine.configure_profile(None)
            try:
                engine.step()
            except BoundPendingSlot:
                pass
            recovery.need(len(used) == 4 and len(pending) == 1, 'actual checkpoint did not reuse exactly four successes before failed slot')
        recovery.atomic(recovery.WORK / 'actual-checkpoint-offline.json', {'case': '025', 'time': recovery.now(), 'passed': True,
                         'cached_successes_reused': used, 'pending_request_hash': pending[0]['request_hash'],
                         'slot': pending[0]['slot'], 'physical_attempt': pending[0]['attempt'], 'model_calls': 0,
                         'native_writes': 0, 'source_state_sha256': recovery.read(recovery.WORK / 'baseline.json')['boundary']['state.json']['sha256']})
        print(json.dumps({'passed': True, 'cached_successes': 4, 'exact_failed_slot_reconstructed': True, 'model_calls': 0, 'native_writes': 0}))


if __name__ == '__main__':
    main()
