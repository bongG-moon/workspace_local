"""Background read receipts belong to exact task instances, never inbox presence."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_app.background_tasks import completion_unread, normalize_snapshot, normalize_unread_counts
from local_app.history import HistoryStore
from local_app.server import LocalApp, Server


class BackgroundReadReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = LocalApp(self.root / 'state', command=['not-started'], managed_workspace_root=self.root / 'managed')
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(self.root), True)['id']
        self.item = self.app.get(self.sid)
        self.bridge = SimpleNamespace(closed=False, cleanup_complete=True, close=lambda: True)
        self.item.update(bridge=self.bridge, state='running', lastRunId='new-request')
        self.app.desktop.configure({'enabled': False})

    @staticmethod
    def task(task_id='task-one', state='running', *, native='native-one', start=1., receipt=None):
        value = {'taskId': task_id, 'runId': 'original-request', 'nativeRunId': native,
                 'state': state, 'type': 'local_bash', 'startedAt': start, 'updatedAt': start + 1,
                 'description': 'PRIVATE DESCRIPTION: long background operation'}
        if receipt is not None:
            value['completionReceipt'] = receipt
        return value

    def emit(self, tasks, revision, generation='connection-one', **kwargs):
        self.app.emit(self.sid, 'background_tasks', {
            'connectionGeneration': generation, 'revision': revision, 'tasks': tasks
        }, _bridge=kwargs.get('bridge', self.bridge))

    def finish(self, task_id='task-one', state='completed', *, revision=1, **kwargs):
        self.emit([self.task(task_id, **kwargs)], revision)
        self.emit([self.task(task_id, state, **kwargs)], revision + 1)
        return self.receipt()

    def receipt(self, index=0):
        return deepcopy(self.item['backgroundTaskState']['tasks'][index]['completionReceipt'])

    def read(self, *ids):
        return self.app.read_background_results(self.sid, list(ids))

    def test_live_completion_receipt_is_public_even_when_notifications_disabled(self):
        receipt = self.finish()
        self.assertRegex(receipt['id'], r'^[0-9a-f]{64}$')
        self.assertFalse(receipt['seen'])
        for item in (self.app.public(self.item), self.item['events'][-1]['data'],
                     self.app.bootstrap()['sessions'][0], self.app.attention()['sessions'][0]):
            self.assertEqual(receipt, item['backgroundTasks'][0]['completionReceipt'])
        self.assertEqual('disabled', self.app.desktop.snapshot()['inbox'][0]['delivery'])
        self.assertEqual(('running', 'new-request'), (self.item['state'], self.item['lastRunId']))

    def test_error_cancelled_and_unknown_have_unambiguous_receipts(self):
        running = [self.task(state, native='native-' + state) for state in ('completed', 'error', 'cancelled', 'unknown')]
        self.emit(running, 1)
        self.emit([{**row, 'state': row['taskId']} for row in running], 2)
        tasks = self.item['backgroundTaskState']['tasks']
        self.assertEqual([True, True, True, False], ['completionReceipt' in row for row in tasks])
        self.assertEqual(3, len({row['completionReceipt']['id'] for row in tasks[:3]}))

    def test_initial_terminal_or_reconnect_snapshot_never_invents_unread(self):
        self.emit([self.task(state='completed')], 1)
        self.assertNotIn('completionReceipt', self.item['backgroundTaskState']['tasks'][0])
        self.emit([self.task()], 1, generation='connection-two')
        self.emit([self.task(state='completed')], 1, generation='connection-three')
        self.assertTrue(all('completionReceipt' not in row for row in self.item['backgroundTaskState']['tasks']))

    def test_incoming_native_receipt_cannot_inject_read_state(self):
        forged = {'id': 'a' * 64, 'seen': True}
        self.emit([self.task(receipt=forged)], 1)
        self.assertNotIn('completionReceipt', self.item['backgroundTaskState']['tasks'][0])
        self.emit([self.task(state='completed', receipt=forged)], 2)
        current = self.receipt()
        self.assertFalse(current['seen'])
        self.assertNotEqual(forged['id'], current['id'])
        self.emit([self.task(state='completed', receipt=forged)], 3)
        self.assertEqual(current, self.receipt())

    def test_ack_only_marks_exact_cards_and_does_not_change_foreground_or_inbox(self):
        self.item['resultReceipt'] = {'runId': 'foreground-old', 'revision': 3, 'seenRevision': 2}
        running = [self.task('one'), self.task('two')]
        self.emit(running, 1)
        self.emit([{**row, 'state': 'completed'} for row in running], 2)
        first, second = self.receipt(0), self.receipt(1)
        previous = (deepcopy(self.item['resultReceipt']), self.item['lastActivityAt'],
                    deepcopy(self.app.desktop.snapshot()), self.item['_backgroundSourceRevision'])
        revision = self.item['backgroundTaskState']['revision']
        response = self.read(first['id'])
        self.assertEqual({'id': first['id'], 'seen': True}, self.receipt(0))
        self.assertEqual(second, self.receipt(1))
        self.assertEqual(revision + 1, response['backgroundTasksRevision'])
        self.assertEqual(previous, (self.item['resultReceipt'], self.item['lastActivityAt'],
                                   self.app.desktop.snapshot(), self.item['_backgroundSourceRevision']))
        self.assertEqual(('running', 'new-request'), (self.item['state'], self.item['lastRunId']))
        with patch.object(self.app, 'save') as save:
            self.read(first['id'])
        save.assert_not_called()

    def test_new_native_snapshot_preserves_ack_and_advances_public_revision(self):
        current = self.finish()
        read = self.read(current['id'])
        self.emit([self.task(state='completed')], 3)
        self.assertEqual({'id': current['id'], 'seen': True}, self.receipt())
        self.assertGreater(self.item['backgroundTaskState']['revision'], read['backgroundTasksRevision'])
        self.emit([self.task(state='completed')], 2)
        self.assertTrue(self.receipt()['seen'])

    def test_late_ack_does_not_clear_another_newly_completed_task(self):
        first = self.finish()
        rows = [self.task(state='completed'), self.task('second', native='native-two')]
        self.emit(rows, 3)
        self.emit([rows[0], {**rows[1], 'state': 'error'}], 4)
        second = self.receipt(1)
        self.read(first['id'])
        self.assertTrue(self.receipt(0)['seen'])
        self.assertEqual(second, self.receipt(1))

    def test_reused_native_task_id_rejects_old_ack_without_reading_new_instance(self):
        first = self.finish()
        second = self.finish(revision=3, native='native-two')
        self.assertNotEqual(first['id'], second['id'])
        with self.assertRaises(ValueError):
            self.read(first['id'])
        self.assertEqual(second, self.receipt())

    def test_all_invalid_batches_are_atomic(self):
        current = self.finish()
        before = deepcopy(self.item['backgroundTaskState'])
        for values in (None, [], [True], ['bad'], [current['id'].upper()], [current['id']] * 2,
                       [current['id'], 'f' * 64], [str(i).zfill(64) for i in range(81)]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.app.read_background_results(self.sid, values)
            self.assertEqual(before, self.item['backgroundTaskState'])

    def test_another_session_cannot_acknowledge_this_task(self):
        current = self.finish()
        other = self.app.create(str(self.root), True)['id']
        with self.assertRaises(ValueError):
            self.app.read_background_results(other, [current['id']])
        self.assertEqual(current, self.receipt())

    def test_restart_bootstrap_and_attention_keep_unread_before_loading_transcript(self):
        rows = [self.task('one'), self.task('two')]
        self.emit(rows, 1)
        self.emit([{**row, 'state': 'completed'} for row in rows], 2)
        first, second = self.receipt(0), self.receipt(1)
        self.read(first['id'])
        restored = LocalApp(self.app.state, command=['not-started'], managed_workspace_root=self.root / 'managed')
        self.addCleanup(restored.close)
        self.assertTrue(restored.sessions[self.sid]['_historyUnloaded'])
        with patch('local_app.history.read', side_effect=AssertionError('sidebar read a transcript')):
            for value in (restored.bootstrap(), restored.attention()):
                session = next(row for row in value['sessions'] if row['id'] == self.sid)
                self.assertTrue(session['backgroundTasksMetadataOnly'])
                self.assertEqual([], session['backgroundTasks'])
                self.assertEqual({'completed': 1, 'error': 0, 'cancelled': 0}, session['backgroundUnread'])
        # A shutdown/full-index rewrite while the body is still unloaded must
        # preserve counts instead of treating the absent body as zero unread.
        restored.save()
        index = json.loads((self.app.state / 'history-index.json').read_text('utf-8'))
        self.assertEqual(1, next(row for row in index['sessions'] if row['id'] == self.sid)['backgroundUnread']['completed'])
        loaded = restored.get(self.sid)
        self.assertEqual(second, loaded['backgroundTaskState']['tasks'][1]['completionReceipt'])
        self.assertFalse(restored.public(loaded)['backgroundTasksMetadataOnly'])
        restored.history.compact(loaded)
        restored.history.hydrate(loaded)
        self.assertEqual([True, False], [row['completionReceipt']['seen'] for row in loaded['backgroundTaskState']['tasks']])

    def test_index_contains_only_fixed_size_counts_without_task_ids_or_descriptions(self):
        running = [self.task('done'), self.task('live', native='native-live')]
        self.emit(running, 1)
        self.emit([{**running[0], 'state': 'completed'}, running[1]], 2)
        index = json.loads((self.app.state / 'history-index.json').read_text('utf-8'))
        entry = next(row for row in index['sessions'] if row['id'] == self.sid)
        self.assertEqual({'completed': 1, 'error': 0, 'cancelled': 0}, entry['backgroundUnread'])
        self.assertNotIn('backgroundTaskState', entry)
        self.assertNotIn('PRIVATE DESCRIPTION', json.dumps(entry))
        self.assertNotIn(self.receipt()['id'], json.dumps(entry))
        stored = next(row for row in HistoryStore(self.app.state).load() if row['id'] == self.sid)
        self.assertIn('PRIVATE DESCRIPTION', stored['backgroundTaskState']['tasks'][0]['description'])

    def test_long_ids_and_maximum_task_count_do_not_expand_index_metadata(self):
        tasks = [{**self.task(str(i).zfill(160), 'completed', native='n' * 160),
                  'connectionGeneration': 'g' * 160, 'runId': 'r' * 64,
                  'completionReceipt': {'id': str(i).zfill(64), 'seen': False}} for i in range(80)]
        counts = completion_unread({'tasks': tasks})
        self.assertEqual({'completed': 80, 'error': 0, 'cancelled': 0}, counts)
        metadata = json.dumps({'backgroundUnread': counts}, ensure_ascii=False).encode('utf-8')
        self.assertLess(len(metadata), 100)
        self.assertLess(len(metadata) * 10500, 1024 * 1024)
        for invalid in ({'completed': True, 'error': 0, 'cancelled': 0},
                        {'completed': 81, 'error': 0, 'cancelled': 0},
                        {'completed': 80, 'error': 1, 'cancelled': 0}, []):
            self.assertEqual({'completed': 0, 'error': 0, 'cancelled': 0}, normalize_unread_counts(invalid))

    def test_failed_index_write_rolls_back_memory_and_already_written_body(self):
        current = self.finish()
        previous = deepcopy(self.item['backgroundTaskState'])
        old_index = (self.app.state / 'history-index.json').read_bytes()
        write = self.app.history._write

        def fail_index(path, value):
            if path.name == 'history-index.json':
                raise OSError('simulated index failure')
            return write(path, value)

        with patch.object(self.app.history, '_write', side_effect=fail_index):
            with self.assertRaises(OSError):
                self.read(current['id'])
        self.assertEqual(previous, self.item['backgroundTaskState'])
        self.assertEqual(old_index, (self.app.state / 'history-index.json').read_bytes())
        body = json.loads((self.app.state / 'history-sessions' / (self.sid + '.json')).read_text('utf-8'))
        self.assertEqual(current, body['backgroundTaskState']['tasks'][0]['completionReceipt'])

    def test_history_warning_prevents_ack_and_does_not_silently_mark_read(self):
        current = self.finish()
        self.app.history.warning = 'Read-only history'
        with self.assertRaises(ValueError):
            self.read(current['id'])
        self.assertEqual(current, self.receipt())
        self.app.history.warning = None

    def test_normalization_retains_only_valid_terminal_receipts(self):
        valid = self.finish()
        row = self.task(state='completed', receipt=valid)
        for invalid in ({'id': 'no', 'seen': False}, {'id': valid['id'], 'seen': 1},
                        {'id': [], 'seen': False}, None):
            result = normalize_snapshot({'tasks': [{**row, 'completionReceipt': invalid}]})
            self.assertNotIn('completionReceipt', result['tasks'][0])
        for state in ('running', 'unknown'):
            result = normalize_snapshot({'tasks': [{**row, 'state': state}]})
            self.assertNotIn('completionReceipt', result['tasks'][0])
        result = normalize_snapshot({'tasks': [row]}, disconnected=True)
        self.assertEqual(valid, result['tasks'][0]['completionReceipt'])

    def test_http_ack_requires_auth_exact_shape_and_does_not_invalidate_upgrade(self):
        current = self.finish()
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(data, auth=True):
            headers = {'Content-Type': 'application/json', 'Origin': server.origin}
            if auth:
                headers['Authorization'] = 'Bearer ' + self.app.token
            try:
                response = urlopen(Request(server.origin + '/api/session/background-read', headers=headers,
                    data=json.dumps(data).encode('utf-8')), timeout=5)
            except HTTPError as error:
                response = error
            with response:
                return response.status, json.load(response)

        try:
            payload = {'id': self.sid, 'receiptIds': [current['id']]}
            self.assertEqual(403, request(payload, auth=False)[0])
            for invalid in ({'id': self.sid}, {**payload, 'extra': True}, {**payload, 'receiptIds': ['f' * 64]}):
                self.assertEqual(400, request(invalid)[0])
            self.assertFalse(self.receipt()['seen'])
            with patch.object(self.app.upgrade, 'invalidate') as invalidate:
                code, response = request(payload)
            self.assertEqual(200, code, response)
            self.assertEqual(self.sid, response['id'])
            self.assertTrue(response['backgroundTasks'][0]['completionReceipt']['seen'])
            invalidate.assert_not_called()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == '__main__':
    unittest.main()
