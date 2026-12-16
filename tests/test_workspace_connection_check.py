"""Exercise saved work checks with real isolated stdio children and no Claude account."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

from local_app.bridge import BridgeError, ClaudeSession
from local_app.server import LocalApp, Server
from tests.test_workspace_recovery_handoff import FIXTURE, INFO


class WorkConnectionCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.config = self.base / 'config'
        self.folder = self.base / 'work'
        self.folder.mkdir()
        env = patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.config)})
        env.start()
        self.addCleanup(env.stop)
        self.app = LocalApp(self.base / 'state', command=[sys.executable, '-B', str(FIXTURE.resolve())],
                            info=INFO, managed_workspace_root=self.base / 'managed')
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(self.folder), True)['id']
        self.item = self.app.get(self.sid)
        self.native = str(uuid.uuid4())
        self.item.update(sessionId=self.native, messages=[
            {'role': 'user', 'text': '이전 요청'}, {'role': 'assistant', 'text': '이전 답변'}])
        self.app.save(self.sid)

    def test_http_same_folder_only_missing_resume_fails_then_explicit_review(self):
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(payload, auth=True):
            headers = {'Content-Type': 'application/json'}
            if auth:
                headers['Authorization'] = 'Bearer ' + self.app.token
            request = Request(server.origin + '/api/claude-shell/test-connection',
                              headers=headers, data=json.dumps(payload).encode())
            try:
                response = urlopen(request, timeout=10)
            except HTTPError as e:
                response = e
            with response:
                return response.status, json.load(response)

        before = copy.deepcopy(self.item['messages'])
        with patch('local_app.server.ClaudeSession', wraps=ClaudeSession) as launch:
            self.assertEqual(403, post({'id': self.sid}, auth=False)[0])
            self.assertEqual(400, post({'id': self.sid, 'trusted': True})[0])
            self.assertEqual(400, post({'id': self.sid, 'command': 'other'})[0])
            launch.assert_not_called()
        other = self.app.create(str(self.folder), True)['id']
        self.assertEqual((200, {'ok': True, 'alreadyConnected': False}), post({'id': other}))
        self.assertIsNone(self.app.get(other)['bridge'])
        self.assertFalse(self.app.get(other)['messages'])
        status, data = post({'id': self.sid})
        self.assertEqual(400, status)
        self.assertEqual('resume_session_not_found', data['code'])
        self.assertNotIn(self.native, str(data))
        self.assertTrue(self.app.workspace_status(self.sid)['canHandoff'])
        self.assertEqual(self.native, self.item['sessionId'])
        self.assertEqual(before, self.item['messages'])
        self.assertEqual(2, len(self.app.sessions))
        self.assertFalse(list(self.config.glob('*.jsonl')))
        self.assertIsNone(self.item['bridge'])
        self.assertFalse(self.item.get('_connecting'))
        self.assertNotIn('_capacityReservation', self.item)
        preview = self.app.preview_recovery_handoff(self.sid)
        self.assertEqual(2, len(self.app.sessions))
        child = self.app.commit_recovery_handoff(self.sid, preview['confirmationToken'])['session']
        self.assertEqual(self.item['workspace'], child['workspace'])
        self.assertEqual([], child['messages'])
        self.assertIsNone(child['sessionId'])
        self.assertEqual(before, self.item['messages'])

    def test_check_does_not_evict_change_settings_or_reuse_another_live_bridge(self):
        self.config.mkdir(exist_ok=True)
        wire = self.config / (self.native + '.jsonl')
        wire.write_text('private data\n', encoding='utf-8')
        with patch.object(self.app, 'connection_capacity_available', return_value=False):
            with self.assertRaisesRegex(ValueError, '가득'):
                self.app.check_work_connection(self.sid)
        self.assertEqual(False, self.app.check_work_connection(self.sid)['alreadyConnected'])
        self.assertIsNone(self.item['bridge'])
        self.assertNotIn('connection', self.item)
        self.app.connect(self.sid)
        active = self.item['bridge']
        self.assertIsNone(active.process.poll())
        with patch('local_app.server.ClaudeSession') as launch:
            self.assertTrue(self.app.check_work_connection(self.sid)['alreadyConnected'])
            self.assertIs(active, self.item['bridge'])
            self.assertIsNone(active.process.poll())
            launch.assert_not_called()
        self.assertEqual('private data\n', wire.read_text(encoding='utf-8'))

    def test_preconditions_never_start_a_cli(self):
        with patch('local_app.server.ClaudeSession') as launch:
            for field, value in [('trusted', False), ('kind', 'chat'), ('state', 'running'), ('_restarting', True),
                                 ('_connecting', True), ('branch', {'status': 'pending'}), ('_dispatchClaim', 'job')]:
                with self.subTest(field=field), patch.dict(self.item, {field: value}), self.assertRaises(ValueError):
                    self.app.check_work_connection(self.sid)
            with patch.object(self.app, 'demo', True), self.assertRaises(ValueError):
                self.app.check_work_connection(self.sid)
            launch.assert_not_called()

    def test_auth_does_not_offer_session_recovery_or_expose_untrusted_text(self):
        command = [sys.executable, '-c', 'import sys; print("Not logged in PRIVATE_DATA", file=sys.stderr)']
        self.item['_missingResumeId'] = self.native
        with patch.object(self.app, 'command', command), self.assertRaises(BridgeError) as result:
            self.app.check_work_connection(self.sid)
        self.assertEqual('cli_authentication', result.exception.code)
        self.assertNotIn('PRIVATE_DATA', str(result.exception))
        self.assertFalse(self.app.workspace_status(self.sid)['canHandoff'])
        self.assertEqual('idle', self.item['state'])

    def test_failed_send_publishes_one_error_and_preserves_id_after_switch(self):
        self.app.send(self.sid, '방금 작성한 내용', [])
        limit = time.monotonic() + 8
        while time.monotonic() < limit and self.item['state'] != 'error':
            time.sleep(.05)
        for reader in self.item['bridge']._readers:
            reader.join(3)
        failures = [e['data']['code'] for e in self.item['events'] if e['type'] == 'error']
        self.assertEqual(['resume_session_not_found'], failures)
        view = self.app.public(self.item)
        self.assertEqual(self.native, view['sessionId'])
        self.assertEqual(failures[0], view['displayFailure']['code'])
        self.assertTrue(self.app.workspace_status(self.sid)['canHandoff'])
        self.assertNotIn('_missingResumeId', view)
        self.assertFalse(list(self.config.glob('*.jsonl')))
        self.app.emit(self.sid, 'connected', {'sessionId': self.native})
        self.assertNotIn('_missingResumeId', self.item)
        self.assertFalse(self.app.workspace_status(self.sid)['canHandoff'])

    def test_cleanup_failure_does_not_promote_a_probe_to_live_connection(self):
        self.config.mkdir(exist_ok=True)
        (self.config / (self.native + '.jsonl')).write_text('fixture\n', encoding='utf-8')
        with patch.object(ClaudeSession, 'close', side_effect=OSError('close failed')):
            with self.assertRaises(BridgeError) as caught:
                self.app.check_work_connection(self.sid)
        self.assertEqual('stop_cleanup_unverified', caught.exception.code)
        probe = self.item['bridge']
        self.addCleanup(probe.close)
        self.assertFalse(probe.closed)
        self.assertEqual('failed', self.app.stop_state(self.item))
        with self.assertRaises(BridgeError):
            self.app.send(self.sid, 'never send to a probe', [])
        with self.assertRaises(BridgeError):
            self.app.check_work_connection(self.sid)
        self.assertTrue(probe.close())
        self.assertTrue(probe.cleanup_complete)
        self.assertFalse(self.app.check_work_connection(self.sid)['alreadyConnected'])

    def test_shutdown_releases_probe_when_cli_never_replies(self):
        signal = self.base / 'started'
        self.app.command = [sys.executable, '-c',
                            'import sys,time,pathlib; sys.stdin.readline(); pathlib.Path(sys.argv[1]).touch(); time.sleep(40)',
                            str(signal)]
        errors = []

        def check():
            try:
                with self.app.operation():
                    self.app.check_work_connection(self.sid)
            except Exception as e:
                errors.append(e)
        caller = threading.Thread(target=check, daemon=True)
        caller.start()
        end = time.monotonic() + 5
        while time.monotonic() < end and not signal.exists():
            time.sleep(.05)
        self.assertTrue(signal.exists())
        probe = self.item['_connectionProbe']
        with self.assertRaises(ValueError):
            self.app.check_work_connection(self.sid)
        with self.assertRaises(ValueError):
            self.app.send(self.sid, 'not sent', [])
        self.assertTrue(self.app.close())
        caller.join(5)
        self.assertFalse(caller.is_alive())
        self.assertTrue(errors)
        self.assertTrue(probe.cleanup_complete)
        self.assertIsNotNone(probe.process.poll())
        self.assertNotIn('_connectionProbe', self.item)
