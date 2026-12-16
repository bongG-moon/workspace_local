"""No real Claude, credentials, or desktop are used in these recovery checks."""
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

from local_app.input_compatibility import InputCompatibility
from local_app.native_window import DesktopHost
from local_app.server import LocalApp, Server


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'input-compatibility.json'
        self.path.write_text('{"enabled":false}', encoding='utf-8')
        self.app = LocalApp(self.root, command=['fixture-never-launched'], info={},
                            managed_workspace_root=self.root / 'work')
        self.addCleanup(self.app.close)
        self.app.input_compatibility = InputCompatibility(self.root, environment={})
        self.window = DesktopHost(Mock(), 'unused', self.root, host_input_processing=False)
        self.window.process = Mock(pid=183)
        self.window.process.poll.return_value = None
        self.window.reader = Mock()
        self.window.reader.is_alive.return_value = True
        self.window._input_evidence = dict(pid=183, applied=False, profileVerified=True, environment={})
        self.window.presentation['runtime'] = 'test'
        self.app._desktop_window = self.window
        self.addCleanup(setattr, self.app, '_desktop_window', None)
        self.ack = dict(replaced=True, userDataFolderVerified=True, hostInputProcessing=True, pid=183, runtime='test')
        self.window._command = Mock(return_value=self.ack)

    def test_verified_once_preserves_drafts_without_replaying_work(self):
        self.app.drafts.update(dict(id='home:work', selectedId='home:work', revision=0,
            draft=dict(text='unsent', attachments=['retained.txt']), stash=None))
        before = self.app.drafts.snapshot()
        with patch('local_app.server.ClaudeSession') as launch:
            self.assertTrue(self.app.recover_input(automatic=True)['applied'])
            with self.assertRaises(ValueError):
                self.app.recover_input(automatic=True)
            launch.assert_not_called()
        self.window._command.assert_called_once_with('recover_input', hostInputProcessing=True, automatic=True)
        self.assertTrue(self.app.input_compatibility_state()['applied'])
        self.assertEqual('auto', InputCompatibility(self.root, environment={}).mode)
        self.assertEqual(before, self.app.drafts.snapshot())

    def test_rollback_refusal_does_not_change_preference_or_known_route(self):
        self.ack['replaced'] = False
        with self.assertRaises(ValueError):
            self.app.recover_input()
        self.assertEqual('legacy-off', self.app.input_compatibility.mode)
        self.assertIs(self.app.input_compatibility_state()['applied'], False)

    def test_cannot_claim_success_with_unverified_replacement(self):
        for key, value in [('userDataFolderVerified', False), ('hostInputProcessing', 1),
                           ('pid', 12), ('runtime', 'other')]:
            with self.subTest(key=key), patch.dict(self.ack, {key: value}):
                self.window._input_evidence = dict(pid=183, applied=False, profileVerified=True, environment={})
                with self.assertRaises(ValueError):
                    self.app.recover_input()
                self.assertFalse(self.app.input_compatibility_state()['ready'])
                self.assertEqual('legacy-off', self.app.input_compatibility.mode)

    def test_explicit_off_survives_replacement(self):
        self.app.input_compatibility.configure({'enabled': False})
        self.ack['hostInputProcessing'] = False
        self.assertEqual({'ok': True, 'applied': False}, self.app.recover_input())
        self.assertEqual('off', InputCompatibility(self.root, environment={}).mode)

    def test_concurrent_recovery_and_stale_host_are_refused(self):
        with self.app._input_recovery_lock, self.assertRaises(ValueError):
            self.app.recover_input()
        self.assertFalse(self.window.recover_input(True, 777))
        self.window._command.assert_not_called()
        self.window._command.side_effect = queue.Empty
        with self.assertRaises(ValueError):
            self.app.recover_input()
        self.assertFalse(self.app.input_compatibility_state()['ready'])

    def test_server_auth_body_and_partial_save(self):
        server = Server(self.app)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def call(data=None, auth=True, route='recover-input'):
            headers = {'Content-Type':'application/json'}
            if auth:
                headers['Authorization'] = 'Bearer ' + self.app.token
            request = Request(server.origin + '/api/' + route,
                data=json.dumps(data).encode() if data is not None else None, headers=headers)
            try:
                response = build_opener(ProxyHandler({})).open(request, timeout=5)
            except HTTPError as e:
                response = e
            with response:
                return response.status, json.load(response)
        self.assertEqual(403, call(auth=False)[0])
        self.assertEqual(403, call({}, False)[0])
        self.assertEqual(400, call({'force': True})[0])
        self.assertEqual(183, call()[1]['hostPid'])
        self.window._command.assert_not_called()
        with patch.object(self.app.input_compatibility, 'mark_recovered', side_effect=OSError()):
            self.assertEqual((200, {'ok': True, 'applied': True, 'saved': False}), call({}))

    def test_demo_and_unverified_host_rejected(self):
        with patch.object(self.app, 'demo', True), self.assertRaises(ValueError):
            self.app.recover_input()
        self.window._input_evidence['profileVerified'] = False
        with self.assertRaises(ValueError):
            self.app.recover_input()
        self.window._command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
