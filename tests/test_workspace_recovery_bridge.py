"""Rebound sessions retain native identity and reject an unexpected CLI cwd."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

from local_app.bridge import BridgeError, ClaudeSession


class WorkspaceRecoveryBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='ax-recovery-bridge-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.native = str(uuid.uuid4())
        self.events = []

    def bridge(self, **config):
        (self.root / 'recovery-fixture.json').write_text(json.dumps(config))
        fixture = Path(__file__).parent / 'fixtures/workspace_recovery_cli.py'
        bridge = ClaudeSession([sys.executable, '-B', str(fixture.resolve())], {}, self.root,
            lambda kind, data: self.events.append((kind, data)), self.native,
            require_resume_identity=True, require_workspace_identity=True)
        self.addCleanup(bridge.close)
        return bridge

    def wait(self, check):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            if check():
                return
            time.sleep(.01)
        self.fail('Fixture did not finish')

    def frames(self):
        return [json.loads(row) for row in (self.root / 'recovery-wire.jsonl').read_text().splitlines()]

    def test_same_native_session_runs_from_selected_cwd(self):
        bridge = self.bridge()
        result = bridge.prepare()
        self.assertEqual(self.native, result['sessionId'])
        self.assertTrue(bridge._workspace_confirmed)
        self.assertFalse(any(row['type'] == 'user' for row in self.frames()))
        bridge.send('continue in selected folder')
        self.wait(lambda: any(kind == 'result' for kind, _ in self.events))
        self.assertEqual(1, sum(row['type'] == 'user' for row in self.frames()))

    def test_old_missing_relative_and_missing_cwd_fail_without_business_turn(self):
        for config in ({'cwd': str(self.root.parent)}, {'cwd': str(self.root / 'absent')},
                       {'cwd': '.'}, {'omitCwd': True}, {'cwd': None}, {'wrongId': True}):
            with self.subTest(config=config):
                bridge = self.bridge(**config)
                with self.assertRaises(ValueError):
                    bridge.prepare()
                self.assertTrue(bridge.closed)
                self.assertFalse(any(row['type'] == 'user' for row in self.frames()))

    def test_late_init_is_supported_without_waiting_for_a_user_frame(self):
        bridge = self.bridge(lateInit=True)
        bridge.prepare()
        self.assertFalse(bridge._workspace_confirmed)
        bridge.send('ordinary request')
        self.wait(lambda: any(kind == 'result' for kind, _ in self.events))
        self.assertTrue(bridge._workspace_confirmed)

    def test_late_wrong_cwd_is_not_accepted_as_success(self):
        bridge = self.bridge(lateInit=True, cwd=str(self.root.parent))
        bridge.prepare()
        bridge.send('ordinary request')
        self.wait(lambda: any(kind == 'error' for kind, _ in self.events))
        self.assertFalse(any(kind == 'result' for kind, _ in self.events))
        self.assertTrue(bridge.closed)

    def test_missing_resume_session_before_init_keeps_original_identity_and_error(self):
        for reported in (None, str(uuid.uuid4()), 'invalid-private-session'):
            with self.subTest(reported=reported):
                terminal = {'is_error': True,
                    'errors': ['No conversation found with session ID: private-session-path']}
                if reported is not None:
                    terminal['session_id'] = reported
                bridge = self.bridge(terminalBeforeInit=terminal, privateStderr='private-stderr-token')
                with self.assertRaises(BridgeError) as caught:
                    bridge.prepare()
                self.wait(lambda: any(kind == 'error' for kind, _ in self.events))
                self.assertEqual('resume_session_not_found', caught.exception.code)
                failure = [data for kind, data in self.events if kind == 'error'][-1]
                self.assertEqual('resume_session_not_found', failure['code'])
                self.assertEqual(self.native, failure['resumeSessionId'])
                self.assertEqual(self.native, bridge.session_id)
                self.assertEqual(self.native, bridge.resume_id)
                self.assertTrue(bridge.closed)
                self.assertFalse(bridge._workspace_confirmed)
                self.assertFalse(any(row['type'] == 'user' for row in self.frames()))
                self.assertFalse(any(kind in {'result', 'assistant', 'request'} for kind, _ in self.events))
                self.assertNotIn('private-', json.dumps(failure))
                self.events.clear()

    def test_terminal_failure_after_initialize_ack_is_not_a_workspace_error(self):
        bridge = self.bridge(lateInit=True, terminalBeforeInit={
            'is_error': True, 'session_id': str(uuid.uuid4()),
            'result': 'unrecognized private-response-token'})
        bridge.prepare()
        bridge.send('ordinary request')
        self.wait(lambda: any(kind == 'error' for kind, _ in self.events))
        failure = [data for kind, data in self.events if kind == 'error'][-1]
        self.assertEqual('cli_recovery_failed', failure['code'])
        self.assertEqual(self.native, failure['resumeSessionId'])
        self.assertEqual(self.native, bridge.session_id)
        self.assertTrue(failure['terminalDiagnostic']['turnSubmitted'])
        self.assertEqual('error_during_execution', failure['terminalDiagnostic']['resultSubtype'])
        self.assertNotIn('private-response-token', json.dumps(failure))
        self.assertFalse(any(kind in {'result', 'assistant', 'request'} for kind, _ in self.events))
        self.assertEqual(1, sum(row['type'] == 'user' for row in self.frames()))
        self.assertTrue(bridge.closed)

    def test_missing_session_only_suggests_update_for_known_old_cli_version(self):
        cases = [('2.1.63 (Claude Code)', True), ('2.1.222 (Claude Code)', True),
                 ('2.1.223 (Claude Code)', False), ('2.1.330 (Claude Code)', False),
                 ('3.0.0 (Claude Code)', False), ('', False), (None, False), (63, False),
                 ('2.1.63', False), ('2.1.63-private-token (Claude Code)', False),
                 ('private-token 2.1.63 (Claude Code)', False),
                 ('2.1.63 (Claude Code)\nprivate-token', False),
                 ('2.1.' + '0' * 10000 + '63 (Claude Code)', False)]
        for version, upgrade in cases:
            with self.subTest(version=str(version)[:80]):
                bridge = self.bridge()
                bridge.info['version'] = version
                bridge.handle({'type': 'result', 'is_error': True,
                    'session_id': str(uuid.uuid4()),
                    'errors': ['No conversation found with session ID: private-session-path']})
                failure = self.events[-1][1]
                self.assertEqual('resume_session_not_found', failure['code'])
                self.assertEqual(upgrade, '2.1.223' in failure['message'])
                self.assertEqual(upgrade, '업데이트' in failure['nextAction'])
                self.assertIn('원래 Claude 설정 폴더와 세션 기록', failure['message'])
                if upgrade:
                    self.assertIn('찾지 못할 수 있습니다', failure['message'])
                    self.assertIn('원래 대화 기록은 그대로 유지', failure['message'])
                self.assertEqual(self.native, failure['resumeSessionId'])
                self.assertEqual(self.native, bridge.session_id)
                self.assertNotIn('private-', json.dumps(failure))
                self.assertTrue(bridge.closed)
                self.assertFalse(bridge._workspace_confirmed)

    def test_old_cli_generic_error_does_not_claim_update_will_recover_session(self):
        bridge = self.bridge()
        bridge.info['version'] = '2.1.63 (Claude Code)'
        bridge.handle({'type': 'result', 'is_error': True, 'errors': ['private-failure']})
        failure = self.events[-1][1]
        self.assertEqual('cli_recovery_failed', failure['code'])
        self.assertNotIn('2.1.223', failure['message'])
        self.assertNotIn('업데이트', failure['nextAction'])

    def test_pre_init_provider_failure_keeps_safe_classification(self):
        for text, code in [('not logged in: private-auth-token', 'cli_authentication'),
                           ('not allowed to use this model: private-model-name', 'model_permission')]:
            with self.subTest(code=code):
                bridge = self.bridge()
                bridge.handle({'type': 'result', 'is_error': True, 'errors': [text]})
                failure = self.events[-1][1]
                self.assertEqual(code, failure['code'])
                self.assertNotIn('private-', json.dumps(failure))
                self.assertTrue(bridge.closed)

    def test_pre_init_success_and_non_boolean_error_do_not_bypass_workspace_guard(self):
        for value in (False, 'true', 1, None):
            with self.subTest(is_error=value):
                bridge = self.bridge()
                bridge.handle({'type': 'result', 'is_error': value,
                               'session_id': self.native, 'result': 'unconfirmed success'})
                self.assertEqual('workspace_identity', self.events[-1][1]['code'])
                self.assertTrue(bridge.closed)
                self.assertFalse(any(kind == 'result' for kind, _ in self.events))

    def test_nested_terminal_failure_cannot_bypass_workspace_confirmation(self):
        bridge = self.bridge()
        bridge.handle({'type': 'result', 'is_error': True, 'parent_tool_use_id': 'parent',
                       'errors': ['No conversation found with session ID: child']})
        self.assertEqual('workspace_identity', self.events[-1][1]['code'])
        self.assertTrue(bridge.closed)

    def test_replaced_directory_is_rejected_before_process_launch(self):
        bridge = self.bridge()
        with patch('local_app.workspace_preferences.identity', return_value={'path': 'changed'}), \
                patch('local_app.bridge.subprocess.Popen') as launch:
            with self.assertRaises(BridgeError):
                bridge.start()
            launch.assert_not_called()

    def test_unconfirmed_tool_request_does_not_reach_user_or_get_permission(self):
        bridge = self.bridge()
        bridge.handle({'type': 'control_request', 'request_id': 'unexpected',
            'request': {'subtype': 'can_use_tool', 'tool_name': 'Write', 'input': {}}})
        self.assertTrue(bridge.closed)
        self.assertFalse(any(kind == 'request' for kind, _ in self.events))
        self.assertEqual('workspace_identity', self.events[-1][1]['code'])

    def test_replayed_old_init_cannot_confirm_live_workspace(self):
        bridge = self.bridge()
        bridge.handle({'type': 'system', 'subtype': 'init', 'session_id': self.native,
                       'cwd': str(self.root.parent), 'isReplay': True})
        self.assertFalse(bridge._workspace_confirmed)
        self.assertFalse(bridge.closed)

    def test_replayed_output_cannot_rebind_historical_files(self):
        bridge = self.bridge()
        for confirmed in (False, True):
            bridge._workspace_confirmed = confirmed
            for kind in ('assistant', 'stream_event', 'result'):
                bridge.handle({'type': kind, 'isReplay': True, 'session_id': self.native,
                               'message': {'content': [{'type': 'text', 'text': '[old](report.md)'}]}})
        self.assertEqual([], self.events)
        self.assertFalse(bridge.closed)

    def test_nested_tool_request_also_requires_root_workspace_confirmation(self):
        bridge = self.bridge()
        bridge.handle({'type': 'control_request', 'request_id': 'nested', 'parent_tool_use_id': 'parent',
                       'request': {'subtype': 'can_use_tool', 'tool_name': 'Write', 'input': {}}})
        self.assertTrue(bridge.closed)
        self.assertFalse(any(kind == 'request' for kind, _ in self.events))
        self.assertEqual('workspace_identity', self.events[-1][1]['code'])


if __name__ == '__main__':
    unittest.main()
