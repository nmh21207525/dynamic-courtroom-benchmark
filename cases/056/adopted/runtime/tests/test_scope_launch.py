import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import launch_gate as gate


class LaunchScopeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        for change in (patch.object(gate, 'ROOT', self.root), patch.dict(os.environ, {}, clear=True),
                       patch.object(gate, 'assert_runtime_allowed')):
            change.start()
            self.addCleanup(change.stop)
        self.file = self.root / 'private' / 'formal.json'
        self.file.parent.mkdir(mode=0o700)
        self.file.touch(mode=0o600)
        os.environ['COURT_CREDENTIAL_FILE'] = str(self.file)
        info = self.file.stat()
        self.binding = {'schema':'court-formal-service-binding-v1', 'benchmark':'CourtDec6Fresh8',
                        'formal_use_authorized': True, 'packy_policy_clearance':'console_confirms_authorized_formal_service',
                        'management_receipt':'fixture-receipt', 'credential_stat': {
                            'device':info.st_dev,'inode':info.st_ino,'mtime_ns':info.st_mtime_ns},
                        'services': {'packy':{'binding_id':'fixture-packy','endpoint':'https://cf.api.fan/v1'},
                                     'ark':{'binding_id':'fixture-ark','endpoint':'https://ark.cn-beijing.volces.com/api/v3'}}}

    def put(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        return path

    def test_metadata_without_consuming_secret(self):
        with self.assertRaisesRegex(gate.LaunchBlocked, 'binding_unverified'):
            gate.formal_service_binding()
        self.put('private/formal.json.binding.json', self.binding)
        self.assertEqual(gate.formal_service_binding()[1]['packy'], 'fixture-packy')
        self.file.write_text('fixture-change')
        with self.assertRaisesRegex(gate.LaunchBlocked, 'binding_unverified'):
            gate.formal_service_binding()

    def test_content_scope_and_history_gate_apply_per_session(self):
        evidence = self.put('runtime_state/ownership.json', {'fixture':True})
        marker = self.put('old/STOP_REQUESTED.json', {'source':'operator_case_stop'})
        digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
        self.put('runtime_state/history_clearance.json', {'freeze_version':'v','evidence_sha256':digest(evidence),
                 'cases':{'050':{'old_run_stopped':True,'old_restart_disabled':True,'active_processes':False,
                 'valid_lock':False,'inflight_request':False,'completed':False,'current_ownership_verified':True,
                 'stop_marker':str(marker),'stop_marker_sha256':digest(marker),'prior_gpt_request_unreconciled':True}}})
        self.put('private/formal.json.binding.json', self.binding)
        self.put('freeze/manifest.json', {'version':'v'})
        self.put('screening/manifest.json', {'cases':{'050':{'status':'approved_offline_content_only'},
                                                      '043':{'status':'skipped_risk'}}})
        with self.assertRaisesRegex(gate.LaunchBlocked, 'content_review_pending'):
            gate.require_case_ready('050','v','seed_r1')
        self.put('runtime_state/content_clearance.json', {'freeze_version':'v','cases':{
            key:{'external_processing_approved':True,'review_reference':'fixture'} for key in ('043','050')}})
        with self.assertRaisesRegex(gate.LaunchBlocked,'skipped_risk'):
            gate.require_content_clearance('043')
        gate.require_case_ready('050','v','seed_r1')
        gate.require_case_ready('050','v','gpt_r1')
        marker.unlink()
        with self.assertRaisesRegex(gate.LaunchBlocked,'ownership_not_cleared'):
            gate.require_case_ready('050','v','seed_r1')
