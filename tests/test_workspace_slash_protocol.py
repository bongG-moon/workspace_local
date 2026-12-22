"""Slash protocol regressions observed with isolated Claude Code 2.1.330.

These fixtures exercise local command output and identity changes without a
model request or access to the user's Claude profile.
"""
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch
import uuid

from local_app.bridge import ClaudeSession


class SlashProtocolTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.session = str(uuid.uuid4())
        self.bridge = ClaudeSession(['must-not-start'], {}, Path.cwd(),
                                    lambda kind, data: self.events.append((kind, data)))
        self.addCleanup(self.bridge.close)
        self.bridge.session_id = self.session
        self.bridge.busy = self.bridge._turn_submitted = True

    def frame(self, kind, **fields):
        self.bridge.handle({'type': kind, 'session_id': self.session, **fields})

    def assistant(self, text, ident='local-command'):
        self.frame('assistant', message={'id': ident, 'content': [{'type': 'text', 'text': text}]})

    def reset(self, **fields):
        data = {'type': 'conversation_reset', 'session_id': self.session, 'trigger': 'clear',
                'new_conversation_id': str(uuid.uuid4()), 'uuid': str(uuid.uuid4()), **fields}
        self.bridge.handle(data)
        return data

    def by_kind(self, kind):
        return [data for event, data in self.events if event == kind]

    def start_turn(self, prompt):
        if self.bridge._turn_epoch == 0:
            self.bridge.busy = False
        with patch('local_app.bridge.threading.Thread'):
            self.bridge.send(prompt)
        self.bridge._turn_submitted = True

    def test_stdout_only_reports_wait_for_the_current_successful_result(self):
        text = '## Context Usage\n\n**Model:** Example\n\n**Tokens:** 16.7k / 220k (8%)'
        envelope = '<local-command-stdout>' + text + '</local-command-stdout>'
        for command, content in [('/context', envelope), ('/usage', [{'type': 'text', 'text': envelope}]),
                                 ('/autocompact', envelope), ('/fast', envelope)]:
            with self.subTest(command=command):
                self.events.clear()
                self.start_turn(command)
                self.frame('user', uuid=str(uuid.uuid4()), message={'content': content})
                self.assertFalse(self.by_kind('assistant'))
                self.frame('result', subtype='success', result='')
                self.assertEqual([text], [row['text'] for row in self.by_kind('assistant')])
                self.assertNotIn('_nativeUuid', self.by_kind('assistant')[0])
                self.assertIsNone(self.bridge._pending_command_stdout)
                if command == '/context':
                    self.assertEqual(16700, self.by_kind('result')[0]['contextUsage']['usedTokens'])

    def test_stdout_never_duplicates_or_replaces_real_output(self):
        for assistant, result in (('actual', ''), ('', 'actual'), ('actual', 'actual')):
            self.events.clear()
            self.start_turn('/usage')
            self.frame('user', message={'content': '<local-command-stdout>fallback</local-command-stdout>'})
            if assistant:
                self.assistant(assistant)
            self.frame('result', subtype='success', result=result)
            self.assertEqual(['actual'], [row['text'] for row in self.by_kind('assistant')])

    def test_stdout_ignores_untrusted_replayed_and_ambiguous_content(self):
        envelope = '<local-command-stdout>not a reply</local-command-stdout>'
        self.start_turn('/usage')
        for content in ('free text', 'prefix ' + envelope, envelope + envelope, envelope + 'suffix',
                        envelope.replace('not a reply', 'x' * 65536),
                        [{'type': 'text', 'text': envelope}, {'type': 'tool_result', 'tool_use_id': 'sub'}]):
            self.frame('user', message={'content': content})
        for fields in ({'isReplay': True}, {'parent_tool_use_id': 'sub'}, {'session_id': None},
                       {'local_command_run': {'command': 'context'}}, {'tool_use_result': {}},
                       {'session_id': str(uuid.uuid4())}, {'uuid': self.bridge._turn_message_uuid}):
            self.frame('user', message={'content': envelope}, **fields)
        with patch.object(self.bridge, '_has_unresolved_background_reply', return_value=True):
            self.frame('user', message={'content': envelope})
        self.frame('result', subtype='success', result='')
        self.assertFalse(self.by_kind('assistant'))
        self.start_turn('/usage')
        self.frame('user', message={'content': envelope}, origin={'kind': 'task-notification'})
        self.frame('result', subtype='success', result='', origin={'kind': 'task-notification'})
        self.frame('result', subtype='success', result='')
        self.assertFalse(self.by_kind('assistant'))
        for prompt in ('normal question', '/context something', '/usage-custom', '/unknown', '/clear',
                       '/autocompact-test', '/autocompact ' + envelope, '/fast ' + envelope,
                       '/compact ' + envelope):
            self.start_turn(prompt)
            self.frame('user', message={'content': envelope})
            self.frame('result', subtype='success', result='')
        self.assertFalse(self.by_kind('assistant'))

    def test_late_background_origin_discards_unconfirmed_stdout(self):
        self.start_turn('/usage')
        self.frame('user', message={'content': '<local-command-stdout>unbound</local-command-stdout>'})
        self.frame('result', subtype='success', result='', origin={'kind': 'task-notification'})
        self.frame('result', subtype='success', result='')
        self.assertFalse(self.by_kind('assistant'))
        self.assertTrue(self.by_kind('result'))

    def test_failed_command_stdout_cannot_leak_to_the_next_turn(self):
        self.start_turn('/usage')
        self.frame('user', message={'content': '<local-command-stdout>old</local-command-stdout>'})
        self.frame('result', is_error=True, subtype='error_during_execution', result='')
        self.start_turn('/usage')
        self.frame('result', subtype='success', result='')
        self.assertFalse(self.by_kind('assistant'))

    def test_stdout_ignored_for_unsubmitted_stopped_or_streamed_turns(self):
        envelope = {'content': '<local-command-stdout>fallback</local-command-stdout>'}
        self.start_turn('/context')
        self.bridge._turn_submitted = False
        self.frame('user', message=envelope)
        self.bridge._turn_submitted = True
        self.bridge.stopping = True
        self.frame('user', message=envelope)
        self.bridge.stopping = False
        self.frame('result', subtype='success', result='')
        self.start_turn('/usage')
        self.frame('user', message=envelope)
        self.frame('stream_event', event={'type': 'message_start', 'message': {'id': 'm1'}})
        self.frame('stream_event', event={'type': 'content_block_delta', 'index': 0,
                   'delta': {'type': 'text_delta', 'text': 'live'}})
        self.frame('result', subtype='success', result='')
        self.assertFalse(self.by_kind('assistant'))

    def test_compact_after_resume_ignores_only_explicit_synthetic_prior_reports(self):
        self.start_turn('/compact')
        self.frame('system', subtype='compact_boundary', compact_metadata={'trigger': 'manual'})
        for name, model, source in [('usage', '<synthetic>', 'old'), ('context', '<synthetic>', 'old'),
                                    ('goal', '<synthetic>', 'old'), ('recap', '<synthetic>', 'old'),
                                    ('autocompact', '<synthetic>', 'old'), ('fast', '<synthetic>', 'old'),
                                    ('compact', '<synthetic>', 'old'), ('usage', 'real', 'old'),
                                    ('context', '<synthetic>', 'different')]:
            self.frame('assistant', uuid=str(uuid.uuid4()), local_command_run={'command': name, 'args': ''},
                       local_command_source='<local-command-stdout>' + source + '\n\n</local-command-stdout>',
                       message={'id': str(uuid.uuid4()), 'model': model,
                                'content': [{'type': 'text', 'text': 'old'}]})
        self.frame('result', subtype='success', result='')
        self.assertEqual(3, len(self.by_kind('assistant')))
        self.assertTrue(self.by_kind('result')[-1]['contextCompacted'])

    def test_compact_replay_requires_previous_report_uuid_text_and_manual_boundary(self):
        # 2.1.306 re-emits the previous local report without isReplay, using
        # a fresh message.id but the exact same native transcript UUID.
        def report(row, text):
            self.frame('assistant', uuid=row, message={'id': str(uuid.uuid4()),
                       'content': [{'type': 'text', 'text': text}]})

        for command in ('/usage', '/context', '/autocompact', '/autocompact 500k', '/autocompact auto', '/fast'):
            self.events.clear()
            row = str(uuid.uuid4())
            self.start_turn(command)
            report(row, 'old report')
            self.frame('result', subtype='success', result='old report')
            self.start_turn('/compact keep key points')
            self.frame('system', subtype='compact_boundary', compact_metadata={'trigger': 'manual'})
            report(row, 'old report')
            report(row, 'changed')
            report(str(uuid.uuid4()), 'old report')
            self.frame('result', subtype='success', result='')
            self.assertEqual(['old report', 'changed', 'old report'],
                             [r['text'] for r in self.by_kind('assistant')])
            self.assertTrue(self.by_kind('result')[-1]['contextCompacted'])
            self.start_turn('/compact')
            report(row, 'old report')
            self.frame('result', subtype='success', result='')
            self.assertEqual(4, len(self.by_kind('assistant')))
            self.assertNotIn('contextCompacted', self.by_kind('result')[-1])

    def test_context_result_trailing_newlines_do_not_duplicate_exact_assistant_output(self):
        text = '## Context Usage\n\n| Category | Tokens |\n| System prompt | 57 |'
        self.assistant(text)
        self.frame('result', subtype='success', result=text + '\n\n')
        self.assertEqual([text], [row['text'] for row in self.by_kind('assistant')])
        self.assertEqual(1, len(self.by_kind('result')))

    def test_result_only_output_is_kept_and_identical_distinct_assistant_blocks_survive(self):
        self.assistant('same\n', 'first')
        self.assistant('same\n', 'second')
        self.frame('result', subtype='success', result='different\n\n')
        self.assertEqual(['same\n', 'same\n', 'different\n\n'],
                         [row['text'] for row in self.by_kind('assistant')])

    def test_local_output_evidence_resets_on_each_user_turn(self):
        self.assistant('Context usage')
        self.frame('result', result='Context usage')
        with patch('local_app.bridge.threading.Thread') as thread:
            self.bridge.send('/context')
        thread.return_value.start.assert_called_once()
        self.frame('result', result='Context usage\n\n')
        self.assertEqual(['Context usage', 'Context usage\n\n'],
                         [row['text'] for row in self.by_kind('assistant')])

    def test_empty_compact_preserves_cli_reason_without_inventing_boundary_success(self):
        self.assistant('Error: No messages to compact')
        self.frame('result', subtype='success', result='')
        self.assertEqual(['Error: No messages to compact'],
                         [row['text'] for row in self.by_kind('assistant')])
        self.assertEqual(1, len(self.by_kind('result')))
        self.assertEqual([], self.by_kind('conversation_reset'))
        self.assertNotIn('contextCompacted', self.by_kind('result')[0])

    def test_compact_does_not_accept_replayed_other_or_unidentified_boundaries(self):
        for fields in ({'session_id': str(uuid.uuid4())}, {'session_id': None},
                       {'isReplay': True}, {'parent_tool_use_id': 'sub'}):
            self.frame('system', subtype='compact_boundary', **fields)
        self.frame('system', subtype='status', status='compacting')
        self.frame('result', subtype='success', result='')
        self.assertNotIn('contextCompacted', self.by_kind('result')[0])

    def test_background_compaction_does_not_confirm_foreground_command(self):
        self.bridge._native_reply_background = True
        self.frame('system', subtype='compact_boundary')
        self.bridge._native_reply_background = False
        self.frame('result', subtype='success', result='')
        self.assertNotIn('contextCompacted', self.by_kind('result')[0])

    def test_compact_boundary_clears_only_matching_context_and_waits_for_terminal_result(self):
        usage = object()
        self.bridge._context_sample = usage
        progress = self.bridge._progress_capture_state = Mock()
        for fields in ({'session_id': str(uuid.uuid4())}, {'isReplay': True}, {'parent_tool_use_id': 'worker'}):
            self.frame('system', subtype='compact_boundary', **fields)
            self.assertIs(usage, self.bridge._context_sample)
        progress.handle.assert_not_called()
        self.frame('system', subtype='compact_boundary', compact_metadata={'trigger': 'manual', 'pre_tokens': 300})
        self.assertIsNone(self.bridge._context_sample)
        self.assertTrue(self.bridge.busy)
        self.assertEqual([], self.by_kind('result'))
        self.frame('result', subtype='success', result='')
        self.assertEqual(1, len(self.by_kind('result')))
        self.assertIs(self.by_kind('result')[0]['contextCompacted'], True)
        with patch('local_app.bridge.threading.Thread'):
            self.bridge.send('next')
        self.frame('result', subtype='success', result='')
        self.assertNotIn('contextCompacted', self.by_kind('result')[1])

    def test_only_confirmed_native_auto_boundary_marks_result(self):
        for metadata in ({'trigger': 'auto', 'pre_tokens': 90000}, {'trigger': 'manual'},
                         {'trigger': 'automatic'}, {}, 'auto', None):
            with self.subTest(metadata=metadata):
                self.bridge.busy = self.bridge._turn_submitted = True
                self.frame('system', subtype='compact_boundary', compact_metadata=metadata)
                self.frame('result', subtype='success', result='')
                result = self.by_kind('result')[-1]
                self.assertIs(result['contextCompacted'], True)
                self.assertNotIn('compact_metadata', result)
                if isinstance(metadata, dict) and metadata.get('trigger') == 'auto':
                    self.assertIs(result['contextAutoCompacted'], True)
                else:
                    self.assertNotIn('contextAutoCompacted', result)
                self.bridge.busy = self.bridge._turn_submitted = True
                self.frame('result', subtype='success', result='')
                self.assertNotIn('contextAutoCompacted', self.by_kind('result')[-1])

    def test_auto_boundary_waits_for_successful_root_result(self):
        self.frame('system', subtype='compact_boundary', compact_metadata={'trigger': 'auto'})
        self.frame('result', subtype='success', parent_tool_use_id='child')
        self.assertEqual([], self.by_kind('result'))
        self.frame('result', subtype='error_during_execution', is_error=True, result='task failed')
        self.assertEqual([], self.by_kind('result'))
        self.assertNotIn('contextAutoCompacted', self.by_kind('error')[-1])

    def test_auto_boundary_cannot_cross_session_replay_worker_or_turn(self):
        for fields in ({'session_id': str(uuid.uuid4())}, {'isReplay': True},
                       {'parent_tool_use_id': 'sub'}, {'session_id': None}):
            self.frame('system', subtype='compact_boundary', compact_metadata={'trigger': 'auto'}, **fields)
        self.frame('result', subtype='success', contextAutoCompacted=True)
        self.assertNotIn('contextAutoCompacted', self.by_kind('result')[-1])
        for fields in ({'isReplay': True}, {'subtype': 'error_during_execution'}, {}, {'session_id': str(uuid.uuid4())}):
            self.bridge.busy = self.bridge._turn_submitted = True
            self.frame('system', subtype='compact_boundary', compact_metadata={'trigger': 'auto'})
            if not fields:
                self.bridge._turn_epoch += 1
            self.frame('result', **fields)
            self.assertNotIn('contextAutoCompacted', self.by_kind('result')[-1])

    def test_commands_changed_replaces_full_list_and_does_not_reconnect(self):
        self.frame('system', subtype='init', slash_commands=['compact', 'old-skill'])
        self.events.clear()
        commands = [{'name': 'compact', 'description': 'Compact context'}, {'name': 'new-skill'}]
        self.frame('system', subtype='commands_changed', commands=commands)
        self.assertEqual(commands, self.bridge.connection_state()['slashCommands'])
        self.assertEqual([{'sessionId': self.session, 'slashCommands': commands, 'reported': {'commands': True}}],
                         self.by_kind('commands_changed'))
        self.assertEqual([], self.by_kind('connected'))
        self.frame('system', subtype='commands_changed', commands=[])
        self.assertEqual([], self.bridge.connection_state()['slashCommands'])
        self.assertTrue(self.bridge.connection_state()['reported']['commands'])

    def test_commands_changed_ignores_foreign_replayed_or_malformed_updates(self):
        self.frame('system', subtype='init', slash_commands=['compact'])
        self.events.clear()
        for fields in ({'session_id': str(uuid.uuid4())}, {'session_id': None},
                       {'parent_tool_use_id': 'worker'}, {'isReplay': True}, {'commands': 'not-a-list'}):
            self.frame('system', subtype='commands_changed', **{'commands': [], **fields})
        self.assertEqual(['compact'], self.bridge.connection_state()['slashCommands'])
        self.assertEqual([], self.by_kind('commands_changed'))

    def test_clear_keeps_native_resume_identity_until_init_and_completes_exactly_once(self):
        self.bridge.resume_id = self.session
        self.bridge._context_sample = object()
        reset = self.reset()
        self.bridge.handle(reset)
        self.assertEqual(1, len(self.by_kind('conversation_reset')))
        self.assertIn('이전 기록은 앱에 남습니다', self.by_kind('conversation_reset')[0]['message'])
        self.assertIsNone(self.bridge._context_sample)
        self.assertEqual(self.session, self.bridge.session_id)
        self.assertIsNone(self.bridge.resume_id)
        self.assertEqual([], self.by_kind('result'))
        actual = str(uuid.uuid4())
        self.frame('system', subtype='init', session_id=actual)
        self.frame('result', session_id=actual, subtype='success', result='')
        self.assertEqual(actual, self.bridge.session_id)
        self.assertEqual(actual, self.bridge.resume_id)
        self.assertNotEqual(reset['new_conversation_id'], self.bridge.resume_id)
        self.assertEqual(1, len(self.by_kind('result')))

    def test_clear_ignores_unrelated_or_unsubmitted_reset(self):
        for fields in ({'session_id': str(uuid.uuid4())}, {'parent_tool_use_id': 'worker'}, {'isReplay': True},
                       {'trigger': 'fresh_session'}, {'new_conversation_id': 'bad'}, {'uuid': 'bad'}):
            self.reset(**fields)
        self.bridge._turn_submitted = False
        self.reset()
        self.assertEqual([], self.by_kind('conversation_reset'))
        self.assertEqual(self.session, self.bridge.session_id)

    def test_clear_without_a_new_init_never_resumes_the_cleared_conversation(self):
        self.bridge.resume_id = self.session
        self.reset()
        self.frame('result', subtype='success', result='')
        self.assertTrue(self.bridge.closed)
        self.assertIsNone(self.bridge.session_id)
        self.assertIsNone(self.bridge.resume_id)
        self.assertEqual([], self.by_kind('result'))
        self.assertEqual('cli_reset_incomplete', self.by_kind('error')[-1]['code'])
        self.assertIsNone(self.by_kind('error')[-1]['resumeSessionId'])

    def test_pending_clear_snapshot_and_closed_bridge_never_expose_retired_identity(self):
        self.reset()
        pending = self.bridge._conversation_reset_pending
        self.assertIsNone(self.bridge.connection_state()['sessionId'])
        self.bridge.close()
        self.bridge._emit_stopped({'runId': 'current-run'}, preserved=False)
        self.assertEqual(pending, self.bridge._conversation_reset_pending)
        self.assertIsNone(self.bridge.session_id)
        self.assertIsNone(self.bridge.resume_id)
        self.assertIsNone(self.bridge.connection_state()['sessionId'])
        self.assertIsNone(self.by_kind('status')[-1]['sessionId'])

    def test_native_reset_racing_stop_retires_identity_and_closes_instead_of_preserving(self):
        self.bridge.stopping = True
        attempt = {'id': 'fixture-stop', 'phase': 'waiting', 'session': self.session,
                   'ack': True, 'terminal': True, 'terminal_error': False, 'failed': False,
                   'changed': threading.Event()}
        self.bridge._stop_attempt = attempt
        self.reset()
        self.assertEqual(1, len(self.by_kind('conversation_reset')))
        self.assertTrue(attempt['failed'])
        self.assertIsNone(self.bridge.resume_id)
        self.bridge._finish_stop(attempt)
        self.assertTrue(self.bridge.closed)
        self.assertIsNotNone(self.bridge._conversation_reset_pending)
        self.assertIsNone(self.bridge.session_id)
        self.assertFalse(self.by_kind('status')[-1]['connectionPreserved'])

    def test_stopping_clear_can_verify_a_real_new_init_before_cleanup(self):
        self.bridge._expected_resume = self.session
        self.bridge.stopping = True
        self.reset()
        actual = str(uuid.uuid4())
        self.frame('system', subtype='init', session_id=actual)
        self.assertFalse(self.bridge.closed)
        self.assertIsNone(self.bridge._conversation_reset_pending)
        self.assertEqual(actual, self.bridge.connection_state()['sessionId'])
        self.assertTrue(self.bridge._conversation_resets)

    def test_same_or_invalid_init_after_clear_is_not_published_as_a_new_connection(self):
        for native in (self.session, 'invalid'):
            with self.subTest(native=native):
                bridge = ClaudeSession(['must-not-start'], {}, Path.cwd(),
                    lambda kind, data: self.events.append((kind, data)))
                self.addCleanup(bridge.close)
                bridge.session_id = self.session
                bridge.busy = bridge._turn_submitted = True
                bridge.handle({'type': 'conversation_reset', 'session_id': self.session,
                    'trigger': 'clear', 'uuid': str(uuid.uuid4()), 'new_conversation_id': str(uuid.uuid4())})
                bridge.handle({'type': 'system', 'subtype': 'init', 'session_id': native})
                self.assertTrue(bridge.closed)
                self.assertIsNone(bridge.session_id)
                self.assertIsNone(bridge.resume_id)
                self.assertIsNotNone(bridge._conversation_reset_pending)
        self.assertEqual([], self.by_kind('connected'))
        self.assertEqual(2, len(self.by_kind('error')))

    def test_clear_authorizes_only_one_new_identity_for_an_imported_conversation(self):
        self.bridge._expected_resume = self.session
        self.reset()
        actual = str(uuid.uuid4())
        self.frame('system', subtype='init', session_id=actual)
        self.assertFalse(self.bridge.closed)
        self.assertEqual(actual, self.bridge._expected_resume)
        self.frame('result', session_id=actual, result='')
        self.assertEqual(actual, self.bridge.resume_id)
        self.frame('system', subtype='init', session_id=str(uuid.uuid4()))
        self.assertTrue(self.bridge.closed)
        self.assertEqual('resume_identity', self.by_kind('error')[-1]['code'])

    def test_clear_does_not_return_a_fork_to_its_original_source(self):
        source = str(uuid.uuid4())
        self.bridge._fork_source, self.bridge._fork_target = source, self.session
        self.bridge._fork_confirmed = True
        self.reset()
        self.frame('system', subtype='background_tasks_changed', tasks=[])
        self.assertIsNone(self.bridge.resume_id)
        actual = str(uuid.uuid4())
        self.frame('system', subtype='init', session_id=actual)
        self.assertFalse(self.bridge.closed)
        self.frame('result', session_id=actual, result='')
        self.assertEqual(actual, self.bridge.resume_id)
        self.assertEqual(source, self.bridge._fork_source)
        self.frame('system', subtype='init', session_id=source)
        self.assertTrue(self.bridge.closed)
        self.assertEqual('fork_identity', self.by_kind('error')[-1]['code'])

    def test_clear_does_not_authorize_fork_source_as_its_new_init(self):
        source = str(uuid.uuid4())
        self.bridge._fork_source, self.bridge._fork_target = source, self.session
        self.bridge._fork_confirmed = True
        self.reset()
        self.frame('system', subtype='init', session_id=source)
        self.assertTrue(self.bridge.closed)
        self.assertIsNone(self.bridge.resume_id)
        self.assertEqual('fork_identity', self.by_kind('error')[-1]['code'])


if __name__ == '__main__':
    unittest.main()
