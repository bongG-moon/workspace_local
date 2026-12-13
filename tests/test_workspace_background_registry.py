"""Native evidence survives turns without relabeling a new foreground request."""
from pathlib import Path
from types import SimpleNamespace
import threading
import tempfile
import unittest
from unittest.mock import patch

from local_app.background_tasks import BackgroundTaskRegistry, PendingNativeReply, normalize_snapshot
from local_app.bridge import ClaudeSession, cli_arguments
from local_app.idle_connections import idle_candidate


def tool(identifier='tool-one', name='Bash'):
    return {'type': 'tool_use', 'id': identifier, 'name': name,
            'input': {'description': '문서 처리', 'command': 'PRIVATE COMMAND', 'run_in_background': True}}


def system(subtype, task='task-one', **values):
    return {'type': 'system', 'subtype': subtype, 'task_id': task, **values}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.registry = BackgroundTaskRegistry(self.events.append, clock=lambda: 123., generation='connection-one')

    def launch(self):
        self.registry.request(tool(), 'run-old')
        self.registry.result({'type': 'tool_result', 'tool_use_id': 'tool-one'}, {'backgroundTaskId': 'task-one'})

    def test_only_native_receipt_creates_background_and_old_origin_survives(self):
        self.registry.request(tool(), 'run-old')
        self.assertFalse(self.registry.active)
        self.registry.result({'tool_use_id':'tool-one'}, {'backgroundTaskId':'task-one'})
        self.registry.handle(system('task_started', task_type='local_bash', run_id='native-one',
                                    tool_use_id='tool-one', description='파싱'), run_id='run-new')
        self.registry.handle(system('task_notification', status='completed', run_id='native-one'), run_id='run-new')
        row = self.registry.snapshot()['tasks'][0]
        self.assertEqual(('run-old', 'completed', 'native-one'), (row['runId'], row['state'], row['nativeRunId']))
        self.assertFalse(self.registry.active)
        self.assertNotIn('PRIVATE', repr(self.events))
        self.assertEqual('run-old', self.registry.origin_run('native-one'))

    def test_error_staged_ambiguous_unknown_and_replay_do_not_create_tasks(self):
        for i, (block, native, meta) in enumerate([
                ({'is_error':True}, {'backgroundTaskId':'error'}, None),
                ({}, {'backgroundTaskId':'staged'}, {'non_execution_kind':'staged'}),
                ({}, {'backgroundTaskId':'cancelled', 'interrupted':True}, None),
                ({}, {'stdout':'background task running'}, None)]):
            identifier = 'tool-' + str(i)
            self.registry.request(tool(identifier), 'run-old')
            self.registry.result({'tool_use_id':identifier, **block}, native, metadata=meta)
        self.registry.handle(system('task_notification', status='completed'), run_id='run-new')
        self.registry.handle(system('task_started', isReplay=True), run_id='run-new')
        self.assertEqual([], self.registry.snapshot()['tasks'])

    def test_legacy_agents_wait_but_explicit_background_promotion_keeps_original_run(self):
        self.registry.handle(system('task_started', task_type='local_agent'), run_id='run-old')
        self.assertFalse(self.registry.active)
        self.registry.handle(system('task_updated', patch={'is_backgrounded':True}), run_id='run-new')
        self.assertEqual('run-old', self.registry.snapshot()['tasks'][0]['runId'])
        self.registry.handle(system('task_notification', status='stopped'))
        self.assertEqual('cancelled', self.registry.snapshot()['tasks'][0]['state'])

    def test_native_run_reuse_ignores_late_completion_and_duplicate_progress(self):
        self.registry.handle(system('task_started', task_type='local_bash', run_id='native-001'), run_id='run-old')
        self.registry.handle(system('task_started', task_type='local_bash', run_id='native-002'), run_id='run-new')
        count = len(self.events)
        self.registry.handle(system('task_notification', run_id='native-001', status='completed'))
        self.registry.handle(system('task_progress', run_id='native-002'))
        self.assertEqual(count, len(self.events))
        self.assertEqual('run-new', self.registry.snapshot()['tasks'][0]['runId'])
        self.assertTrue(self.registry.active)

    def test_full_snapshot_is_uncorrelated_until_tool_receipt_and_missing_means_unknown(self):
        self.registry.handle({'type':'system','subtype':'background_tasks_changed','tasks':[
            {'task_id':'task-one','task_type':'local_bash','run_id':'native-one'},
            {'task_id':'ambient','task_type':'local_bash','ambient':True}]}, run_id='run-new')
        self.assertIsNone(self.registry.snapshot()['tasks'][0]['runId'])
        self.launch()
        self.assertEqual('run-old', self.registry.snapshot()['tasks'][0]['runId'])
        self.registry.handle({'type':'system','subtype':'background_tasks_changed','tasks':'invalid'})
        self.assertTrue(self.registry.active)
        self.registry.handle({'type':'system','subtype':'background_tasks_changed','tasks':[]})
        self.assertEqual('unknown', self.registry.snapshot()['tasks'][0]['state'])
        self.assertFalse(self.registry.active)

    def test_bounded_memory_disconnect_and_snapshots_do_not_acquire_reader_lock(self):
        with patch('local_app.background_tasks.MAX_TASKS', 3), patch('local_app.background_tasks.MAX_TOOLS', 4):
            for i in range(20):
                self.registry.request(tool('tool-' + str(i)), 'run-old')
                self.registry.handle(system('task_started', 'task-' + str(i), task_type='local_bash'), run_id='run-old')
            self.assertEqual(3, len(self.registry.rows))
            self.assertEqual(4, len(self.registry.tools))
            self.assertTrue(self.registry.active)
            # The server calls these while holding app.lock. A callback on the
            # reader must not deadlock against that inverse lock order.
            done = threading.Event()
            with self.registry.lock:
                reader = threading.Thread(target=lambda: (self.registry.snapshot(), self.registry.active, done.set()))
                reader.start()
                self.assertTrue(done.wait(1))
            reader.join()
            self.registry.disconnect()
            self.assertFalse(self.registry.active)
            self.assertTrue(all(row['state'] == 'unknown' for row in self.registry.snapshot()['tasks']))
            self.assertFalse(self.registry.tools)

    def test_history_preserves_same_task_id_from_separate_connection(self):
        self.launch()
        value = self.registry.snapshot()
        value['tasks'].append({**value['tasks'][0], 'connectionGeneration':'connection-two'})
        result = normalize_snapshot(value, disconnected=True)
        self.assertEqual(2, len(result['tasks']))
        self.assertEqual(['connection-one','connection-two'], [row['connectionGeneration'] for row in result['tasks']])
        self.assertTrue(all(row['state'] == 'unknown' for row in result['tasks']))

    def test_authoritative_empty_snapshot_clears_untracked_overflow_protection(self):
        for i in range(81):
            self.registry.handle(system('task_started', 'task-' + str(i), task_type='local_bash'), run_id='run-old')
        self.assertEqual(80, len(self.registry.rows))
        self.assertTrue(self.registry.snapshot()['limited'])
        for i in range(80):
            self.registry.handle(system('task_notification', 'task-' + str(i), status='completed'))
        self.assertTrue(self.registry.active)  # The unretained 81st job is still unconfirmed.
        self.registry.handle({'type':'system','subtype':'background_tasks_changed','tasks':[]})
        self.assertFalse(self.registry.active)

    def test_unknown_can_resolve_from_explicit_completion_or_same_run_live_snapshot(self):
        self.registry.handle(system('task_started', task_type='local_bash', run_id='native-one'), run_id='run-old')
        self.registry.handle({'type':'system','subtype':'background_tasks_changed','tasks':[]})
        self.assertEqual('unknown', self.registry.snapshot()['tasks'][0]['state'])
        self.registry.handle({'type':'system','subtype':'background_tasks_changed', 'tasks':[
            {'task_id':'task-one','task_type':'local_bash','run_id':'native-one'}]})
        self.assertTrue(self.registry.active)
        self.assertNotIn('finishedAt', self.registry.snapshot()['tasks'][0])
        self.assertEqual('run-old', self.registry.snapshot()['tasks'][0]['runId'])
        self.registry.handle({'type':'system','subtype':'background_tasks_changed','tasks':[]})
        self.registry.handle(system('task_notification', status='completed', run_id='native-one'))
        self.assertEqual('completed', self.registry.snapshot()['tasks'][0]['state'])
        self.registry.handle(system('task_started', task_type='local_bash', run_id='native-one'))
        self.assertFalse(self.registry.active)
        self.assertEqual('completed', self.registry.snapshot()['tasks'][0]['state'])


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.bridge = ClaudeSession(['not-started'], {}, Path.cwd(), lambda k, v: self.events.append((k,v)))
        self.addCleanup(self.bridge.close)
        self.bridge._initialized = True
        self.bridge.ready.set()
        self.bridge.process = SimpleNamespace()
        self.addCleanup(setattr, self.bridge, 'process', None)
        self.writes = []
        self.bridge._write = self.writes.append

    def send(self, run):
        self.bridge._tool_activity_run_id = run
        with patch('local_app.bridge.threading.Thread'):
            self.bridge.send('test ' + run)
        self.bridge._send_when_ready('test ' + run, self.bridge._turn_epoch)
        return self.writes[-1]['uuid']

    def assistant(self, *blocks, **values):
        self.bridge.handle({'type':'assistant','message':{'id':'message-one','content':list(blocks)}, **values})

    def launch(self):
        first = self.send('run-old')
        self.assistant(tool(), user_message_uuid=first)
        self.bridge.handle({'type':'user','message':{'content':[{'type':'tool_result','tool_use_id':'tool-one'}]},
                            'tool_use_result':{'backgroundTaskId':'task-one'}})
        self.bridge.handle(system('task_started', task_type='local_bash', run_id='native-one', tool_use_id='tool-one'))
        self.bridge.handle({'type':'result','result':'working in background','user_message_uuid':first})
        self.assertFalse(self.bridge.busy)
        self.assertTrue(self.bridge.has_background_tasks)
        return first

    def test_new_chat_keeps_background_and_late_completion_never_ends_new_request(self):
        first = self.launch()
        second = self.send('run-new')
        self.assertNotEqual(first, second)
        self.bridge.handle(system('task_notification', status='completed', run_id='native-one'))
        self.assertTrue(self.bridge.busy)
        self.assertFalse(self.bridge.has_background_tasks)
        self.assertEqual('run-old', self.bridge.background_tasks_snapshot()['tasks'][0]['runId'])
        self.bridge.handle({'type':'user','origin':{'kind':'task-notification','runId':'native-one'},
                            'message':{'content':'Native completion notification'}})
        self.assertTrue(self.bridge.has_background_tasks)
        self.assistant({'type':'text','text':'original result ready'})
        self.bridge.handle({'type':'result','result':'original result ready',
                            'origin':{'kind':'task-notification','runId':'native-one'}})
        replies = [row for kind,row in self.events if kind == 'background_assistant']
        self.assertEqual(1, len(replies))
        self.assertEqual('run-old', replies[0]['runId'])
        self.assertTrue(self.bridge.busy)
        self.assertFalse(self.bridge.has_background_tasks)
        self.bridge.handle({'type':'result','result':'new result','user_message_uuid':second})
        self.assertFalse(self.bridge.busy)
        self.assertEqual(2, len(self.writes))  # No app-injected follow-up prompts.

    def test_explicit_old_uuid_routes_to_origin_but_human_consumed_by_auto_turn_completes(self):
        first = self.launch()
        second = self.send('run-new')
        self.assistant({'type':'text','text':'late first'}, user_message_uuid=first)
        self.bridge.handle({'type':'result','result':'late first','user_message_uuid':first})
        self.assertTrue(self.bridge.busy)
        self.bridge.handle({'type':'result','result':'human and auto combined', 'user_message_uuids':[second],
                            'origin':{'kind':'task-notification','runId':'native-one'}})
        self.assertFalse(self.bridge.busy)
        self.assertEqual('run-old', [v for k,v in self.events if k == 'background_assistant'][0]['runId'])

    def test_uuid_only_on_result_routes_buffered_text_once_and_keeps_new_request_busy(self):
        old = self.launch()
        current = self.send('run-new')
        self.events.clear()
        for text, fields in [('first', {'user_message_uuid':old}),
                             ('second', {'user_message_uuids':[old]}),
                             ('unknown', {'user_message_uuid':'unrecognized'})]:
            self.assistant({'type':'text','text':text})
            self.assertIsNotNone(self.bridge._pending_native_reply)
            self.bridge.handle({'type':'result','result':text, **fields})
            self.assertTrue(self.bridge.busy)
            self.assertIsNone(self.bridge._pending_native_reply)
        self.assertEqual([('run-old','first'), ('run-old','second'), (None,'unknown')],
            [(row['runId'],row['text']) for kind,row in self.events if kind=='background_assistant'])
        self.assertFalse(any(kind in {'assistant','assistant_delta'} for kind,_ in self.events))
        self.assistant({'type':'text','text':'next'})
        self.bridge.handle({'type':'result','result':'next','user_message_uuids':[old,current]})
        self.assertFalse(self.bridge.busy)
        self.assertEqual(['next'], [row['text'] for kind,row in self.events if kind=='assistant'])

    def test_legacy_foreground_agent_wait_and_explicit_async_does_not_wait(self):
        self.send('run-old')
        self.bridge.handle(system('task_started', task_type='local_agent'))
        self.bridge.handle({'type':'result','result':'agent pending'})
        self.assertTrue(self.bridge.busy)
        self.assertFalse(self.bridge.has_background_tasks)
        self.bridge.handle(system('task_updated', patch={'is_backgrounded':True}))
        self.bridge.handle({'type':'result','result':'agent async'})
        self.assertFalse(self.bridge.busy)
        self.assertTrue(self.bridge.has_background_tasks)

    def test_unknown_origin_is_not_invented_and_other_connection_is_independent(self):
        self.send('run-new')
        self.bridge.handle({'type':'result','result':'other result', 'origin':{'kind':'task-notification','runId':'unknown'}})
        self.assertTrue(self.bridge.busy)
        self.assertIsNone([v for k,v in self.events if k == 'background_assistant'][0]['runId'])
        other = ClaudeSession(['not-started'], {}, Path.cwd(), lambda *_: None)
        self.addCleanup(other.close)
        other.handle(system('task_started', task_type='local_bash'))
        self.assertTrue(other.has_background_tasks)
        self.assertFalse(self.bridge.has_background_tasks)

    def test_injected_origin_replay_is_live_but_unknown_historical_replay_is_not(self):
        self.launch()
        self.send('run-new')
        self.bridge.handle({'type':'user','uuid':'unowned-notification','isReplay':True,
            'origin':{'kind':'task-notification','runId':'old-connection'},'message':{'content':'ignored'}})
        self.assertFalse(self.bridge._native_reply_background)

        notification = {'type':'user','uuid':'native-injected-notification','isReplay':True,
            'origin':{'kind':'task-notification','runId':'native-one'},'message':{'content':'native notification'}}
        self.bridge.handle(notification)
        self.assistant({'type':'text','text':'background completion'})
        self.bridge.handle({'type':'result','result':'background completion',
            'origin':{'kind':'task-notification','runId':'native-one'}})
        self.assertTrue(self.bridge.busy)
        self.assertEqual('run-old', [v for k,v in self.events if k=='background_assistant'][0]['runId'])
        self.bridge.handle(notification)
        self.assertFalse(self.bridge._native_reply_background)

    def test_user_ack_option_is_capability_gated(self):
        self.assertIn('--replay-user-messages', cli_arguments(['cli'], {'help':'  --replay-user-messages  Echo user messages'}))
        self.assertNotIn('--replay-user-messages', cli_arguments(['cli'], {'help':''}))

    def test_current_user_acknowledgement_does_not_claim_ownership_of_automatic_reply(self):
        self.launch()
        self.bridge.handle({'type':'user','uuid':'native-notice','isReplay':True,
            'origin':{'kind':'task-notification','runId':'native-one'},'message':{'content':'notice'}})
        self.assertTrue(self.bridge._native_reply_background)
        current = self.send('run-new')
        count = len(self.events)
        self.bridge.handle({'type':'user','uuid':current,'isReplay':True,'message':{'content':'private prompt'}})
        self.assertTrue(self.bridge._native_reply_background)
        self.assertFalse(any('private prompt' in repr(row) for _,row in self.events[count:]))
        self.assistant({'type':'text','text':'new foreground'}, user_message_uuid=current)
        self.assertFalse(self.bridge._native_reply_background)
        self.bridge.handle({'type':'result','result':'new foreground','user_message_uuid':current})
        self.assertFalse(self.bridge.busy)

    def test_active_background_prevents_automatic_idle_retirement(self):
        self.launch()
        self.bridge.session_id = self.bridge.resume_id = '11111111-1111-4111-8111-111111111111'
        item = {'id':'work', 'bridge':self.bridge,'state':'done','updated':1}
        app = SimpleNamespace(sessions={'work':item},dispatch=SimpleNamespace(steering=set(),error=False,
            queue=SimpleNamespace(snapshot=lambda _: {'queue':[]})))
        self.assertIsNone(idle_candidate(app, {}))
        self.bridge.handle(system('task_notification', status='completed', run_id='native-one'))
        self.assertIs(item, idle_candidate(app, {}))

    def test_actual_result_only_origin_buffers_all_automatic_text_without_duplicate(self):
        self.launch()
        current = self.send('run-new')
        self.bridge.handle({'type':'result','result':'new foreground done','user_message_uuid':current})
        self.bridge.handle(system('task_notification', status='completed', run_id='native-one'))
        before = len(self.events)
        self.bridge.handle({'type':'stream_event','event':{'type':'message_start','message':{'id':'auto-msg'}}})
        self.assistant({'type':'text','text':'background response first'})
        self.assistant(tool('auto-tool'))
        self.bridge.handle({'type':'user','message':{'content':[{'type':'tool_result','tool_use_id':'auto-tool'}]},
                            'tool_use_result':{'stdout':'done'}})
        self.assistant({'type':'text','text':'background response final'})
        self.assertFalse(any(kind in {'assistant','assistant_delta','activity','tool_activity','execution'}
                             for kind,_ in self.events[before:]))
        self.assertTrue(self.bridge.has_background_tasks)
        self.bridge.handle({'type':'result','result':'background response final',
                            'origin':{'kind':'task-notification','runId':'native-one'}})
        replies = [row for kind,row in self.events[before:] if kind=='background_assistant']
        self.assertEqual(['background response first','background response final'], [row['text'] for row in replies])
        self.assertTrue(all(row['runId']=='run-old' for row in replies))
        self.assertIsNone(self.bridge._pending_native_reply)
        self.assertFalse(self.bridge.has_background_tasks)

    def test_new_send_preserves_unidentified_old_reply_and_does_not_steal_result(self):
        self.launch()
        before = len(self.events)
        self.assistant({'type':'text','text':'automatic old reply'})
        pending = self.bridge._pending_native_reply
        current = self.send('run-new')
        self.assertIs(pending, self.bridge._pending_native_reply)
        self.bridge.handle({'type':'user','uuid':current,'isReplay':True,'message':{'content':'new prompt ack'}})
        self.assistant({'type':'text','text':'automatic after new ack'})
        self.assertFalse(any(kind=='assistant' and row['text']=='automatic after new ack'
                             for kind,row in self.events[before:]))
        self.bridge.handle({'type':'result','result':'automatic old reply',
                            'origin':{'kind':'task-notification','runId':'native-one'}})
        self.assertTrue(self.bridge.busy)
        replies = [row for kind,row in self.events[before:] if kind=='background_assistant']
        self.assertEqual(2,len(replies))
        self.assertEqual('run-old',replies[0]['runId'])
        self.bridge.handle({'type':'result','result':'new done','user_message_uuid':current})
        self.assertFalse(self.bridge.busy)

    def test_legacy_result_releases_pending_current_response_without_waiting_forever(self):
        self.launch()
        self.send('run-new')
        self.assistant({'type':'text','text':'legacy foreground'})
        self.assertIsNotNone(self.bridge._pending_native_reply)
        self.bridge.handle({'type':'result','result':'legacy foreground'})
        self.assertFalse(self.bridge.busy)
        self.assertIsNone(self.bridge._pending_native_reply)
        self.assertEqual(1,sum(kind=='assistant' and row['text']=='legacy foreground' for kind,row in self.events))

    def test_pending_reply_is_bounded_spills_and_close_removes_owned_file(self):
        with tempfile.TemporaryDirectory() as folder:
            pending = PendingNativeReply('run-old', Path(folder))
            pending.append('가'*400000, 'message-one')
            self.assertTrue(pending.file._rolled)
            pending.append('x'*300000, 'message-two')
            pending.append('ignored', 'message-three')
            self.assertEqual(500000,pending.characters)
            self.assertTrue(pending.truncated)
            self.assertLess(pending.file.tell(), 2100000)
            self.assertEqual(3,len(list(pending.read())))
            pending.close()
            self.assertEqual([],list(Path(folder).iterdir()))

    def test_consumed_background_reply_restores_ordinary_streaming_with_retained_history(self):
        self.launch()
        self.bridge.handle(system('task_notification', status='completed', run_id='native-one'))
        self.assistant({'type':'text','text':'automatic complete'})
        self.bridge.handle({'type':'result','result':'automatic complete','num_turns':1,
                            'origin':{'kind':'task-notification','runId':'native-one'}})
        self.assertFalse(self.bridge.has_background_tasks)
        self.assertTrue(self.bridge.background_tasks_snapshot()['tasks'])
        self.send('run-new')
        self.bridge.handle({'type':'stream_event','event':{'type':'message_start','message':{'id':'normal-msg'}}})
        self.bridge.handle({'type':'stream_event','event':{'type':'content_block_delta','index':0,
                            'delta':{'type':'text_delta','text':'normal live response'}}})
        self.assertIsNone(self.bridge._pending_native_reply)
        self.assertTrue(any(kind=='assistant_delta' and row['text']=='normal live response' for kind,row in self.events))

    def test_late_tool_result_alone_does_not_create_an_indefinite_reply_buffer(self):
        self.launch()
        self.bridge.handle({'type':'user','message':{'content':[{'type':'tool_result','tool_use_id':'tool-one'}]},
                            'tool_use_result':{'stdout':'late duplicate'}})
        self.assertIsNone(self.bridge._pending_native_reply)


if __name__ == '__main__':
    unittest.main()
