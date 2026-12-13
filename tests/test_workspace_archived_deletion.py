"""End-to-end deletion scope, interruption and admission for archived work only."""
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

from local_app.history import entry_id
from local_app.server import LocalApp, Server, WORKSPACE_VERSION
from local_app.session_visibility import SessionVisibility


class ArchivedDeletionTests(unittest.TestCase):
    def setUp(self):
        build = Path(__file__).resolve().parents[1] / 'build'
        build.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=build, prefix='del-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state, self.folder = self.root / 'state', self.root / 'work'
        self.folder.mkdir()
        self.original = self.folder / '결과.xlsx'
        self.original.write_bytes(b'original')
        self.app = LocalApp(self.state, demo=True)
        self.addCleanup(lambda: self.app.close())
        self.sid, self.other = [self.app.create(str(self.folder), True, title=name)['id']
                                for name in ('정산 검증', '이어서')]
        self.body = self.state / 'history-sessions' / (self.sid + '.json')

    def restart(self):
        self.app.close()
        self.app = LocalApp(self.state, demo=True)

    def mark(self, sid, files):
        item = self.app.get(sid)
        item['messages'] = [{'role': 'user', 'text': '확인', 'files': files},
                            {'role': 'assistant', 'text': '결과 ' + sid}]
        self.app.save(sid)
        key = entry_id(sid, 1, item['messages'][1])
        self.app.message_library.change(self.app, {'id': sid, 'entryId': key, 'bookmarked': True})
        return (sid, key)

    def upload(self, name):
        return self.app.attachment_store.save(self.sid, name, io.BytesIO(b'copy'), 4)['path']

    def test_deletes_only_one_archived_work_across_restart(self):
        app = self.app
        upload, shared = self.upload('사본.txt'), self.upload('공유.txt')
        app.attachment_store.mark_used([upload, shared])
        own_mark = self.mark(self.sid, [str(self.original), upload, shared])
        other_mark = self.mark(self.other, [shared])
        app.save_draft({'id': self.sid, 'revision': 0, 'draft': {'text': '내 초안', 'attachments': [upload]},
                        'stash': None, 'selectedId': self.sid})
        app.workspace_preferences.remember_mode(app.get(self.sid), 'default')
        app.workspace_preferences.remember_mode(app.get(self.other), 'default')
        gid = app.change_session_groups({'action': 'create', 'name': '테스트'})['groupId']
        for sid in (self.sid, self.other):
            app.change_session_groups({'action': 'move', 'id': sid, 'groupId': gid})
        app.reorder_session(self.sid, self.other, 'before')
        app.hide_session(self.sid, True)
        other_body = self.body.with_name(self.other + '.json')
        saved = other_body.read_bytes()
        self.restart()
        self.assertTrue(self.app.sessions[self.other]['_historyUnloaded'])
        self.assertEqual({'ok': True, 'deletedId': self.sid, 'cleanupPending': False},
                         self.app.delete_archived_session(self.sid, True))
        self.assertTrue(self.app.sessions[self.other]['_historyUnloaded'])
        with self.assertRaises(ValueError):
            self.app.restore_session(self.sid)
        with self.assertRaises(ValueError):
            self.app.save_draft({'id': self.sid, 'revision': 0, 'draft': {'text': 'late', 'attachments': []}})
        self.restart()
        self.assertNotIn(self.sid, self.app.sessions)
        self.assertNotIn(self.sid, self.app.session_visibility.hidden)
        self.assertNotIn(self.sid, self.app.session_order.ids)
        self.assertEqual({self.other: gid}, self.app.session_groups.assignments)
        self.assertNotIn(self.sid, self.app.workspace_preferences.data['modes'])
        self.assertIn(self.other, self.app.workspace_preferences.data['modes'])
        self.assertNotIn(own_mark, self.app.message_library._marks)
        self.assertIn(other_mark, self.app.message_library._marks)
        self.assertEqual(0, self.app.archived_sessions()['total'])
        self.assertFalse(self.body.exists())
        self.assertFalse(Path(upload).exists())
        self.assertEqual(b'copy', Path(shared).read_bytes())
        self.assertEqual(b'original', self.original.read_bytes())
        self.assertEqual(saved, other_body.read_bytes())
        snapshot = self.app.drafts.snapshot()
        self.assertNotIn(self.sid, [entry['id'] for entry in snapshot['entries']])
        self.assertNotEqual(self.sid, snapshot['selectedId'])

    def test_requires_archived_work_and_exact_confirmation(self):
        chat = self.app.create(kind='chat')['id']
        for value in (self.sid, chat, str(uuid.uuid4()), '../work', [], None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.app.delete_archived_session(value, True)
        self.app.hide_session(self.sid, True)
        for value in (False, None, 1, 'true'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.app.delete_archived_session(self.sid, value)
        self.assertTrue(self.app.restore_session(self.sid)['restored'])
        with self.assertRaises(ValueError):
            self.app.delete_archived_session(self.sid, True)
        self.assertTrue(self.body.is_file())
        self.assertIn(chat, self.app.sessions)

    def test_live_or_pending_tasks_cannot_be_deleted(self):
        item = self.app.get(self.sid)
        self.app.hide_session(self.sid, True)
        for key, flag in [('state', 'running'), ('state', 'approval'), ('bridge', object()),
                          ('_observationPending', True), ('requests', {'r': {}}), ('pendingRunId', 'job'),
                          ('backgroundTaskState', {'tasks': [{'state': 'running'}]})]:
            with self.subTest(key=key), patch.dict(item, {key: flag}), self.assertRaises(ValueError):
                self.app.delete_archived_session(self.sid, True)
        with patch.dict(self.app._handoff_jobs, {self.sid: object()}), self.assertRaises(ValueError):
            self.app.delete_archived_session(self.sid, True)
        self.assertTrue(self.body.is_file())
        self.assertFalse(self.app.session_visibility.pending)

    def test_admitted_upload_keeps_work_until_finished(self):
        with self.app.chat_io(self.sid):
            self.app.hide_session(self.sid, True)
            with self.assertRaises(ValueError):
                self.app.delete_archived_session(self.sid, True)
        self.assertFalse(self.app.delete_archived_session(self.sid, True)['cleanupPending'])

    def test_failure_before_commit_keeps_archive_restorable(self):
        self.app.hide_session(self.sid, True)
        with patch.object(self.app.session_visibility, '_persist', side_effect=OSError('full')):
            with self.assertRaises(OSError):
                self.app.delete_archived_session(self.sid, True)
        self.restart()
        self.assertTrue(self.app.restore_session(self.sid)['restored'])

    def test_cleanup_interruption_never_restores_and_next_start_retries(self):
        self.app.hide_session(self.sid, True)
        with patch.object(self.app.progress_logs, 'delete_session', side_effect=OSError('busy')):
            self.assertTrue(self.app.delete_archived_session(self.sid, True)['cleanupPending'])
        self.assertTrue(self.body.exists())
        self.assertEqual({self.sid}, SessionVisibility(self.state).pending)
        with self.assertRaises(ValueError):
            self.app.restore_session(self.sid)
        self.app.hide_session(self.other, True)
        self.restart()
        self.assertFalse(self.app.session_visibility.pending)
        self.assertFalse(self.body.exists())
        self.assertEqual([self.other], [s['id'] for s in self.app.archived_sessions()['sessions']])

    def test_index_failure_retains_body_until_restart(self):
        self.app.hide_session(self.sid, True)
        with patch.object(self.app.history, 'save', side_effect=OSError('busy')):
            self.assertTrue(self.app.delete_archived_session(self.sid, True)['cleanupPending'])
        self.assertTrue(self.body.exists())
        self.assertEqual(0, self.app.archived_sessions()['total'])
        self.restart()
        self.assertNotIn(self.sid, self.app.sessions)
        self.assertFalse(self.body.exists())
        self.assertFalse(self.app.session_visibility.pending)

    def test_invalid_pending_journal_never_touches_active_task(self):
        self.app.hide_session(self.sid, True)
        self.app.session_visibility.path.write_text(json.dumps({'schemaVersion': 1,
            'hiddenIds': [self.sid], 'pendingDeletionIds': [self.other]}), encoding='utf-8')
        self.restart()
        self.assertTrue(self.app.session_visibility.warning)
        self.assertIn(self.other, self.app.sessions)
        self.assertTrue(self.body.exists())
        self.assertFalse(self.app.session_visibility.pending)

    def test_update_recovery_keeps_only_other_work_and_its_shared_attachment(self):
        upload = self.upload('공유.txt')
        self.app.hide_session(self.sid, True)
        saved = {'schemaVersion': 1, 'status': 'ready', 'targetVersion': WORKSPACE_VERSION,
                 'requestId': 'a'*32, 'snapshot': {'sessionId': self.sid, 'drafts': [
                     {'id': self.sid, 'text': '정리할 초안', 'attachments': []},
                     {'id': self.other, 'text': '남길 초안', 'attachments': [upload]}]}}
        live = self.state / 'upgrade-drafts.json'
        retained = self.state / 'upgrade-recovery' / ('b'*32 + '.json')
        retained.parent.mkdir(exist_ok=True)
        live.write_text(json.dumps(saved), encoding='utf-8')
        saved['requestId'] = 'b'*32
        retained.write_text(json.dumps(saved), encoding='utf-8')
        self.restart()
        self.assertFalse(self.app.delete_archived_session(self.sid, True)['cleanupPending'])
        for path in (live, retained):
            snapshot = json.loads(path.read_text(encoding='utf-8'))['snapshot']
            self.assertIsNone(snapshot['sessionId'])
            self.assertEqual([saved['snapshot']['drafts'][1]], snapshot['drafts'])
        self.assertEqual(snapshot, self.app.upgrade.restore['snapshot'])
        self.assertEqual(b'copy', Path(upload).read_bytes())

    def test_pending_retry_leaves_an_unrelated_or_corrupted_body_alone(self):
        self.app.hide_session(self.sid, True)
        with patch.object(self.app.progress_logs, 'delete_session', side_effect=OSError('busy')):
            self.assertTrue(self.app.delete_archived_session(self.sid, True)['cleanupPending'])
        other = self.body.with_name(self.other + '.json').read_bytes()
        self.body.write_bytes(other)
        self.restart()
        self.assertIn(self.sid, self.app.session_visibility.pending)
        self.assertEqual(other, self.body.read_bytes())
        self.assertIn(self.other, self.app.sessions)

    def test_no_session_copies_does_not_read_unrelated_bodies(self):
        self.app.hide_session(self.sid, True)
        self.restart()
        self.app.get(self.sid, _internal=True)
        with patch.object(self.app.history, 'read_body', wraps=self.app.history.read_body) as read:
            self.assertFalse(self.app.delete_archived_session(self.sid, True)['cleanupPending'])
            self.assertTrue(all(call.args[0]['id'] == self.sid for call in read.call_args_list))

    def test_route_authentication_confirmation_and_replay(self):
        self.app.hide_session(self.sid, True)
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(payload, token=True):
            headers = {'Content-Type': 'application/json', 'Origin': server.origin}
            if token:
                headers['Authorization'] = 'Bearer ' + self.app.token
            request = Request(server.origin + '/api/sessions/delete', headers=headers,
                              data=json.dumps(payload).encode())
            try:
                response = urlopen(request, timeout=6)
            except HTTPError as exc:
                response = exc
            with response:
                return response.status
        valid = {'id': self.sid, 'confirmed': True}
        self.assertEqual(403, post(valid, False))
        self.assertEqual(400, post({'id': self.sid}))
        self.assertEqual(400, post({**valid, 'workspace': str(self.folder)}))
        self.assertEqual(200, post(valid))
        self.assertEqual(400, post(valid))
        self.assertEqual(b'original', self.original.read_bytes())
