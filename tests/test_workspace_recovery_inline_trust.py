"""An explicit recovery checkbox replaces the separate trust step, not its guards."""
import copy
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_app.server import Server
import test_workspace_folder_recovery as recovery_tests


class RecoveryInlineTrustTests(unittest.TestCase):
    def setUp(self):
        self.case = recovery_tests.FolderRecoveryTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.app, self.item = self.case.app, self.case.item
        self.case.missing()

    def check(self, action='connect', target=None):
        return self.app.check_workspace_recovery(self.case.sid, str(self.case.old), action,
            str(target or self.case.target) if action == 'connect' else None)

    def recover(self, action='connect', *, trusted=True, token=None, target=None):
        return self.app.recover_workspace(self.case.sid, str(self.case.old), action,
            str(target or self.case.target) if action == 'connect' else None,
            token, trusted=trusted)

    def assert_original(self, preferences):
        self.assertEqual(str(self.case.old), self.item['workspace'])
        self.assertNotIn('workspaceRecovery', self.item)
        self.assertNotIn('workspaceDetached', self.item['messages'][0])
        self.assertEqual(preferences, self.app.workspace_preferences.data)
        self.assertFalse(self.app.workspace_preferences.approved(self.case.target))

    def test_connect_saves_explicit_trust_and_default_mode_without_launching(self):
        settings = self.case.target / '.claude' / 'settings.json'
        settings.parent.mkdir()
        settings.write_bytes(b'{"permissions":{"allow":["Read"]}}\n')
        before = settings.read_bytes()
        self.item['_sessionControls'] = {'permissionMode': 'bypassPermissions'}
        self.item['_allowBypass'] = True
        token = self.check()['confirmationToken']
        with patch('local_app.bridge.subprocess.Popen') as launch:
            result = self.recover(token=token)
        launch.assert_not_called()
        self.assertTrue(result['session']['trusted'])
        self.assertFalse(self.app.workspace_status(self.case.sid)['pendingTrust'])
        self.assertEqual({'permissionMode': 'default'}, self.item['_sessionControls'])
        self.assertNotIn('_allowBypass', self.item)
        self.assertTrue(self.app.workspace_preferences.approved(self.case.target))
        self.assertEqual(before, settings.read_bytes())
        self.assertEqual(self.case.native, self.item['sessionId'])
        self.app.close()
        restored = self.case.open_app()
        item = restored.get(self.case.sid)
        self.assertTrue(item['trusted'])
        self.assertFalse(restored.workspace_status(self.case.sid)['pendingTrust'])
        self.assertEqual({'permissionMode': 'default'}, restored.workspace_preferences.mode(item))
        self.assertEqual(self.case.native, restored._resume_options(item)['resume'])

    def test_recreate_trusts_only_new_leaf_and_does_not_start_work(self):
        token = self.check('recreate')['confirmationToken']
        with patch('local_app.bridge.subprocess.Popen') as launch:
            result = self.recover('recreate', token=token)
        launch.assert_not_called()
        self.assertTrue(result['session']['trusted'])
        self.assertTrue(self.app.workspace_preferences.approved(self.case.old))
        self.assertFalse(self.app.workspace_status(self.case.sid)['pendingTrust'])
        self.assertEqual([], list(self.case.old.iterdir()))
        self.assertTrue((self.case.root / 'moved-original').is_dir())
        self.assertIn('작성한 요청을 직접', result['message'])

    def test_first_request_after_inline_trust_uses_new_folder_once(self):
        self.recover(token=self.check()['confirmationToken'])
        self.assertFalse((self.case.target / 'recovery-wire.jsonl').exists())
        self.app.send(self.case.sid, 'continue after inline trust', [])
        self.case.wait(lambda: self.item['state'] in {'done', 'error'})
        self.assertEqual('done', self.item['state'], self.item.get('_displayError'))
        self.assertEqual(self.case.native, self.item['sessionId'])
        frames = [json.loads(line) for line in (self.case.target / 'recovery-wire.jsonl').read_text().splitlines()]
        self.assertEqual(1, sum(row['type'] == 'user' for row in frames))
        self.assertNotIn('bypassPermissions', json.dumps(frames))

    def test_only_literal_boolean_is_accepted_before_any_mutation(self):
        preferences = copy.deepcopy(self.app.workspace_preferences.data)
        for value in (None, 1, 0, 'true', 'false', [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, '신뢰 여부'):
                self.recover('recreate', trusted=value)
            self.assertFalse(self.case.old.exists())
            self.assert_original(preferences)

    def test_trust_requires_current_review_even_for_empty_destination(self):
        review = self.check()
        self.assertFalse(review['requiresConfirmation'])
        for token in (None, '', 'unverified'):
            with self.subTest(token=token), self.assertRaises(ValueError):
                self.recover(token=token)
        other = self.case.root / 'different'; other.mkdir()
        with self.assertRaises(ValueError):
            self.recover(token=review['confirmationToken'], target=other)
        with patch('local_app.workspace_recovery.time.time', return_value=10**12):
            with self.assertRaises(ValueError):
                self.recover(token=review['confirmationToken'])
        self.assertFalse(self.app.workspace_preferences.approved(self.case.target))
        self.assertFalse(self.app.workspace_preferences.approved(other))
        self.assertEqual(str(self.case.old), self.item['workspace'])

    def test_review_cannot_bypass_source_or_new_destination_usage(self):
        review = self.check()
        self.item['state'] = 'running'
        with self.assertRaises(ValueError):
            self.recover(token=review['confirmationToken'])
        self.item['state'] = 'idle'
        peer = self.app.create(str(self.case.target), True)
        self.app.get(peer['id'])['state'] = 'running'
        before = copy.deepcopy(self.app.workspace_preferences.data)
        with self.assertRaises(ValueError):
            self.recover(token=review['confirmationToken'])
        self.assertEqual(before, self.app.workspace_preferences.data)
        self.assertEqual(str(self.case.old), self.item['workspace'])

    def test_approval_save_failure_restores_recovery_and_preferences(self):
        token = self.check()['confirmationToken']
        preferences = copy.deepcopy(self.app.workspace_preferences.data)
        with patch.object(self.app.workspace_preferences, '_save', side_effect=OSError('approval failure')):
            with self.assertRaises(OSError):
                self.recover(token=token)
        self.assert_original(preferences)
        self.app.close()
        restored = self.case.open_app()
        self.assertEqual(str(self.case.old), restored.get(self.case.sid)['workspace'])
        self.assertFalse(restored.workspace_preferences.approved(self.case.target))

    def test_mode_write_failure_rolls_back_already_saved_approval(self):
        token = self.check()['confirmationToken']
        preferences = copy.deepcopy(self.app.workspace_preferences.data)
        write = self.app.workspace_preferences._save
        calls = []
        def fail_second(value):
            calls.append(value)
            if len(calls) == 2:
                raise OSError('mode failure')
            return write(value)
        with patch.object(self.app.workspace_preferences, '_save', side_effect=fail_second):
            with self.assertRaises(OSError):
                self.recover(token=token)
        self.assertGreaterEqual(len(calls), 3)
        self.assert_original(preferences)
        self.assertEqual(preferences, json.loads(self.app.workspace_preferences.path.read_text(encoding='utf-8')))

    def test_history_failure_restores_original_body_and_saved_preferences(self):
        token = self.check()['confirmationToken']
        preferences = copy.deepcopy(self.app.workspace_preferences.data)
        write = self.app.history._write
        failed = []
        def fail_index_once(path, data):
            if path.name == 'history-index.json' and not failed:
                failed.append(True)
                raise OSError('history failure')
            return write(path, data)
        with patch.object(self.app.history, '_write', side_effect=fail_index_once):
            with self.assertRaises(OSError):
                self.recover(token=token)
        self.assertTrue(failed)
        self.assert_original(preferences)
        self.assertEqual(preferences, json.loads(self.app.workspace_preferences.path.read_text(encoding='utf-8')))
        self.app.close()
        restored = self.case.open_app()
        item = restored.get(self.case.sid)
        self.assertEqual(str(self.case.old), item['workspace'])
        self.assertNotIn('workspaceRecovery', item)
        self.assertNotIn('workspaceDetached', item['messages'][0])

    def test_authenticated_http_accepts_reviewed_checkbox_and_rejects_invalid_values(self):
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        def post(body, auth=True):
            headers = {'Content-Type': 'application/json'}
            if auth: headers['Authorization'] = 'Bearer ' + self.app.token
            request = Request(server.origin + '/api/session/workspace-recover',
                data=json.dumps(body).encode(), headers=headers)
            try: response = urlopen(request, timeout=5)
            except HTTPError as error: response = error
            with response: return response.status, json.load(response)
        try:
            body = {'id': self.case.sid, 'expectedWorkspace': str(self.case.old), 'action': 'connect',
                    'workspace': str(self.case.target), 'confirmationToken': self.check()['confirmationToken'], 'trusted': True}
            self.assertEqual(403, post(body, auth=False)[0])
            for value in ('true', 1, None):
                self.assertEqual(400, post(dict(body, trusted=value))[0])
            code, result = post(body)
            self.assertEqual(200, code, result)
            self.assertTrue(result['session']['trusted'])
            self.assertFalse(self.app.workspace_status(self.case.sid)['pendingTrust'])
        finally:
            server.shutdown(); server.server_close(); thread.join(2)


if __name__ == '__main__':
    unittest.main()
