"""Observed Ark alias is accepted; different providers/models stay rejected."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engine.llm import BackendError, ResponsesBackend, response_model_identity
from engine.ledger import Ledger

BASE='https://ark.cn-beijing.volces.com/api/v3'
SHORT='doubao-seed-evolving'
LONG='doubao-seed-evolving-latest-version'
SCHEMA={'type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}

class SeedAliasTests(unittest.TestCase):
    def test_exact_and_observed_alias(self):
        self.assertEqual(response_model_identity('ark',BASE,SHORT,SHORT)['match'],'exact')
        d=response_model_identity('ark',BASE,SHORT,LONG)
        self.assertEqual(d['match'],'known_provider_alias')
        self.assertEqual(d['reported_model'],LONG)
        self.assertFalse(d['weights_snapshot_verified'])

    def test_alias_is_narrow(self):
        for provider,base,request,response in [
            ('packy',BASE,SHORT,LONG),
            ('ark','https://another.invalid/api/v3',SHORT,LONG),
            ('ark','http://ark.cn-beijing.volces.com/api/v3',SHORT,LONG),
            ('ark','https://ark.cn-beijing.volces.com:444/api/v3',SHORT,LONG),
            ('ark',BASE,SHORT,LONG+'-other'),
            ('ark',BASE,SHORT,'doubao-seed-2-1-pro-260915'),
            ('ark',BASE,'deepseek-flash',LONG),
        ]:
            with self.subTest(provider=provider,base=base,request=request,response=response):
                with self.assertRaises(BackendError) as caught:
                    response_model_identity(provider,base,request,response)
                self.assertEqual(caught.exception.code,'model_identity_mismatch')

    def test_accepted_alias_and_cache_record_both_names(self):
        with tempfile.TemporaryDirectory() as t, patch.dict(os.environ,{'ARK_API_KEY':'test-key','ARK_BASE_URL':BASE}):
            case=Path(t);run=case/'runs'/'test';ledger=Ledger(case/'usage.jsonl',1000,run_dir=run)
            ledger.set_context('preflight');client=ResponsesBackend('ark',SHORT,'medium',ledger)
            payload={'model':LONG,'status':'completed','output_text':'{"text":"ok"}',
                     'usage':{'input_tokens':10,'output_tokens':2,'total_tokens':12}}
            with patch.object(client,'_request',return_value=payload) as request:
                client.json_call('Return JSON','hello',SCHEMA)
                ledger.set_context('preflight')
                client.json_call('Return JSON','hello',SCHEMA)
                self.assertEqual(request.call_count,1)
                self.assertEqual(request.call_args.args[0]['model'],SHORT)
            io=json.loads((run/'model_io.jsonl').read_text().splitlines()[0])
            self.assertEqual(io['response']['model_identity']['reported_model'],LONG)
            attempt=json.loads((run/'call_attempts.jsonl').read_text().splitlines()[0])
            self.assertEqual(attempt['model_identity_match'],'known_provider_alias')
            self.assertEqual(attempt['model'],SHORT)
            self.assertEqual(attempt['reported_model'],LONG)
            self.assertEqual(ledger.used,12)

    def test_real_switch_stops_without_retry(self):
        with tempfile.TemporaryDirectory() as t, patch.dict(os.environ,{'ARK_API_KEY':'test-key','ARK_BASE_URL':BASE}):
            case=Path(t);run=case/'runs'/'test';ledger=Ledger(case/'usage.jsonl',1000,run_dir=run)
            client=ResponsesBackend('ark',SHORT,'medium',ledger)
            payload={'model':'doubao-seed-2-1-pro-260915','status':'completed','output_text':'{"text":"ok"}',
                     'usage':{'input_tokens':10,'output_tokens':2,'total_tokens':12}}
            with patch.object(client,'_request',return_value=payload) as request,patch.object(client,'_wait') as wait:
                with self.assertRaises(BackendError):client.json_call('Return JSON','hello',SCHEMA)
                self.assertEqual(request.call_count,1);wait.assert_not_called()
            self.assertFalse(list((run/'call_cache').glob('*.json')))

if __name__=='__main__':unittest.main()
