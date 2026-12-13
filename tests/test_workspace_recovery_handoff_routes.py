"""Authenticated review/commit boundary for app-history recovery."""
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_app.server import Server
from tests import test_workspace_folder_recovery as folder_fixture


class RecoveryHandoffRouteTests(unittest.TestCase):
    def setUp(self):
        self.fixture = folder_fixture.FolderRecoveryTests('test_existing_folder_is_unchanged_and_missing_has_explicit_recovery')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.app = self.fixture.app
        self.sid = self.fixture.sid
        self.fixture.missing()
        self.fixture.recover()
        self.server = Server(self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, route, data=None, *, auth=True):
        headers = {'Content-Type': 'application/json'}
        if auth:
            headers['Authorization'] = 'Bearer ' + self.app.token
        req = Request(self.server.origin + route, headers=headers,
                      data=json.dumps(data).encode() if data is not None else None)
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def test_only_matching_authenticated_cancel_stops_preview_then_retry_can_run(self):
        preview = '/api/session/recovery-handoff-preview'
        cancel = '/api/session/recovery-handoff-cancel'
        payload = {'id': self.sid, 'requestId': 'a' * 32}
        self.app.trust_workspace(self.sid)
        started = threading.Event()
        results = []
        def slow(command, info, folder, text, model, stop, config):
            started.set()
            stop.wait(4)
            return '취소한 결과'
        for invalid in [dict(payload, refresh='true'), dict(payload, requestId=None), dict(payload, requestId='bad')]:
            self.assertEqual(400, self.request(preview, invalid)[0])
        with patch('local_app.task_handoff.summarize_history', side_effect=slow):
            thread = threading.Thread(target=lambda: results.append(self.request(preview, payload)))
            thread.start()
            self.assertTrue(started.wait(2))
            self.assertEqual(403, self.request(cancel, payload, auth=False)[0])
            self.assertEqual(400, self.request(cancel, dict(payload, requestId=None))[0])
            self.assertFalse(self.request(cancel, dict(payload, requestId='b' * 32))[1]['cancelled'])
            self.assertFalse(self.app._handoff_jobs[self.sid].is_set())
            self.assertTrue(self.request(cancel, payload)[1]['cancelled'])
            thread.join(5)
            self.assertEqual(400, self.request(preview, payload)[0])
        self.assertEqual(400, results[0][0])
        self.assertIn('취소', results[0][1]['error'])
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual({}, self.app._recovery_handoff_previews)
        with patch('local_app.task_handoff.summarize_history', side_effect=['새 요약', '수정한 요약']):
            self.assertEqual('새 요약', self.request(preview, dict(payload, requestId='c' * 32))[1]['summary'])
            retry = self.request(preview, dict(payload, refresh=True, requestId='d' * 32))
            self.assertEqual('수정한 요약', retry[1]['summary'])
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_review_requires_auth_trust_and_exact_body_then_commit_is_idempotent(self):
        preview = '/api/session/recovery-handoff-preview'
        commit = '/api/session/recovery-handoff'
        payload = {'id': self.sid}
        with patch('local_app.task_handoff.summarize_history', return_value='### 남은 일\n- 합계를 확인하세요.') as summary:
            self.assertEqual(403, self.request(preview, payload, auth=False)[0])
            self.assertEqual(400, self.request(preview, payload)[0])
            summary.assert_not_called()
            self.app.trust_workspace(self.sid)
            self.assertEqual(400, self.request(preview, dict(payload, prompt='override'))[0])
            status, view = self.request('/api/session/workspace-status?id=' + self.sid)
            self.assertEqual(200, status)
            self.assertTrue(view['canHandoff'])
            status, draft = self.request(preview, payload)
            self.assertEqual(200, status, draft)
            self.assertTrue(draft['historyLimited'])
            self.assertEqual(1, len(self.app.sessions))
            body = dict(payload, confirmationToken=draft['confirmationToken'])
            self.assertEqual(403, self.request(commit, body, auth=False)[0])
            self.assertEqual(400, self.request(commit, dict(body, summary='changed'))[0])
            self.assertEqual(400, self.request(commit, dict(body, confirmationToken='0' * 64))[0])
            status, result = self.request(commit, body)
            self.assertEqual(200, status, result)
            child = result['session']
            self.assertNotEqual(self.sid, child['id'])
            self.assertIsNone(child['sessionId'])
            self.assertEqual([], child['messages'])
            self.assertEqual('app-history', child['handoff']['source'])
            self.assertNotIn('recoveryKey', child['handoff'])
            self.assertNotIn('configRoot', child['handoff'])
            self.assertEqual(child['id'], self.request(commit, body)[1]['session']['id'])
            self.assertEqual(2, len(self.app.sessions))
            self.assertEqual(self.fixture.native, self.app.get(self.sid)['sessionId'])
            self.assertFalse((self.fixture.target / 'recovery-wire.jsonl').exists())
            summary.assert_called_once()


if __name__ == '__main__':
    unittest.main()
