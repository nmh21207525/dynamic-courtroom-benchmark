"""Offline transport, stop, cache and transaction regressions; no model calls."""
import io,json,os,shutil,tempfile,unittest,urllib.error
from pathlib import Path
from unittest.mock import patch
from engine.llm import ResponsesBackend,BackendError,StopRequested,_validate
from engine.ledger import Ledger
from engine.run import start_checkpoint,recover_checkpoint,settle_inflight
from run_case import outcome_direction
SCHEMA={'type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}
REPLY={'model':'gpt-5.6-sol','status':'completed','output_text':'{"text":"ok"}',
       'usage':{'input_tokens':10,'output_tokens':4,'total_tokens':14}}
class LightRunnerTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.case=Path(self.tmp.name)/'case';self.case.mkdir();self.run=self.case/'runs'/'gpt_r1'
  self.env=patch.dict(os.environ,{'PACKY_API_KEY':'unit-fixture-credential','LEGAL_PACKY_TRANSPORT':'http'});self.env.start()
  self.ledger=Ledger(self.case/'usage_ledger.jsonl',1000,run_dir=self.run);self.ledger.set_context('step-0')
  self.client=ResponsesBackend('packy','gpt-5.6-sol','medium',self.ledger)
 def tearDown(self):self.env.stop();self.tmp.cleanup()
 def call(self):return self.client.json_call('Return JSON','hello',SCHEMA,'unit',role='R_DEFENSE')
 def test_success_cache_does_not_duplicate_usage(self):
  with patch.object(self.client,'_request',return_value=REPLY) as request:
   self.assertEqual(self.call(),{'text':'ok'});self.ledger.set_context('step-0');self.call();self.assertEqual(request.call_count,1)
  self.assertEqual(self.ledger.used,14)
  self.assertEqual(len((self.run/'model_io.jsonl').read_text().splitlines()),1)
 def test_recovery_cache_repairs_missing_ledger_and_io(self):
  with patch.object(self.client,'_request',return_value=REPLY):self.call()
  self.ledger.path.unlink();(self.run/'model_io.jsonl').unlink();self.ledger.set_context('step-0')
  with patch.object(self.client,'_request',side_effect=AssertionError('no new call')):self.call()
  self.assertEqual(self.ledger.used,14);self.assertTrue((self.run/'model_io.jsonl').exists())
 def test_same_prompt_new_step_has_new_call(self):
  with patch.object(self.client,'_request',return_value=REPLY) as request:
   self.call();self.ledger.set_context('step-1');self.call();self.assertEqual(request.call_count,2)
 def test_invalid_response_retries_without_accepting_it(self):
  bad={**REPLY,'output_text':'{"wrong":1}'}
  with patch.object(self.client,'_request',side_effect=[bad,REPLY]),patch.object(self.client,'_wait'):
   self.assertEqual(self.call(),{'text':'ok'})
  rows=[json.loads(l) for l in (self.run/'call_attempts.jsonl').read_text().splitlines()]
  self.assertEqual([r['ok'] for r in rows],[False,True]);self.assertEqual(self.ledger.used,28)
 def test_403_not_retried(self):
  err=urllib.error.HTTPError('https://fixture.invalid',403,'Forbidden',{},io.BytesIO(b'Permission denied'))
  with patch.object(self.client,'_request',side_effect=err) as req,patch.object(self.client,'_wait') as wait:
   with self.assertRaises(BackendError):self.call()
   self.assertEqual(req.call_count,1);wait.assert_not_called()
  self.assertEqual(self.ledger.unknown_calls,1)
 def test_503_retried_then_success(self):
  err=urllib.error.HTTPError('https://fixture.invalid',503,'Service unavailable',{},io.BytesIO(b'Temporarily overloaded'))
  with patch.object(self.client,'_request',side_effect=[err,REPLY]),patch.object(self.client,'_wait'):self.call()
  self.assertEqual(self.ledger.unknown_calls,1);self.assertEqual(self.ledger.used,14)
 def test_stop_checked_before_cache(self):
  with patch.object(self.client,'_request',return_value=REPLY):self.call()
  (self.case/'STOP_REQUESTED.json').write_text('{}');self.ledger.set_context('step-0')
  with self.assertRaises(StopRequested):self.call()
 def test_checkpoint_restores_progress_and_archives_partial(self):
  (self.run/'state.json').write_text('{"stage":"r2_1118"}')
  (self.run/'progress.json').write_text('{"completed_steps":5}')
  (self.run/'author_events.jsonl').write_text('old\n')
  start_checkpoint(self.run,5)
  (self.run/'state.json').write_text('{"stage":"done"}')
  (self.run/'progress.json').write_text('{"completed_steps":6}')
  (self.run/'author_events.jsonl').write_text('old\nnew\n')
  recover_checkpoint(self.run)
  self.assertEqual(json.loads((self.run/'progress.json').read_text())['completed_steps'],5)
  self.assertEqual((self.run/'author_events.jsonl').read_text(),'old\n')
  self.assertEqual(len(list((self.run/'interrupted_steps').glob('*/author_events.jsonl'))),1)
 def test_interrupted_request_usage_unknown_not_zero(self):
  (self.run/'inflight_request.json').write_text(json.dumps({'request_hash':'fixture','attempt':1,'model':'m'}))
  settle_inflight(self.run,self.ledger)
  row=json.loads(self.ledger.path.read_text());self.assertIsNone(row['total_tokens']);self.assertTrue(row['usage_unknown'])
 def test_bool_does_not_pass_integer_score(self):
  with self.assertRaises(BackendError):_validate(True,{'type':'integer'})
 def test_calibration_outcome_checks_direction(self):
  ref={'verdict':{'C01':'not_guilty','C02':'not_guilty'}}
  weak={'verdict':{'C01':'guilty','C02':'not_guilty'}}
  self.assertEqual(outcome_direction(ref,weak)[0],'expected_direction')
  self.assertEqual(outcome_direction(weak,ref)[0],'wrong_or_mixed_direction')
  self.assertEqual(outcome_direction(ref,ref)[0],'same_outcome')
  self.assertEqual(outcome_direction(ref,{'verdict':{'C01':'guilty'}})[0],'unresolved')
 def test_optional_http_has_honest_identification(self):
  class Response:
   def __enter__(self):return self
   def __exit__(self,*a):pass
   def read(self):return json.dumps(REPLY).encode()
  with patch('urllib.request.urlopen',return_value=Response()) as req:self.call()
  headers={k.lower():v for k,v in req.call_args.args[0].header_items()}
  self.assertEqual(headers['user-agent'],'maxloop-legal-benchmark/1.0')
  self.assertNotIn('originator',headers)
if __name__=='__main__':unittest.main()
