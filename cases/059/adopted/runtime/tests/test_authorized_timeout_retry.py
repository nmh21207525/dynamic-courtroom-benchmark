"""Offline retry, single-winner, raw-receipt and scoring crash regressions."""
import contextlib
import hashlib
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import risk_gate
import run_batch
from engine import llm, timeout_recovery as recovery
from engine.ledger import Ledger
from scoring import formal
import test_formal_launch as fixtures


def authorize(run):
    llm.atomic(run/'transport_recovery/authorization.json', {
        'case_id': run.parent.parent.name, 'run_name': run.name,
        'policy_sha256': recovery.POLICY_SHA256, 'allow_unknown_read_timeout_retry': True})


class AuthorizedTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.run=self.root/'cases/029/runs/gpt_r1';authorize(self.run)
        self.stack.enter_context(mock.patch.object(risk_gate,'STATE',self.root/'risk'))
        self.stack.enter_context(mock.patch.object(llm,'assert_dispatch_allowed'))
        self.stack.enter_context(mock.patch.object(llm,'assert_runtime_allowed'))
        self.stack.enter_context(mock.patch.dict(llm.os.environ,{'COURT_CASE_ID':'029'}))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        for target in ('socket.create_connection','socket.socket.connect','urllib.request.urlopen'):
            self.stack.enter_context(mock.patch(target,side_effect=AssertionError('external_network_forbidden')))

    def backend(self, run=None):
        run=run or self.run
        with mock.patch.dict(llm.os.environ,{'PACKY_API_KEY':'offline-fixture','LEGAL_PACKY_TRANSPORT':'http'}):
            b=llm.ResponsesBackend('packy','synthetic-model','high',Ledger(run/'usage_ledger.jsonl',run_dir=run))
        b.base='https://offline.invalid/v1';b.ledger.set_context('step-0')
        b._wait=mock.Mock();return b

    def payload(self,text='{"action":"illegal_but_schema_valid"}'):
        return {'id':'synthetic-response','status':'completed','model':'synthetic-model','output_text':text,
                'usage':{'input_tokens':1,'output_tokens':2,'total_tokens':3}}

    def timeout(self,b):
        b._last_transport={'elapsed_seconds':600.01,'exception_type':'TimeoutError','phase':'connect_or_headers'}
        raise TimeoutError('Total HTTP request deadline exceeded')

    def call(self,b):
        return b.call('Original instructions','Original input',role='R_DEFENSE')

    def test_continuous_timeouts_then_success_same_logical_action(self):
        b=self.backend();bodies=[]
        def request(body):
            bodies.append(llm.canonical(body))
            if len(bodies)<=3:self.timeout(b)
            b._last_transport={};return self.payload()
        b._request=request
        result=self.call(b)
        self.assertEqual(result['text'],'{"action":"illegal_but_schema_valid"}')
        rows=list(formal.rows(self.run/'call_attempts.jsonl'))
        self.assertEqual([x['attempt'] for x in rows],[1,2,3,4])
        self.assertEqual(len({x['request_hash'] for x in rows}),1)
        self.assertEqual(len(set(bodies)),1)
        self.assertEqual(b._wait.call_count,3)
        self.assertFalse((self.run/'unknown_dispatch.json').exists())
        self.assertEqual(len(list((self.run/'transport_recovery/prior_markers').rglob('unknown_dispatch*.json'))),3)
        self.assertEqual(b.ledger.used,3);self.assertEqual(b.ledger.unknown_calls,3)

    def test_restart_after_timeout_resumes_attempt_number_and_backoff(self):
        b=self.backend();b._request=lambda body:self.timeout(b)
        b._wait=mock.Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):self.call(b)
        pending=recovery.read(self.run/'transport_recovery/pending_retry.json')
        self.assertTrue(pending['possible_duplicate_provider_execution'])
        restarted=self.backend();restarted._request=mock.Mock(return_value=self.payload())
        self.call(restarted)
        rows=list(formal.rows(self.run/'call_attempts.jsonl'))
        self.assertEqual([r['attempt'] for r in rows],[1,2])
        self.assertTrue(restarted._wait.called)
        cache_before=next((self.run/'call_cache').glob('*.json')).read_bytes()
        again=self.backend();again._request=mock.Mock(side_effect=AssertionError('successful_action_resampled'))
        self.call(again);again._request.assert_not_called()
        self.assertEqual(next((self.run/'call_cache').glob('*.json')).read_bytes(),cache_before)
        self.assertEqual(len(list(formal.rows(self.run/'usage_ledger.jsonl'))),2)

    def test_late_double_response_is_archived_and_never_overwrites_winner(self):
        b=self.backend();b._request=mock.Mock(return_value=self.payload())
        winner=self.call(b);cache=next((self.run/'call_cache').glob('*.json'));saved=json.loads(cache.read_bytes())
        before=cache.read_bytes();record={**saved['record'],'attempt':2}
        late={**winner,'raw_id':'late-synthetic-response','text':'{"action":"better_answer"}'}
        row=next(formal.rows(self.run/'model_io.jsonl'))
        returned=recovery.commit_response(self.run,b.ledger,row['request'],late,record)
        self.assertEqual(returned['response'],winner);self.assertEqual(cache.read_bytes(),before)
        self.assertEqual(len(list(formal.rows(self.run/'model_io.jsonl'))),1)
        self.assertEqual(len(list((self.run/'transport_recovery/late_responses').glob('*.json'))),1)
        self.assertEqual(b.ledger.used,6)
        recovery.commit_response(self.run,b.ledger,row['request'],late,record)
        self.assertEqual(b.ledger.used,6)

    def test_complete_local_raw_response_prevents_network_resend(self):
        b=self.backend();b._request=lambda body:self.timeout(b);b._wait=mock.Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):self.call(b)
        rec=next(formal.rows(self.run/'call_attempts.jsonl'));h=rec['request_hash']
        raw=json.dumps(self.payload()).encode();folder=self.run/'transport_attempts';folder.mkdir(exist_ok=True)
        (folder/(h+'-1.response.bin')).write_bytes(raw)
        llm.atomic(folder/(h+'-1.json'),{'http_status':200,'response_completed_epoch':time.time(),
                    'elapsed_seconds':600.01,'response_body_sha256':hashlib.sha256(raw).hexdigest()})
        b=self.backend();b._request=mock.Mock(side_effect=AssertionError('local_response_not_reused'))
        self.call(b);b._request.assert_not_called()
        self.assertEqual(b.ledger.used,3);self.assertEqual(b.ledger.unknown_calls,0)
        self.assertEqual(len(list(formal.rows(self.run/'usage_ledger.jsonl'))),2)

    def test_explicit_quota_and_safety_rejections_do_not_use_timeout_retry(self):
        for index,code in enumerate(('insufficient_user_quota','invalid_api_key','content_policy_violation')):
            run=self.root/'cases'/('09'+str(index))/'runs/gpt_r1';authorize(run);b=self.backend(run)
            raw=json.dumps({'error':{'code':code}}).encode()
            b._request=mock.Mock(side_effect=urllib.error.HTTPError('https://offline.invalid',403,'Forbidden',{},io.BytesIO(raw)))
            with self.assertRaises(Exception):self.call(b)
            self.assertEqual(b._request.call_count,1)

    def test_single_dispatch_lock_serializes_concurrent_consumers(self):
        calls=[];results=[];gate=threading.Event()
        def worker():
            b=self.backend()
            def request(body):
                calls.append(1);gate.set();time.sleep(.04);return self.payload()
            b._request=request;results.append(self.call(b))
        a=threading.Thread(target=worker);b=threading.Thread(target=worker)
        a.start();gate.wait(2);b.start();a.join(3);b.join(3)
        self.assertFalse(a.is_alive() or b.is_alive());self.assertEqual(len(calls),1)
        self.assertEqual(len(results),2);self.assertEqual(results[0],results[1])

    def test_restart_after_timeout_and_grade_receipt_does_not_regrade(self):
        fixture=fixtures.FormalLaunchTests();fixture.transport_calls=[]
        calls=[]
        def scorer(provider,ledger):
            b=fixture.fixture_scorer(provider,ledger);original=b._request;b._wait=mock.Mock()
            def request(body):
                calls.append(provider)
                if provider=='packy' and calls.count(provider)<=2:self.timeout(b)
                b._last_transport={};return original(body)
            b._request=request;return b
        interrupted=[];original_immutable=formal.immutable
        def crash(path,value):
            if path.name=='result.json' and not interrupted:
                interrupted.append(True);raise RuntimeError('crash_after_accepted_grade')
            return original_immutable(path,value)
        with mock.patch.object(formal,'_snapshot',fixture.fixture_snapshot),mock.patch.object(llm,'scorer',scorer):
            with mock.patch.object(formal,'immutable',crash),self.assertRaisesRegex(RuntimeError,'crash_after_accepted_grade'):
                formal.grade_formal(self.run.parent.parent,self.run,mock=False)
            result=formal.grade_formal(self.run.parent.parent,self.run,mock=False)
            self.assertEqual(result['status'],'completed')
            self.assertEqual(calls,['packy','packy','packy','ark'])
            digest=hashlib.sha256((self.run/'formal_scores/summary.json').read_bytes()).hexdigest()
            again=formal.grade_formal(self.run.parent.parent,self.run,mock=False)
            self.assertEqual(result,again);self.assertEqual(len(calls),4)
            self.assertEqual(hashlib.sha256((self.run/'formal_scores/summary.json').read_bytes()).hexdigest(),digest)


if __name__=='__main__':unittest.main()
