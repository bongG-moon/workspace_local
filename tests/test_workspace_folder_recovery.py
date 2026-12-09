"""Folder recovery preserves native conversations while dropping folder authority."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

from local_app.bridge import BridgeError
from local_app.server import LocalApp, Server, workspace_folder


FIXTURE = [sys.executable, '-B', str((Path(__file__).parent / 'fixtures/workspace_recovery_cli.py').resolve())]
INFO = {'help': '--permission-mode <mode> (choices: "manual", "auto")\n--resume [value]\n'}


class FolderRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='ax-folder-recovery-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.old = self.root / 'old'; self.old.mkdir()
        self.target = self.root / 'selected'; self.target.mkdir()
        self.app = self.open_app()
        self.sid = self.app.create(str(self.old), True)['id']
        self.native = str(uuid.uuid4())
        self.item = self.app.get(self.sid)
        self.item.update(sessionId=self.native, title='Keep this conversation',
            messages=[{'role': 'assistant', 'text': '[result](out.txt)', 'runId': 'earlier'},
                      {'role': 'user', 'text': 'Keep the context', 'files': [str(self.old / 'input.txt')]}],
            attachments=[str(self.old / 'input.txt')],
            artifacts=[{'path': str(self.old / 'out.txt'), 'name': 'out.txt', 'change': 'created',
                        'runId': 'earlier', 'observedAt': 1, 'size': 4}])
        self.app.save(self.sid)

    def open_app(self):
        app = LocalApp(self.root / 'state', command=FIXTURE, info=INFO,
                       managed_workspace_root=self.root / 'managed')
        self.addCleanup(app.close)
        return app

    def missing(self):
        self.old.rename(self.root / 'moved-original')

    def recover(self, action='connect', target=None):
        return self.app.recover_workspace(self.sid, str(self.old), action,
            str(target or self.target) if action == 'connect' else None)

    def wait(self, predicate):
        end = time.monotonic() + 6
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.01)
        self.fail('Fixture did not settle: ' + repr(self.item.get('state')))

    def test_existing_folder_is_unchanged_and_missing_has_explicit_recovery(self):
        self.assertEqual('available', self.app.workspace_status(self.sid)['status'])
        self.assertFalse(self.app.workspace_status(self.sid)['canRecover'])
        with self.assertRaises(ValueError):
            self.recover()
        self.missing()
        status = self.app.workspace_status(self.sid)
        self.assertEqual('missing', status['status'])
        self.assertTrue(status['canRecover'])
        self.assertTrue(status['canRecreate'])
        with self.assertRaises(BridgeError) as raised:
            workspace_folder(self.item)
        self.assertEqual('workspace_missing', raised.exception.code)
        for call in (lambda: self.app.send(self.sid, 'continue', []), lambda: self.app.connect(self.sid)):
            with self.assertRaises(BridgeError) as raised:
                call()
            self.assertEqual('workspace_missing', raised.exception.code)

    def test_permission_failure_is_not_missing_and_cannot_recreate(self):
        with patch('local_app.workspace_recovery.workspace_path', side_effect=PermissionError('denied')):
            status = self.app.workspace_status(self.sid)
            self.assertEqual('unavailable', status['status'])
            self.assertFalse(status['canRecover'])
            self.assertFalse(status['canRecreate'])
            with self.assertRaises(ValueError):
                self.recover('recreate')

    def test_reconnect_preserves_ids_history_files_and_resets_control_authority(self):
        self.item.update(_allowBypass=True, _sessionControls={'permissionMode': 'bypassPermissions'},
            _idleRestoreControls={'model': 'old'}, _controlBaselines={'permissionMode': 'bypassPermissions'},
            _pendingControlRestore={'permissionMode'}, _controlRestoreIssues={'permissionMode': {}},
            _inheritPermissionMode=True, modelOverride='old', permissionModeOverride='auto')
        attachments, artifacts = list(self.item['attachments']), list(self.item['artifacts'])
        old_preferences = self.app.workspace_preferences.data.copy()
        self.missing()
        with patch('local_app.bridge.subprocess.Popen') as launch:
            result = self.recover()
        launch.assert_not_called()
        self.assertTrue(result['ok'])
        self.assertEqual(self.sid, result['session']['id'])
        self.assertEqual(self.native, result['session']['sessionId'])
        self.assertEqual('Keep this conversation', result['session']['title'])
        self.assertEqual(attachments, self.item['attachments'])
        self.assertEqual(artifacts, self.item['artifacts'])
        self.assertEqual('[result](out.txt)', self.item['messages'][0]['text'])
        self.assertTrue(all(row['workspaceDetached'] for row in self.item['messages']))
        self.assertFalse(self.item['trusted'])
        self.assertTrue(self.app.workspace_status(self.sid)['pendingTrust'])
        self.assertEqual({'permissionMode': 'default'}, self.item['_sessionControls'])
        for key in ('_allowBypass', '_idleRestoreControls', '_controlBaselines', '_pendingControlRestore',
                    '_controlRestoreIssues', '_inheritPermissionMode', 'modelOverride', 'permissionModeOverride'):
            self.assertNotIn(key, self.item)
        self.assertEqual(old_preferences, self.app.workspace_preferences.data)
        self.assertEqual({'resume': self.native, 'require_resume_identity': True, 'require_workspace_identity': True},
                         self.app._resume_options(self.item))
        self.assertTrue((self.root / 'moved-original').is_dir())

    def test_globally_approved_target_stays_untrusted_after_restart_until_explicit_trust(self):
        self.app.create(str(self.target), True)
        self.missing()
        checked = self.app.check_workspace_recovery(self.sid, str(self.old), 'connect', str(self.target))
        self.app.recover_workspace(self.sid, str(self.old), 'connect', str(self.target), checked['confirmationToken'])
        self.app.close()
        restored = self.open_app()
        item = restored.get(self.sid)
        self.assertFalse(item['trusted'])
        self.assertTrue(restored.workspace_status(self.sid)['pendingTrust'])
        self.assertTrue(item['messages'][0]['workspaceDetached'])
        with self.assertRaises(ValueError):
            restored.connect(self.sid)
        restored.trust_workspace(self.sid)
        self.assertTrue(item['trusted'])
        self.assertFalse(restored.workspace_status(self.sid)['pendingTrust'])
        self.assertEqual({'permissionMode': 'default'}, restored.workspace_preferences.mode(item))
        restored.close()
        again = self.open_app()
        self.assertTrue(again.get(self.sid)['trusted'])
        self.assertEqual(self.native, again._resume_options(again.get(self.sid))['resume'])

    def test_pending_trust_allows_correcting_a_selected_folder(self):
        self.missing(); self.recover()
        other = self.root / 'correct'; other.mkdir()
        status = self.app.workspace_status(self.sid)
        self.assertEqual('available', status['status'])
        self.assertTrue(status['canRecover'])
        self.assertFalse(status['canRecreate'])
        self.app.recover_workspace(self.sid, str(self.target), 'connect', str(other))
        self.assertEqual(str(other), self.item['workspace'])

    def test_recreate_only_final_leaf_and_does_not_restore_or_move_files(self):
        (self.old / 'old-file.txt').write_text('original')
        self.missing()
        result = self.recover('recreate')
        self.assertTrue(self.old.is_dir())
        self.assertEqual([], list(self.old.iterdir()))
        self.assertIn('삭제된 파일이 복원된 것은 아닙니다', result['message'])
        self.assertEqual('original', (self.root / 'moved-original/old-file.txt').read_text())
        self.assertFalse(self.item['trusted'])
        self.assertFalse(self.app.workspace_preferences.approved(self.old))

    def test_no_recursive_recreation_and_existing_file_is_not_missing(self):
        self.missing()
        self.item['workspace'] = str(self.root / 'missing-parent' / 'child')
        status = self.app.workspace_status(self.sid)
        self.assertTrue(status['canRecover'])
        self.assertFalse(status['canRecreate'])
        with self.assertRaises(ValueError):
            self.app.recover_workspace(self.sid, self.item['workspace'], 'recreate')
        self.assertFalse((self.root / 'missing-parent').exists())
        self.item['workspace'] = str(self.old)
        self.old.write_text('not a folder')
        self.assertEqual('unavailable', self.app.workspace_status(self.sid)['status'])
        self.assertFalse(self.app.workspace_status(self.sid)['canRecover'])

    def test_unsafe_target_and_stale_expected_do_not_change_connection(self):
        self.missing()
        for target in ('relative', str(self.root / '..' / 'outside'), str(self.root / 'state'),
                       str(self.root), str(Path(self.root.anchor)), r'\\server\share',
                       str(self.target / 'file:stream'), str(self.target / 'a?b'), ''):
            with self.subTest(target=target), self.assertRaises((ValueError, OSError)):
                self.app.recover_workspace(self.sid, str(self.old), 'connect', target)
            self.assertEqual(str(self.old), self.item['workspace'])
        with self.assertRaisesRegex(ValueError, '이미 변경'):
            self.app.recover_workspace(self.sid, str(self.target), 'connect', str(self.target))

    def test_linked_target_is_rejected(self):
        self.missing()
        link = self.root / 'linked'
        try:
            link.symlink_to(self.target, target_is_directory=True)
        except OSError:
            self.skipTest('Creating a symbolic link is unavailable')
        with self.assertRaises(ValueError):
            self.recover(target=link)
        self.assertEqual(str(self.old), self.item['workspace'])

    def test_active_transitions_pending_decisions_and_live_connection_block_mutation(self):
        self.missing()
        for key, value in [('state', 'running'), ('state', 'starting'), ('state', 'stopping'),
            ('requests', {'pending': True}), ('choice', {'id': 'question'}), ('pendingRunId', 'old'),
            ('_connecting', True), ('_restarting', 'claim'), ('_dispatchClaim', 'claim'),
            ('_resultReviews', 1), ('_observationPending', True), ('_stopAdmission', True)]:
            old = self.item.get(key)
            self.item[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.recover('recreate')
            self.item[key] = old
            self.assertFalse(self.old.exists())
        self.item['bridge'] = SimpleNamespace(closed=False)
        self.assertIn('연결을 종료', self.app.workspace_status(self.sid)['reason'])
        with self.assertRaises(ValueError):
            self.recover()
        self.item['bridge'] = SimpleNamespace(closed=True, cleanup_complete=False)
        with self.assertRaises(ValueError):
            self.recover()
        self.item['bridge'] = None

    def test_queue_schedule_and_handoff_block_until_user_clears_them(self):
        self.missing()
        for pending in ({'queue': [{'status': 'queued'}], 'schedules': []},
                        {'queue': [{'status': 'needs_review'}], 'schedules': []},
                        {'queue': [], 'schedules': [{'enabled': True}]}):
            with self.subTest(pending=pending), patch.object(self.app.dispatch.queue, 'snapshot', return_value=pending):
                self.assertFalse(self.app.workspace_status(self.sid)['canRecover'])
                with self.assertRaises(ValueError): self.recover()
        self.app._handoff_jobs[self.sid] = object()
        self.assertFalse(self.app.workspace_status(self.sid)['canRecover'])
        self.app._handoff_jobs.pop(self.sid)

    def test_source_background_running_unknown_or_limited_blocks_without_bridge(self):
        self.missing()
        self.assertIsNone(self.item['bridge'])
        for state, limited in (('running', False), ('unknown', False), ('completed', True)):
            self.item['backgroundTaskState'] = {'revision': 1, 'connectionGeneration': 'original',
                'tasks': [{'taskId': 'job', 'state': state, 'startedAt': 1, 'updatedAt': 2}], 'limited': limited}
            with self.subTest(state=state, limited=limited):
                status = self.app.workspace_status(self.sid)
                self.assertFalse(status['canRecover'])
                self.assertIn('종료 여부', status['reason'])
                with self.assertRaisesRegex(ValueError, '종료 여부'):
                    self.app.check_workspace_recovery(self.sid, str(self.old), 'connect', str(self.target))
                for action in ('connect', 'recreate'):
                    with self.assertRaisesRegex(ValueError, '종료 여부'): self.recover(action)
                self.assertFalse(self.old.exists())
                self.assertEqual(str(self.old), self.item['workspace'])

    def test_source_terminal_background_records_allow_recovery(self):
        self.missing()
        for state in ('completed', 'error', 'cancelled'):
            self.item['backgroundTaskState'] = {'revision': 1, 'connectionGeneration': 'original',
                'tasks': [{'taskId': 'job', 'state': state, 'startedAt': 1, 'updatedAt': 2}], 'limited': False}
            with self.subTest(state=state):
                self.assertTrue(self.app.workspace_status(self.sid)['canRecover'])
                self.assertTrue(self.app.check_workspace_recovery(self.sid, str(self.old), 'connect', str(self.target))['canRecover'])
        self.assertTrue(self.recover()['ok'])

    def test_source_background_uncertainty_survives_restart_and_blocks_recovery(self):
        self.item['backgroundTaskState'] = {'revision': 1, 'connectionGeneration': 'original',
            'tasks': [{'taskId': 'job', 'state': 'running', 'startedAt': 1, 'updatedAt': 2}], 'limited': False}
        self.app.save(self.sid); self.missing(); self.app.close()
        self.app = self.open_app(); self.item = self.app.get(self.sid)
        self.assertEqual('unknown', self.item['backgroundTaskState']['tasks'][0]['state'])
        self.assertIsNone(self.item['bridge'])
        self.assertFalse(self.app.workspace_status(self.sid)['canRecover'])
        with self.assertRaisesRegex(ValueError, '종료 여부'): self.recover()
        # Disconnecting an absent bridge is not evidence that its old task ended.
        self.app.stop(self.sid, disconnect=True)
        self.assertEqual('unknown', self.item['backgroundTaskState']['tasks'][0]['state'])
        self.assertFalse(self.app.workspace_status(self.sid)['canRecover'])
        with self.assertRaisesRegex(ValueError, '종료 여부'): self.recover()
        self.assertEqual(str(self.old), self.item['workspace'])

    def test_history_write_failure_restores_original_body_and_keeps_created_empty_folder(self):
        self.missing()
        write = self.app.history._write
        failed = []
        def fail_index_once(path, data):
            if path.name == 'history-index.json' and not failed:
                failed.append(True)
                raise OSError('disk failure')
            return write(path, data)
        with patch.object(self.app.history, '_write', side_effect=fail_index_once):
            with self.assertRaisesRegex(ValueError, '새 폴더는 삭제하지 않았습니다'):
                self.recover('recreate')
        self.assertTrue(failed)
        self.assertEqual(str(self.old), self.item['workspace'])
        self.assertNotIn('workspaceRecovery', self.item)
        self.assertNotIn('workspaceDetached', self.item['messages'][0])
        saved = json.loads((self.root / 'state/history-sessions' / (self.sid + '.json')).read_text(encoding='utf-8'))
        self.assertNotIn('workspaceRecovery', saved)
        self.assertNotIn('workspaceDetached', saved['messages'][0])
        self.assertTrue(self.old.is_dir())
        self.assertEqual([], list(self.old.iterdir()))

    def test_read_only_history_and_invalid_native_id_never_create_folder(self):
        self.missing()
        self.app.history.warning = 'history unavailable'
        with self.assertRaisesRegex(ValueError, 'history unavailable'):
            self.recover('recreate')
        self.app.history.warning = None
        self.item['sessionId'] = 'invalid-native'
        with self.assertRaises(ValueError):
            self.recover('recreate')
        self.assertFalse(self.old.exists())

    def test_same_path_recreation_revokes_old_result_grants_confirmations_and_previews(self):
        outside = self.root / 'result.txt'; outside.write_text('external result')
        self.assertTrue(self.app.result_file_access.record(self.sid, self.old, outside, 'previous'))
        proposal = self.app.result_file_access.propose(self.sid, self.old, outside, 'previous')
        entry = self.old / 'index.html'; entry.write_text('<html>old</html>')
        preview = self.app.project_previews.create(entry, self.old, origin='http://127.0.0.1:8000', owner=self.sid,
                                                  authorize=lambda path, root: True)
        lease = self.app.project_previews._lookup(preview['id'])
        self.missing(); self.recover('recreate'); self.app.trust_workspace(self.sid)
        self.assertFalse(self.app.result_file_access.allows(self.sid, self.old, outside))
        with self.assertRaises(ValueError):
            self.app.result_file_access.confirm(self.sid, self.old, proposal['token'])
        self.assertIsNone(self.app.project_previews._lookup(preview['id']))
        self.assertTrue(lease.revoked.is_set())
        self.assertEqual('external result', outside.read_text())

    def test_active_branch_keeps_child_identity_and_pending_branch_is_blocked(self):
        config = self.root / 'config'
        self.item['branch'] = {'scope': 'latest', 'status': 'pending', 'sourceTaskId': str(uuid.uuid4()),
            'sourceSessionId': str(uuid.uuid4()), 'childSessionId': self.native, 'sourceFingerprint': 'a' * 64,
            'configRoot': str(config), 'sourceTitle': 'parent', 'createdAt': 1}
        self.missing()
        with self.assertRaises(ValueError): self.recover()
        self.item['branch']['status'] = 'active'
        with patch('local_app.bridge.runtime_context', return_value={'configRoot': str(config)}):
            self.recover()
        with patch('local_app.server.runtime_context', return_value={'configRoot': str(config)}):
            options = self.app._resume_options(self.item)
        self.assertEqual(self.native, options['resume'])
        self.assertNotIn('fork_session', options)
        with patch('local_app.server.runtime_context', return_value={'configRoot': str(self.root / 'other')}):
            with self.assertRaises(ValueError): self.app._resume_options(self.item)

    def test_later_native_identity_change_does_not_resume_original_provenance_id(self):
        self.missing(); self.recover()
        current = str(uuid.uuid4()); self.item['sessionId'] = current
        self.assertEqual(self.native, self.item['workspaceRecovery']['nativeSessionId'])
        self.assertEqual(current, self.app._resume_options(self.item)['resume'])
        self.item['sessionId'] = None
        self.assertIsNone(self.app._resume_options(self.item)['resume'])

    def test_external_sync_and_fork_do_not_rebind_old_relative_links(self):
        from local_app.conversation_fork import prepare_fork
        self.item['messages'] = [{'role': 'user', 'text': 'old question'},
                                 {'role': 'assistant', 'text': '[old](out.txt)'}]
        self.missing(); self.recover(); self.app.trust_workspace(self.sid)
        config = self.root / 'config'
        transcript = config / 'projects' / 'folder' / (self.native + '.jsonl')
        transcript.parent.mkdir(parents=True)
        parent = None; rows = []
        messages = [('user', 'old question'), ('assistant', '[old](out.txt)'),
                    ('user', 'external turn'), ('assistant', '[external](other.txt)')]
        for role, text in messages:
            identity = str(uuid.uuid4())
            rows.append({'type': role, 'sessionId': self.native, 'uuid': identity, 'parentUuid': parent,
                         'cwd': str(self.target), 'message': {'role': role, 'content': text}})
            parent = identity
        transcript.write_text('\n'.join(json.dumps(row) for row in rows) + '\n')
        with patch('local_app.server.runtime_context', return_value={'configRoot': str(config)}):
            result = self.app.import_session_updates(self.sid)
        self.assertEqual(2, result['added'])
        self.assertTrue(all(message['workspaceDetached'] for message in self.item['messages']))
        self.item['state'] = 'done'
        child = prepare_fork(self.item, {'help': '--resume [value]\n--fork-session\n--session-id <uuid>\n'}, config)
        self.assertTrue(all(message['workspaceDetached'] for message in child['messages']))
        self.app.close()
        restored = self.open_app()
        self.assertTrue(all(message['workspaceDetached'] for message in restored.get(self.sid)['messages']))

    def test_first_real_protocol_request_after_trust_uses_new_cwd_same_native_id_once(self):
        self.missing(); self.recover()
        with self.assertRaises(ValueError): self.app.send(self.sid, 'continue', [])
        self.assertFalse((self.target / 'recovery-wire.jsonl').exists())
        self.app.trust_workspace(self.sid)
        self.app.send(self.sid, 'continue in selected folder', [])
        self.wait(lambda: self.item['state'] in {'done', 'error'})
        self.assertEqual('done', self.item['state'], self.item.get('_displayError'))
        self.assertEqual(self.native, self.item['sessionId'])
        self.assertTrue(self.item['bridge']._workspace_confirmed)
        frames = [json.loads(line) for line in (self.target / 'recovery-wire.jsonl').read_text().splitlines()]
        self.assertEqual(1, sum(row['type'] == 'user' for row in frames))
        self.assertFalse((self.root / 'moved-original/recovery-wire.jsonl').exists())
        self.assertNotIn('bypassPermissions', json.dumps(frames))
        self.assertNotIn('workspaceDetached', self.item['messages'][-1])

    def test_authenticated_http_status_recovery_and_missing_error(self):
        self.missing()
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        def request(route, data=None, auth=True):
            headers = {'Content-Type': 'application/json'}
            if auth: headers['Authorization'] = 'Bearer ' + self.app.token
            req = Request(server.origin + route, data=None if data is None else json.dumps(data).encode(), headers=headers)
            try: result = urlopen(req, timeout=5)
            except HTTPError as error: result = error
            with result: return result.status, json.load(result)
        try:
            for asset, content_type in (('workspace-recovery.js', 'text/javascript'),
                                        ('workspace-recovery.css', 'text/css')):
                req = Request(server.origin + '/' + asset, headers={'Authorization': 'Bearer ' + self.app.token})
                with urlopen(req, timeout=5) as response:
                    self.assertEqual(200, response.status)
                    self.assertIn(content_type, response.headers['Content-Type'])
                    self.assertGreater(len(response.read()), 100)
            route = '/api/session/workspace-status?id=' + self.sid
            self.assertEqual(403, request(route, auth=False)[0])
            self.assertEqual('missing', request(route)[1]['status'])
            payload = {'id': self.sid, 'expectedWorkspace': str(self.old), 'action': 'connect', 'workspace': str(self.target)}
            self.assertEqual(403, request('/api/session/workspace-recover', payload, auth=False)[0])
            self.assertEqual(400, request('/api/session/workspace-recover', dict(payload, trusted=True))[0])
            code, result = request('/api/session/workspace-recover', payload)
            self.assertEqual(200, code, result)
            self.assertFalse(result['session']['trusted'])
        finally:
            server.shutdown(); server.server_close(); thread.join(2)


if __name__ == '__main__':
    unittest.main()
