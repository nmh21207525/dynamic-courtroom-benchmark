"""A live transport helper must not look like an interrupted native worker."""
import os
from unittest import mock
import unittest

from engine import llm, timeout_recovery as recovery
from engine.portable_lock import fcntl
import recover_transport_action as helper
import run_batch
import test_authorized_timeout_retry as base


class WorkerIdentityTests(unittest.TestCase):
    setUp = base.AuthorizedTimeoutTests.setUp

    def test_native_inspection_preserves_a_normally_waiting_helper_request(self):
        with mock.patch.object(run_batch, 'ROOT', self.root):
            worker, lock, _ = run_batch.worker_paths('029', 'gpt_r1', False)
            lock.parent.mkdir(parents=True)
            previous = {'pid': 999999999, 'status': 'environment_failure',
                'phase': 'finished', 'reason': 'unknown_dispatch_requires_reconciliation',
                'freeze_version': 'original-court-freeze'}
            llm.atomic(worker, previous)
            llm.atomic(self.run / 'inflight_request.json', {'request_hash': 'a' * 64,
                'attempt': 2, 'slot': 'step-1/2', 'model': 'same-model', 'provider': 'packy'})
            self.assertFalse(run_batch.task_snapshot('029', 'gpt_r1', False)['active'])
            self.assertTrue(run_batch.unknown_dispatch(self.run))
            (self.run / 'unknown_dispatch.json').unlink()
            state = {'cases': {'029': {'tasks': {'gpt_r1': {}}, 'status': 'running'}}}
            def refresh(s, cid, is_mock):
                row = s['cases'][cid]
                row['tasks']['gpt_r1'].update(run_batch.task_snapshot(cid, 'gpt_r1', is_mock))
                row['tasks']['gpt_r1']['status'] = 'running'
            with lock.open('a+') as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with helper.registered_worker(worker, previous, self.root / 'event', 'a' * 64, 'new-client'):
                    snapshot = run_batch.task_snapshot('029', 'gpt_r1', False)
                    self.assertTrue(snapshot['active'])
                    self.assertEqual(snapshot['pid'], os.getpid())
                    self.assertEqual(snapshot['phase'], 'transport_recovery')
                    with mock.patch.object(run_batch, 'refresh_case', side_effect=refresh), \
                            mock.patch.object(run_batch, 'unknown_dispatch', wraps=run_batch.unknown_dispatch) as reconcile:
                        run_batch.inspect_case(state, '029', False, allow_finalize=False)
                    reconcile.assert_not_called()
                    self.assertTrue((self.run / 'inflight_request.json').is_file())
                    self.assertFalse((self.run / 'unknown_dispatch.json').exists())
            self.assertEqual(recovery.read(worker)['freeze_version'], 'original-court-freeze')

    def test_heartbeat_finishes_before_a_terminal_worker_record_is_saved(self):
        worker = self.root / 'worker.json'
        previous = {'freeze_version': 'original-court-freeze', 'pid': 1}
        threads = []
        original = helper.threading.Thread
        def capture(*args, **kwargs):
            thread = original(*args, **kwargs)
            threads.append(thread)
            return thread
        with mock.patch.object(helper.threading, 'Thread', side_effect=capture):
            with self.assertRaises(RuntimeError):
                with helper.registered_worker(worker, previous, self.root / 'event', 'b' * 64, 'new-client'):
                    raise RuntimeError('known-provider-refusal')
        self.assertEqual(len(threads), 1)
        self.assertFalse(threads[0].is_alive())
        llm.atomic(worker, {'status': 'provider_blocked'})
        self.assertEqual(recovery.read(worker)['status'], 'provider_blocked')


if __name__ == '__main__':
    unittest.main()
