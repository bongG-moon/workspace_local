"""Destination occupancy, explicit review and recovery-scoped launch admission."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import threading
import uuid

from test_workspace_folder_recovery import FolderRecoveryTests as _Fixture
from local_app import workspace_recovery
from local_app.server import Server


class RecoveryDestinationTests(unittest.TestCase):
    setUp = _Fixture.setUp
    open_app = _Fixture.open_app
    missing = _Fixture.missing
    recover = _Fixture.recover

    def peer(self, folder=None):
        sid = self.app.create(str(folder or self.target), True, title='Other task')['id']
        return self.app.get(sid)

    def check(self, action='connect', target=None):
        return self.app.check_workspace_recovery(self.sid, str(self.old), action,
            str(target or self.target) if action == 'connect' else None)

    def confirmed(self, review):
        return self.app.recover_workspace(self.sid, str(self.old), review['action'],
            review['workspace'] if review['action'] == 'connect' else None,
            review.get('confirmationToken'))

    def test_empty_unused_folder_review_and_recovery(self):
        self.missing(); review = self.check()
        self.assertTrue(review['canRecover'])
        self.assertFalse(review['requiresConfirmation'])
        self.assertFalse(review['hasExistingFiles'])
        self.assertEqual([], review['relatedSessions'])
        self.assertTrue(self.confirmed(review)['ok'])

    def test_finished_owner_and_existing_files_require_bound_confirmation(self):
        other = self.peer(); other['state'] = 'done'
        (self.target / 'report.md').write_text('other result')
        self.missing(); review = self.check()
        self.assertTrue(review['canRecover'])
        self.assertTrue(review['requiresConfirmation'])
        self.assertTrue(review['hasExistingFiles'])
        self.assertEqual('Other task', review['relatedSessions'][0]['title'])
        self.assertFalse(review['relatedSessions'][0]['busy'])
        with self.assertRaisesRegex(ValueError, '다시 확인'): self.recover()
        self.assertEqual(str(self.old), self.item['workspace'])
        self.confirmed(review)
        self.assertEqual('other result', (self.target / 'report.md').read_text())

    def test_active_hidden_owner_and_parent_child_overlap_block(self):
        parent = self.root / 'parent'; parent.mkdir()
        child = parent / 'child'; child.mkdir()
        other = self.peer(parent); other['state'] = 'running'
        self.app.session_visibility.set_hidden(other['id'], True)
        self.missing()
        for target, relation in ((parent, 'same'), (child, 'parent')):
            with self.subTest(relation=relation):
                review = self.check(target=target)
                self.assertFalse(review['canRecover'])
                self.assertEqual(relation, review['relatedSessions'][0]['relation'])
                self.assertNotIn('confirmationToken', review)
                with self.assertRaises(ValueError): self.confirmed(review)
        other['workspace'] = str(child)
        self.assertEqual('child', self.check(target=parent)['relatedSessions'][0]['relation'])

    def test_in_flight_open_connection_and_unverified_cleanup_block(self):
        other = self.peer(); self.missing()
        for key in ('_connecting', '_restarting', '_dispatchClaim', '_capacityReservation',
                    '_observationPending', '_resultReviews', 'pendingRunId', 'requests'):
            with self.subTest(key=key):
                other[key] = 'busy'
                self.assertFalse(self.check()['canRecover'])
                other.pop(key)
        for bridge in (SimpleNamespace(closed=False), SimpleNamespace(closed=True, cleanup_complete=False),
                       SimpleNamespace(closed=True, cleanup_complete=True, descendant_cleanup_uncertain=True)):
            other['bridge'] = bridge
            try: self.assertFalse(self.check()['canRecover'])
            finally: other['bridge'] = None

    def test_queued_requests_and_active_schedules_block(self):
        other = self.peer(); self.missing()
        for pending in ({'queue': [{'status': status}], 'schedules': []} for status in
                        ('queued', 'dispatching', 'submitted', 'needs_review')):
            def snapshot(sid=None):
                return pending if sid == other['id'] else {'queue': [], 'schedules': []}
            with self.subTest(pending=pending), patch.object(self.app.dispatch.queue, 'snapshot', side_effect=snapshot):
                self.assertFalse(self.check()['canRecover'])
        with patch.object(self.app.dispatch.queue, 'snapshot', side_effect=lambda sid=None:
                {'queue': [], 'schedules': [{'enabled': True}]} if sid == other['id'] else {'queue': [], 'schedules': []}):
            self.assertFalse(self.check()['canRecover'])
        with patch.object(self.app.dispatch.queue, 'snapshot', side_effect=lambda sid=None:
                {'queue': [], 'schedules': [{'enabled': False}]} if sid == other['id'] else {'queue': [], 'schedules': []}):
            self.assertTrue(self.check()['canRecover'])

    def test_unknown_background_from_dormant_history_is_not_finished(self):
        other = self.peer()
        other['backgroundTaskState'] = {'revision': 1, 'connectionGeneration': 'test', 'tasks': [
            {'taskId': 'task', 'state': 'running', 'startedAt': 1, 'updatedAt': 1}], 'limited': False}
        self.app.save(other['id']); self.missing(); self.app.close()
        self.app = self.open_app(); self.item = self.app.get(self.sid)
        other = self.app.sessions[other['id']]
        self.assertTrue(other['_historyUnloaded'])
        self.assertFalse(self.check()['canRecover'])
        self.assertTrue(other['_historyUnloaded'], 'review must not populate history LRU')

    def test_dormant_body_pending_request_is_authoritative_over_stale_index(self):
        other = self.peer()
        other['lastRunId'] = other['pendingRunId'] = uuid.uuid4().hex
        self.app.save(other['id'])
        other.pop('pendingRunId')
        other.update(_historyIndexOnly=True, _historyUnloaded=True, _historyMetadataPending=True)
        self.missing()
        review = self.check()
        self.assertFalse(review['canRecover'])
        self.assertIn('종료 여부', review['relatedSessions'][0]['reason'])
        self.assertTrue(other['_historyUnloaded'])

    def test_destination_becoming_busy_after_review_blocks_before_mutation(self):
        other = self.peer(); self.missing(); review = self.check()
        other['state'] = 'running'
        with self.assertRaisesRegex(ValueError, '사용하고'): self.confirmed(review)
        self.assertEqual(str(self.old), self.item['workspace'])
        self.assertNotIn('workspaceRecovery', self.item)

    def test_review_token_cannot_target_another_folder_or_outlive_identity(self):
        (self.target / 'report.md').write_text('unchanged')
        self.missing(); review = self.check()
        other = self.root / 'other'; other.mkdir()
        with self.assertRaisesRegex(ValueError, '다시 확인'):
            self.app.recover_workspace(self.sid, str(self.old), 'connect', str(other), review['confirmationToken'])
        with patch('local_app.workspace_recovery.time.time', return_value=0):
            with self.assertRaisesRegex(ValueError, '다시 확인'): self.confirmed(review)
        with patch('local_app.workspace_recovery.time.time', return_value=10**10):
            with self.assertRaisesRegex(ValueError, '다시 확인'): self.confirmed(review)
        self.target.rename(self.root / 'old-destination'); self.target.mkdir()
        with self.assertRaisesRegex(ValueError, '다시 확인'): self.confirmed(review)
        self.assertEqual(str(self.old), self.item['workspace'])

    def test_new_owner_or_file_after_review_requires_fresh_confirmation(self):
        self.missing(); review = self.check()
        self.peer()
        with self.assertRaisesRegex(ValueError, '다시 확인'): self.confirmed(review)
        review = self.check()
        (self.target / 'new.txt').write_text('new file')
        with self.assertRaisesRegex(ValueError, '다시 확인'): self.confirmed(review)

    def test_recreate_also_checks_other_session_ownership(self):
        other = self.peer(self.old); other['state'] = 'running'
        self.missing()
        self.assertFalse(self.check('recreate')['canRecover'])
        with self.assertRaises(ValueError): self.recover('recreate')
        self.assertFalse(self.old.exists())
        other['state'] = 'done'; review = self.check('recreate')
        self.assertTrue(review['requiresConfirmation'])
        self.confirmed(review)
        self.assertTrue(self.old.is_dir())
        self.assertEqual([], list(self.old.iterdir()))

    def test_recovery_guard_is_symmetric_and_normal_shared_folders_stay_allowed(self):
        other = self.peer()
        self.missing(); self.confirmed(self.check()); self.app.trust_workspace(self.sid)
        other['state'] = 'running'
        for operation in (lambda: self.app.connect(self.sid), lambda: self.app.send(self.sid, 'continue', [])):
            with self.assertRaisesRegex(ValueError, '사용하고'): operation()
        other['state'] = 'done'; self.item['state'] = 'running'
        for operation in (lambda: self.app.connect(other['id']), lambda: self.app.send(other['id'], 'continue', [])):
            with self.assertRaisesRegex(ValueError, '사용하고'): operation()
        self.item.pop('workspaceRecovery')
        workspace_recovery.ensure_launch_available(self.app, other)
        self.assertFalse((self.target / 'recovery-wire.jsonl').exists())

    def test_http_preflight_is_authenticated_and_acknowledgement_is_scoped(self):
        self.peer(); self.missing()
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        payload = {'id': self.sid, 'expectedWorkspace': str(self.old), 'action': 'connect', 'workspace': str(self.target)}
        def request(route, body, auth=True):
            headers = {'Content-Type': 'application/json'}
            if auth: headers['Authorization'] = 'Bearer ' + self.app.token
            req = Request(server.origin + route, data=json.dumps(body).encode(), headers=headers)
            try: response = urlopen(req, timeout=5)
            except HTTPError as error: response = error
            with response: return response.status, json.load(response)
        try:
            self.assertEqual(403, request('/api/session/workspace-recovery-check', payload, False)[0])
            code, review = request('/api/session/workspace-recovery-check', payload)
            self.assertEqual(200, code)
            self.assertEqual(400, request('/api/session/workspace-recover', payload)[0])
            code, result = request('/api/session/workspace-recover', dict(payload, confirmationToken=review['confirmationToken']))
            self.assertEqual(200, code, result)
            self.assertFalse(result['session']['trusted'])
            self.assertEqual(400, request('/api/session/workspace-recover', dict(payload, confirmationToken=review['confirmationToken']))[0])
        finally:
            server.shutdown(); server.server_close(); thread.join(2)


del _Fixture  # Imported fixture methods are not another collected test class.

if __name__ == '__main__':
    unittest.main()
