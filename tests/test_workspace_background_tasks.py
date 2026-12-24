"""Late task evidence must never complete or relabel a new foreground request."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from local_app.bridge import ClaudeSession
from local_app.server import LocalApp


class BackgroundTaskIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.app = LocalApp(root / 'state', command=['not-started'], managed_workspace_root=root / 'managed')
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(root), True)['id']
        self.item = self.app.get(self.sid)
        self.bridge = SimpleNamespace(closed=False, cleanup_complete=True, close=lambda: True)
        self.item.update(bridge=self.bridge, state='running', lastRunId='run-new',
            messages=[{'role':'user', 'text':'old', 'runId':'run-old'}, {'role':'user','text':'new','runId':'run-new'}])

    def send(self, revision=1, state='running', generation='connection-one', bridge=None):
        self.app.emit(self.sid, 'background_tasks', {'revision':revision, 'connectionGeneration':generation,
            'tasks':[{'taskId':'task-one', 'runId':'run-old', 'state':state, 'type':'local_bash',
                      'description':'문서 처리', 'startedAt':1.0, 'updatedAt':float(revision)}]},
            _bridge=self.bridge if bridge is None else bridge)

    def test_parallel_delegation_keeps_latest_snapshot_without_background_receipts(self):
        for revision in range(1, 12):
            self.app.emit(self.sid, 'background_tasks', {'revision': revision, 'connectionGeneration':'connection-one',
                'tasks':[], 'agents':[{'toolUseId':'agent-1', 'runId':'run-new', 'type':'local_agent',
                    'mode':'foreground', 'description':'출하 대조', 'state':'completed' if revision==11 else 'running',
                    'startedAt':1, 'updatedAt':revision, 'activities':[{'at':revision, 'label':'자료 읽기'}]}]},
                _bridge=self.bridge)
        for row in (self.app.public(self.item), self.app.bootstrap()['sessions'][0], self.app.attention()['sessions'][0]):
            self.assertEqual('completed', row['agentTasks'][0]['state'])
            self.assertEqual(11, row['agentTasks'][0]['activities'][0]['at'])
            self.assertEqual([], row['backgroundTasks'])
            self.assertFalse(any(row['backgroundUnread'].values()))
        self.assertEqual('running', self.item['state'])
        self.assertEqual(1, sum(event['type']=='background_tasks' for event in self.item['events']))
        self.app.save(self.sid)
        self.item['bridge'] = None
        self.app.history.compact(self.item)
        self.app.history.hydrate(self.item)
        self.assertEqual('completed', self.item['backgroundTaskState']['agents'][0]['state'])

    def test_completion_does_not_complete_new_request_and_is_public_everywhere(self):
        self.send()
        self.send(2, 'completed')
        self.assertEqual('running', self.item['state'])
        self.assertEqual('run-new', self.item['lastRunId'])
        for row in (self.app.public(self.item), self.app.bootstrap()['sessions'][0], self.app.attention()['sessions'][0]):
            self.assertEqual('completed', row['backgroundTasks'][0]['state'])
            self.assertEqual('run-old', row['backgroundTasks'][0]['runId'])
        self.app.emit(self.sid, 'background_result', {'runId':'run-old'}, _bridge=self.bridge)
        self.assertEqual('running', self.item['state'])
        seq = self.item['seq']
        self.send(2, 'running')
        self.assertEqual(seq, self.item['seq'])

    def test_late_old_connection_is_ignored_and_disconnect_is_unknown(self):
        self.send()
        self.send(2, 'completed', bridge=object())
        self.assertEqual('running', self.app.public(self.item)['backgroundTasks'][0]['state'])
        self.bridge.closed = True
        self.assertEqual('unknown', self.app.public(self.item)['backgroundTasks'][0]['state'])

    def test_background_reply_retains_origin_and_does_not_change_foreground(self):
        self.app.emit(self.sid, 'background_assistant', {'runId':'run-old', 'text':'처리 완료'}, _bridge=self.bridge)
        message = self.item['messages'][-1]
        self.assertEqual('run-old', message['runId'])
        self.assertTrue(message['backgroundReply'])
        self.assertEqual('running', self.item['state'])
        self.app.emit(self.sid, 'background_assistant', {'text':'연관 확인 불가'}, _bridge=self.bridge)
        self.assertIsNone(self.item['messages'][-1]['runId'])

    def test_saved_live_evidence_restores_as_unknown(self):
        self.send()
        self.app.save(self.sid)
        self.item['bridge'] = None
        self.app.history.compact(self.item)
        self.app.history.hydrate(self.item)
        self.assertEqual('unknown', self.item['backgroundTaskState']['tasks'][0]['state'])

    def test_reconnect_keeps_old_card_without_claiming_live_activity(self):
        self.send()
        self.send(1, generation='connection-two')
        tasks = self.app.public(self.item)['backgroundTasks']
        self.assertEqual(2, len(tasks))
        self.assertEqual(['running', 'unknown'], [row['state'] for row in tasks])
        self.assertEqual(['connection-two','connection-one'], [row['connectionGeneration'] for row in tasks])

    def idle_native_bridge(self):
        bridge = ClaudeSession(['not-started'], {}, Path(self.item['workspace']), lambda *_: None)
        self.addCleanup(bridge.close)
        self.item.update(bridge=bridge, state='done')
        return bridge

    @staticmethod
    def start_background(bridge):
        bridge._background_tasks.handle({'type':'system', 'subtype':'task_started',
            'task_id':'live-task', 'task_type':'local_bash', 'run_id':'native-one'}, run_id='run-old')

    def test_hide_waits_for_background_completion_without_closing_live_connection(self):
        bridge = self.idle_native_bridge()
        self.start_background(bridge)
        with patch.object(bridge, 'close', wraps=bridge.close) as close:
            with self.assertRaises(ValueError):
                self.app.hide_session(self.sid, confirmed=True)
            close.assert_not_called()
            self.assertFalse(bridge.closed)
            self.assertFalse(self.app.session_visibility.contains(self.sid))
            self.assertNotIn('_removingFromList', self.item)

            bridge._background_tasks.handle({'type':'system', 'subtype':'task_notification',
                'task_id':'live-task', 'run_id':'native-one', 'status':'completed'})
            self.assertFalse(bridge.has_background_tasks)
            self.assertTrue(self.app.hide_session(self.sid, confirmed=True)['ok'])
            close.assert_called_once()

    def test_hide_preserves_connection_while_automatic_background_reply_is_pending(self):
        bridge = self.idle_native_bridge()
        bridge._native_reply_background = True
        with patch.object(bridge, 'close', wraps=bridge.close) as close:
            with self.assertRaises(ValueError):
                self.app.hide_session(self.sid, confirmed=True)
            close.assert_not_called()
        self.assertFalse(self.app.session_visibility.contains(self.sid))
        self.assertNotIn('_removingFromList', self.item)

    def test_background_receipt_after_reservation_prevents_close(self):
        bridge = self.idle_native_bridge()
        original_lock, case = self.app.lock, self

        class ReceiptAfterReservation:
            delivered = False

            def __getattr__(self, name):
                return getattr(original_lock, name)

            def __enter__(self):
                return original_lock.__enter__()

            def __exit__(self, *args):
                result = original_lock.__exit__(*args)
                if not self.delivered and case.item.get('_removingFromList'):
                    self.delivered = True
                    case.start_background(bridge)
                return result

        with patch.object(self.app, 'lock', ReceiptAfterReservation()), \
                patch.object(bridge, 'close', wraps=bridge.close) as close:
            with self.assertRaisesRegex(ValueError, '백그라운드 작업'):
                self.app.hide_session(self.sid, confirmed=True)
            close.assert_not_called()
        self.assertTrue(bridge.has_background_tasks)
        self.assertFalse(bridge.closed)
        self.assertFalse(self.app.session_visibility.contains(self.sid))
        self.assertNotIn('_removingFromList', self.item)


if __name__ == '__main__':
    unittest.main()
