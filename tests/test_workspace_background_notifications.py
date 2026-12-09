"""Native background completion reaches the existing inbox without completing a turn."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from local_app.background_tasks import BackgroundTaskRegistry
from local_app.desktop_notifications import DesktopNotifications
from local_app.server import LocalApp


class CardHost:
    notification_available = True

    def __init__(self):
        self.calls = []
        self.result = True

    def notify(self, **values):
        self.calls.append(values)
        return self.result


class BackgroundCompletionNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.app = LocalApp(root / 'state', command=['not-started'], managed_workspace_root=root / 'managed')
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(root), True)['id']
        self.other = self.app.create(str(root), True)['id']
        self.item = self.app.get(self.sid)
        self.bridge = SimpleNamespace(closed=False, cleanup_complete=True, busy=True,
                                      close=lambda: True, send=Mock())
        self.item.update(bridge=self.bridge, state='running', lastRunId='run-new',
                         messages=[{'role': 'user', 'text': '원래 요청', 'runId': 'run-old'},
                                   {'role': 'user', 'text': '새 요청', 'runId': 'run-new'}])
        self.host = self.app._desktop_window = CardHost()
        self.app.notifier = Mock(native_state={'supported': True, 'bound': True})
        self.app.notifier.is_foreground.return_value = False
        self.app._viewed_session = self.other
        self.app._viewed_until = float('inf')
        self.app.desktop.cooldown = 0
        self.app.desktop._automatic_retry = False
        self.opened = []
        self.app._open_window_callback = lambda: self.opened.append(self.app._navigation['sessionId'])

    @staticmethod
    def task(state='running', *, task_id='task-one', native='native-one', start=1., generation='connection-one'):
        row = {'taskId': task_id, 'runId': 'run-old', 'nativeRunId': native,
               'state': state, 'type': 'local_bash', 'description': '문서 처리',
               'startedAt': start, 'updatedAt': start + 1., 'connectionGeneration': generation}
        if state != 'running':
            row['finishedAt'] = start + 1.
        return row

    def emit(self, state='running', *, revision=1, generation='connection-one', bridge=None, tasks=None, **task_values):
        self.app.emit(self.sid, 'background_tasks', {
            'revision': revision, 'connectionGeneration': generation,
            'tasks': tasks if tasks is not None else [self.task(state, generation=generation, **task_values)]
        }, _bridge=self.bridge if bridge is None else bridge)

    def receipts(self):
        return self.app.desktop.snapshot()['inbox']

    def finish(self, state='completed', **values):
        self.emit(**values)
        self.emit(state, revision=2, **values)

    def test_native_completion_delivers_without_ui_poll_and_opens_originating_task(self):
        registry = BackgroundTaskRegistry(lambda value: self.app.emit(
            self.sid, 'background_tasks', value, _bridge=self.bridge), generation='connection-one')
        registry.handle({'type': 'system', 'subtype': 'task_started', 'task_id': 'task-one',
                         'task_type': 'local_bash', 'run_id': 'native-one'}, run_id='run-old')
        registry.handle({'type': 'system', 'subtype': 'task_notification', 'task_id': 'task-one',
                         'run_id': 'native-one', 'status': 'completed'}, run_id='run-new')
        self.assertEqual(1, len(self.host.calls))
        receipt = self.receipts()[0]
        self.assertEqual((self.sid, 'completed', 'completed', 'requested'),
                         (receipt['sessionId'], receipt['kind'], receipt['backgroundState'], receipt['delivery']))
        self.assertIn('백그라운드', self.host.calls[0]['message'])
        self.assertTrue(self.host.calls[0]['on_click']())
        self.assertEqual([self.sid], self.opened)
        self.assertTrue(self.receipts()[0]['read'])

    def test_completion_preserves_newer_request_result_receipt_and_queued_work(self):
        self.item['resultReceipt'] = {'runId': 'run-old', 'revision': 2, 'seenRevision': 1}
        self.app.dispatch.action(self.sid, {'action': 'enqueue', 'text': '다음 요청', 'attachments': []})
        before_queue = deepcopy(self.app.dispatch.queue.snapshot(self.sid))
        before_receipt = deepcopy(self.item['resultReceipt'])
        self.finish()
        self.app.dispatch.pump()
        self.assertEqual(('running', 'run-new'), (self.item['state'], self.item['lastRunId']))
        self.assertEqual(before_receipt, self.item['resultReceipt'])
        self.assertEqual(before_queue, self.app.dispatch.queue.snapshot(self.sid))
        self.bridge.send.assert_not_called()
        self.assertEqual(1, len(self.host.calls))

    def test_duplicate_snapshots_and_automatic_followup_do_not_repeat_notice(self):
        self.finish()
        self.emit('completed', revision=2)
        self.emit('completed', revision=3)
        self.app.emit(self.sid, 'background_assistant', {'runId': 'run-old', 'text': '백그라운드 결과'},
                      _bridge=self.bridge)
        self.app.emit(self.sid, 'background_result', {'runId': 'run-old'}, _bridge=self.bridge)
        self.assertEqual((1, 1), (len(self.host.calls), len(self.receipts())))
        self.assertEqual('run-old', self.item['messages'][-1]['runId'])
        self.assertEqual('running', self.item['state'])

    def test_unknown_is_silent_but_explicit_terminal_after_unknown_notifies(self):
        self.emit()
        self.emit('unknown', revision=2)
        self.assertEqual([], self.receipts())
        self.emit('completed', revision=3)
        self.assertEqual(1, len(self.host.calls))

    def test_initial_terminal_snapshot_is_not_replayed(self):
        self.emit('completed')
        self.emit('completed', revision=2)
        self.assertEqual([], self.receipts())

    def test_reconnect_does_not_turn_archived_activity_into_a_completion(self):
        self.emit()
        self.emit('completed', generation='connection-two')
        self.assertEqual([], self.receipts())
        self.emit(revision=2, generation='connection-two', task_id='task-two', start=10.)
        self.emit('completed', revision=3, generation='connection-two', task_id='task-two', start=10.)
        self.assertEqual(1, len(self.host.calls))
        archived = self.app.public(self.item)['backgroundTasks'][-1]
        self.assertEqual(('connection-one', 'unknown'), (archived['connectionGeneration'], archived['state']))

    def test_retired_child_and_stale_revision_cannot_publish(self):
        self.emit()
        self.emit('completed', revision=2, bridge=object())
        self.emit('completed', revision=1)
        self.assertEqual([], self.receipts())
        self.emit('completed', revision=2)
        self.assertEqual(1, len(self.host.calls))

    def test_same_task_id_in_new_native_instance_gets_its_own_notice(self):
        self.finish()
        # Equal clock samples are possible; the native instance still differs.
        self.emit(revision=3, native='native-two')
        self.emit('completed', revision=4, native='native-two')
        self.assertEqual(2, len(self.host.calls))
        self.assertNotEqual(self.host.calls[0]['notification_id'], self.host.calls[1]['notification_id'])

    def test_native_id_enrichment_does_not_lose_completion(self):
        self.emit(native=None)
        self.emit('completed', revision=2, native='native-one')
        self.assertEqual(1, len(self.host.calls))

    def test_unmatched_native_instance_is_not_mistaken_for_observed_running_task(self):
        self.emit()
        self.emit('completed', revision=2, native='native-other')
        self.assertEqual([], self.receipts())

    def test_closed_connection_cannot_announce_late_completion(self):
        self.emit()
        self.bridge.closed = True
        self.emit('completed', revision=2)
        self.assertEqual([], self.receipts())

    def test_unowned_snapshot_cannot_announce_completion(self):
        self.emit()
        self.app.emit(self.sid, 'background_tasks', {
            'revision': 2, 'connectionGeneration': 'connection-one',
            'tasks': [self.task('completed')]})
        self.assertEqual([], self.receipts())

    def test_distinct_tasks_in_one_snapshot_are_not_deduplicated_together(self):
        running = [self.task(task_id='one'), self.task(task_id='two')]
        self.emit(tasks=running)
        self.emit(revision=2, tasks=[{**row, 'state': 'completed', 'finishedAt': 2.} for row in running])
        self.assertEqual(2, len(self.host.calls))
        self.assertEqual(2, len({row['id'] for row in self.receipts()}))

    def test_completion_preference_off_keeps_inbox_but_sends_no_card(self):
        self.app.desktop.configure({'completed': False})
        self.finish()
        self.assertEqual([], self.host.calls)
        self.assertEqual('disabled', self.receipts()[0]['delivery'])

    def test_master_preference_off_keeps_inbox_but_sends_no_card(self):
        self.app.desktop.configure({'enabled': False})
        self.finish()
        self.assertEqual([], self.host.calls)
        self.assertEqual('disabled', self.receipts()[0]['delivery'])

    def test_viewing_origin_suppresses_popup_but_another_task_does_not(self):
        self.app.notifier.is_foreground.return_value = True
        self.app._viewed_session = self.sid
        self.finish()
        self.assertEqual([], self.host.calls)
        self.assertEqual('foreground', self.receipts()[0]['delivery'])
        self.app._viewed_session = self.other
        self.emit(revision=3, task_id='second')
        self.emit('completed', revision=4, task_id='second')
        self.assertEqual(1, len(self.host.calls))

    def test_error_and_cancelled_are_distinct_from_success_and_respect_error_preference(self):
        for index, state in enumerate(('error', 'cancelled')):
            self.emit(revision=2 * index + 1, task_id=state)
            self.emit(state, revision=2 * index + 2, task_id=state)
        self.assertEqual(2, len(self.host.calls))
        self.assertEqual({'error', 'cancelled'}, {row['backgroundState'] for row in self.receipts()})
        self.assertEqual({'error'}, {row['kind'] for row in self.receipts()})
        self.app.desktop.configure({'errors': False})
        self.emit(revision=5, task_id='third')
        self.emit('error', revision=6, task_id='third')
        self.assertEqual(2, len(self.host.calls))
        self.assertEqual('disabled', self.receipts()[0]['delivery'])

    def test_persisted_receipt_load_is_not_a_new_notification(self):
        self.finish()
        deliveries = []
        restored = DesktopNotifications(self.app.state, notify=lambda *args: deliveries.append(args))
        self.addCleanup(restored.close)
        restored.flush_pending()
        self.assertIsNone(restored.warning)
        self.assertEqual('completed', restored.snapshot()['inbox'][0]['backgroundState'])
        self.assertEqual([], deliveries)

    def test_busy_card_is_delivered_by_existing_retry_without_repeating_transition(self):
        self.host.result = 'busy'
        self.finish()
        self.assertEqual('queued', self.receipts()[0]['delivery'])
        self.emit('completed', revision=3)
        self.assertEqual(1, len(self.host.calls))
        self.host.result = True
        self.app.desktop.flush_pending()
        self.assertEqual(2, len(self.host.calls))
        self.assertEqual('requested', self.receipts()[0]['delivery'])
        self.assertEqual(self.host.calls[0]['notification_id'], self.host.calls[1]['notification_id'])


if __name__ == '__main__':
    unittest.main()
