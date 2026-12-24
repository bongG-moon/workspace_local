"""Commands must pass the active task's checks before replacing useful work."""
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from local_app.server import LocalApp


class DispatchSlashGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        work = root / 'work'
        work.mkdir()
        self.app = LocalApp(root / 'state', command=['not-started'], managed_workspace_root=root / 'managed')
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(work), True)['id']
        self.dispatch = self.app.dispatch
        self.item = self.app.get(self.sid)
        self.bridge = SimpleNamespace(closed=False, process=SimpleNamespace(poll=lambda: None),
                                      interrupt=Mock(), close=lambda: True)
        self.item.update(bridge=self.bridge, sessionId='fixture-session',
                         connection={'reported': {'commands': True}, 'slashCommands': ['usage', 'daily']})

    def action(self, action, **fields):
        return self.dispatch.action(self.sid, {'action': action, **fields})

    def start_turn(self):
        row = self.action('enqueue', text='original work')['queue'][0]
        self.dispatch.queue.claim(self.sid, self.item, self.dispatch.context(self.item))
        self.dispatch.queue.dispatched(row['id'], 'original-run')
        self.item.update(state='running', lastRunId='original-run')

    def reload_commands(self, *names):
        self.app.emit(self.sid, 'commands_changed', {
            'sessionId': self.item['sessionId'], 'slashCommands': list(names)})

    def test_rejected_steer_and_edits_leave_active_and_saved_work_unchanged(self):
        self.start_turn()
        saved = self.action('enqueue', text='later')['queue'][-1]
        timing = {'kind': 'once', 'runAt': time.time() + 3600}
        scheduled = self.action('schedule', text='tomorrow', schedule=timing)['schedules'][0]
        before = self.dispatch.snapshot(self.sid)
        for action, fields in [('steer', {}), ('enqueue', {}), ('update', {'requestId': saved['id']}),
                               ('schedule', {'schedule': timing}),
                               ('schedule_update', {'schedule': timing, 'requestId': scheduled['id']})]:
            with self.subTest(action=action):
                with self.assertRaisesRegex(ValueError, '명령'):
                    self.action(action, text='  /missing arg', **fields)
                self.assertEqual(before, self.dispatch.snapshot(self.sid))
        self.bridge.interrupt.assert_not_called()
        self.assertEqual('running', self.item['state'])

    def test_excluded_command_cannot_queue_offline_or_interrupt(self):
        self.item.update(bridge=None)
        with self.assertRaisesRegex(ValueError, '/fast'):
            self.action('enqueue', text='/fast')
        self.item.update(bridge=self.bridge)
        self.start_turn()
        self.reload_commands('fast')
        self.assertEqual([], self.item['connection']['slashCommands'])
        with self.assertRaisesRegex(ValueError, '/fast'):
            self.action('steer', text='/fast off')
        self.bridge.interrupt.assert_not_called()

    def test_clear_with_extra_path_cannot_interrupt(self):
        self.start_turn()
        self.reload_commands('clear')
        attachment = Path(self.item['workspace']) / 'example.txt'
        attachment.write_text('fixture', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '첨부'):
            self.action('steer', text='/new', attachments=[str(attachment)])
        self.bridge.interrupt.assert_not_called()

    def test_saved_apply_checks_current_commands_before_priority_receipt_or_stop(self):
        self.start_turn()
        self.action('enqueue', text='first')
        saved = self.action('enqueue', text='/daily summary')['queue'][-1]
        self.reload_commands()
        before = self.dispatch.snapshot(self.sid)
        request = dict(requestId=saved['id'], editRevision=saved['editRevision'], clientRequestId='one')
        with self.assertRaisesRegex(ValueError, '명령'):
            self.action('apply_now', **request)
        self.assertEqual(before, self.dispatch.snapshot(self.sid))
        self.bridge.interrupt.assert_not_called()
        self.reload_commands('daily')
        self.assertEqual(saved['id'], self.action('apply_now', **request)['applyingId'])
        self.assertTrue(self.action('apply_now', **request)['alreadyApplied'])
        self.bridge.interrupt.assert_called_once()

    def test_command_removed_during_prompt_setup_does_not_interrupt_current_turn(self):
        self.start_turn()
        self.bridge.interrupt_ready = False
        state = self.action('steer', text='/daily summary')
        self.assertEqual('waiting_activity', state['applyingPhase'])
        self.reload_commands('usage')
        self.bridge.interrupt_ready = True
        self.dispatch.pump()
        self.bridge.interrupt.assert_not_called()
        after = self.dispatch.snapshot(self.sid)
        self.assertIsNone(after['applyingId'])
        self.assertTrue(after['paused'])
        self.assertEqual(state['queue'], after['queue'])
        self.assertEqual('running', self.item['state'])

    def test_both_alias_directions_keep_original_spelling(self):
        self.start_turn()
        saved = self.action('enqueue', text='/cost')['queue'][-1]
        self.assertEqual('/cost', saved['text'])
        self.reload_commands('cost')
        response = self.action('steer', text='/usage')
        selected = next(row for row in response['queue'] if row['id'] == response['applyingId'])
        self.assertEqual('/usage', selected['text'])
        self.bridge.interrupt.assert_called_once()

    def test_steer_reads_live_commands_even_before_the_app_receives_the_change(self):
        self.start_turn()
        self.bridge.connection_state = lambda: {'reported': {'commands': True}, 'slashCommands': []}
        with self.assertRaisesRegex(ValueError, '명령'):
            self.action('steer', text='/daily')
        self.bridge.interrupt.assert_not_called()
        self.assertEqual(1, len(self.dispatch.snapshot(self.sid)['queue']))

    def test_dispatch_resolves_saved_alias_again_and_preserves_arguments(self):
        self.bridge.connection_state = lambda: self.item['connection']
        self.bridge.send = Mock()
        self.reload_commands('name')
        self.action('enqueue', text='/name Project A')
        self.reload_commands('rename')
        self.dispatch.pump()
        self.bridge.send.assert_called_once_with('/rename Project A')
        self.assertEqual('/name Project A', self.dispatch.snapshot(self.sid)['queue'][0]['text'])
        self.assertEqual('/name Project A', self.item['messages'][-1]['text'])

    def test_unreported_or_terminal_command_cannot_steer_but_prose_can(self):
        self.start_turn()
        self.item['connection']['terminalSlashCommands'] = ['usage']
        with self.assertRaises(ValueError):
            self.action('steer', text='/cost')
        self.item['connection']['reported']['commands'] = False
        with self.assertRaises(ValueError):
            self.action('steer', text='/daily')
        self.bridge.interrupt.assert_not_called()
        self.assertEqual(1, len(self.dispatch.snapshot(self.sid)['queue']))
        self.action('steer', text='Explain /missing')
        self.bridge.interrupt.assert_called_once()

    def test_disconnected_task_does_not_apply_a_stale_command_list_to_future_work(self):
        self.bridge.closed = True
        self.assertEqual('/later', self.action('enqueue', text='/later')['queue'][0]['text'])
        timing = {'kind': 'once', 'runAt': time.time() + 3600}
        saved = self.action('schedule', text='/later', schedule=timing)['schedules'][0]
        self.item['bridge'] = None
        edited = self.action('schedule_update', requestId=saved['id'], text='/newer',
                             schedule={**timing, 'enabled': False})['schedules'][0]
        self.assertFalse(edited['enabled'])
        self.assertEqual('/newer', edited['text'])


if __name__ == '__main__':
    unittest.main()
