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
