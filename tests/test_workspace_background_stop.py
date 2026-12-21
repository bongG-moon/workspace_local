"""Only the selected native task may receive a stop control."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from local_app.bridge import ClaudeSession
from local_app.server import LocalApp, Handler


class BackgroundStopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = LocalApp(self.root / 'state', command=['not-started'], managed_workspace_root=self.root / 'managed')
        self.addCleanup(self.app.close)
        self.handler = SimpleNamespace(server=SimpleNamespace(app=self.app), reply=lambda value: value)
        self.sent = []
        self.sid, self.bridge = self.connect('native-1')
        self.start(self.bridge, 'first')
        self.start(self.bridge, 'second')

    def connect(self, session, version='2.1.353'):
        sid = self.app.create(str(self.root), True)['id']
        def emit(kind, data):
            if kind == 'background_tasks':
                self.app.emit(sid, kind, data, _bridge=bridge)
        bridge = ClaudeSession(['not-started'], {}, self.root, emit)
        bridge._initialized = True
        self.app.get(sid).update(bridge=bridge, state='approval', sessionId=session,
                                 requests=[{'id': 'leave-pending'}], lastRunId='new-foreground')
        bridge.handle({'type': 'system', 'subtype': 'init', 'session_id': session, 'claude_code_version': version})
        return sid, bridge

    @staticmethod
    def start(bridge, task, run='native-run-1', kind='local_bash'):
        bridge.handle({'type': 'system', 'subtype': 'task_started', 'task_id': task, 'run_id': run,
                       'session_id': bridge.session_id, 'task_type': kind, 'is_backgrounded': True})

    def rows(self, sid=None):
        return self.app._background_public(self.app.get(sid or self.sid))['backgroundTasks']

    def payload(self, index=0):
        row = self.rows()[index]
        return dict(id=self.sid, connectionGeneration=row['connectionGeneration'],
                    taskId=row['taskId'], stopToken=row['stopToken'])

    def post(self, data):
        return Handler.dispatch_post(self.handler, '/api/session/background-stop', data)

    def ack(self, frame):
        self.sent.append(frame['request'])
        self.bridge.handle({'type': 'control_response', 'response': {
            'subtype': 'success', 'request_id': frame['request_id'], 'response': {}}})

    def test_ack_is_not_completion_and_only_one_of_three_tasks_stops(self):
        sid, other = self.connect('native-2', '2.1.306')
        self.start(other, 'first')
        self.assertIn('stopToken', self.rows(sid)[0])
        payload = self.payload()
        with patch.object(self.bridge, '_write', self.ack), patch.object(other, '_write') as other_write:
            first = self.post(payload)['backgroundTasks'][0]
            self.assertEqual(('running', 'pending'), (first['state'], first['stopStatus']))
            self.assertNotIn('stopToken', first)
            with self.assertRaises(ValueError):
                self.post(payload)
            self.bridge.handle({'type': 'system', 'subtype': 'task_updated', 'task_id': 'first',
                                'patch': {'status': 'killed'}})
            self.bridge.handle({'type': 'system', 'subtype': 'task_notification', 'task_id': 'first',
                                'status': 'stopped'})
            other_write.assert_not_called()
        self.assertEqual([{'subtype': 'stop_task', 'task_id': 'first'}], self.sent)
        first, second = self.rows()
        self.assertEqual('cancelled', first['state'])
        self.assertFalse(first['completionReceipt']['seen'])
        self.assertNotIn('stopStatus', first)
        self.assertEqual('running', second['state'])
        self.assertEqual('running', self.rows(sid)[0]['state'])
        self.assertFalse(self.bridge.closed or self.bridge.stopping or other.closed)
        item = self.app.get(self.sid)
        self.assertEqual(('approval', 'leave-pending', 'new-foreground'),
                         (item['state'], item['requests'][0]['id'], item['lastRunId']))

    def test_terminal_result_before_ack_wins(self):
        def finished(frame):
            self.bridge.handle({'type': 'system', 'subtype': 'task_notification',
                                'task_id': 'first', 'status': 'completed'})
            self.ack(frame)
        with patch.object(self.bridge, '_write', finished):
            row = self.post(self.payload())['backgroundTasks'][0]
        self.assertEqual('completed', row['state'])
        self.assertFalse(row['completionReceipt']['seen'])
        self.assertNotIn('stopStatus', row)

    def test_stale_session_generation_instance_or_invalid_request_never_writes(self):
        payload = self.payload()
        with patch.object(self.bridge, '_write') as write:
            for patch_value in [dict(taskId='second'), dict(connectionGeneration='other'), dict(id='invalid'),
                                dict(stopToken='0' * 64), dict(taskId=[]), dict(mode='kill')]:
                with self.subTest(patch_value=patch_value), self.assertRaises(ValueError):
                    self.post(payload | patch_value)
            self.start(self.bridge, 'first', run='native-run-2')
            with self.assertRaises(ValueError):
                self.post(payload)
            self.bridge.session_id = 'changed'
            self.assertNotIn('stopToken', self.rows()[0])
            with self.assertRaises(ValueError):
                self.post(payload)
            write.assert_not_called()

    def test_unknown_version_task_type_or_untrusted_session_is_view_only(self):
        self.start(self.bridge, 'delegated', kind='local_agent')
        self.assertNotIn('stopToken', self.rows()[2])
        self.app.get(self.sid)['trusted'] = False
        self.assertNotIn('stopToken', self.rows()[0])
        for version, eligible in [('2.1.305', False), ('2.1.348', True), ('2.1.360', True),
                                  ('2.2.0', False), ('unknown', False)]:
            with self.subTest(version=version):
                sid, bridge = self.connect('native-' + version, version)
                self.start(bridge, 'only-task')
                self.assertEqual(eligible, 'stopToken' in self.rows(sid)[0])

    def test_success_without_completion_becomes_unconfirmed_until_native_event(self):
        with patch('local_app.bridge.threading.Timer') as timer, patch.object(self.bridge, '_write', self.ack):
            row = self.post(self.payload())['backgroundTasks'][0]
            self.assertEqual('pending', row['stopStatus'])
            timer.return_value.start.assert_called_once()
            timeout = timer.call_args.args[1]
            args = timer.call_args.kwargs['args']
            timeout(*args)
            self.assertEqual('unconfirmed', self.rows()[0]['stopStatus'])
            self.assertNotIn('stopToken', self.rows()[0])
            self.bridge.handle({'type': 'system', 'subtype': 'task_notification',
                                'task_id': 'first', 'status': 'completed'})
            timeout(*args)
            self.assertEqual('completed', self.rows()[0]['state'])
            self.assertNotIn('stopStatus', self.rows()[0])
            self.assertEqual(len(self.sent), 1)

    def test_timeout_retains_live_state_without_retry_or_interrupt(self):
        with patch('local_app.bridge.CONTROL_TIMEOUT', 0), patch.object(self.bridge, '_write') as write:
            row = self.post(self.payload())['backgroundTasks'][0]
            self.assertEqual(('running', 'unconfirmed'), (row['state'], row['stopStatus']))
            self.assertNotIn('stopToken', row)
            self.assertEqual(1, write.call_count)
            self.assertEqual({'subtype': 'stop_task', 'task_id': 'first'}, write.call_args.args[0]['request'])
            self.assertFalse(self.bridge._control_waiters)
            self.assertFalse(self.bridge.closed or self.bridge.stopping)
