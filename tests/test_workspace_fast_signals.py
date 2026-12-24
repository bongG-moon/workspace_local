"""SDK command availability without a model, credentials or CLI process."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import uuid

from local_app.bridge import ClaudeSession
from local_app.completions import MAX_COMMANDS


class CommandMetadataTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.native = str(uuid.uuid4())
        self.bridge = ClaudeSession(['must-not-start'], {}, Path.cwd(),
                                    lambda kind, data: self.events.append((kind, data)))
        self.addCleanup(self.bridge.close)

    def initialize(self, detail, **fields):
        self.bridge.handle({'type': 'control_response', 'response': {
            'subtype': 'success', 'request_id': self.bridge.initialize_id, 'response': detail}, **fields})

    def init(self, **fields):
        self.bridge.handle({'type': 'system', 'subtype': 'init', 'session_id': self.native, **fields})

    def result(self, **fields):
        self.bridge.busy = self.bridge._turn_submitted = True
        self.bridge.handle({'type': 'result', 'subtype': 'success', 'session_id': self.native, **fields})

    def test_prepare_reads_terminal_metadata_without_probing_with_a_turn(self):
        commands = [{'name': 'usage'}, {'name': 'exit'}]
        detail = dict(commands=commands, terminal_slash_commands=['exit'],
                      models=[{'value': 'fixture', 'supportedEffortLevels': ['high']}])
        requests = []

        def respond(frame):
            self.assertEqual('control_request', frame['type'])
            requests.append(frame['request'])
            self.bridge.handle({'type': 'control_response', 'response': {
                'subtype': 'success', 'request_id': frame['request_id'],
                'response': {'applied': {'model': 'fixture'}, 'mcpServers': [], 'terminal_slash_commands': ['other']}}})

        process = Mock()
        process.poll.return_value = None
        with patch.object(self.bridge, 'start', side_effect=lambda: self.initialize(detail)), \
                patch.object(self.bridge, 'process', process), patch.object(self.bridge, '_write', respond):
            state = self.bridge.prepare()
        self.assertEqual([{'subtype': 'get_settings'}, {'subtype': 'mcp_status'}], requests)
        self.assertEqual(['exit'], state['terminalSlashCommands'])
        self.assertEqual(commands, state['slashCommands'])
        self.assertEqual([], self.events)

    def test_init_does_not_drop_command_restrictions_on_bare_names(self):
        for details, name in [([{'name': '/usage', 'supported': False}], 'usage'),
                              ([{'name': 'usage', 'supported': False}, {'name': '/usage'}], '/usage')]:
            with self.subTest(name=name):
                merged = self.bridge._command_details([name], details)
                self.assertEqual(name, merged[0]['name'])
                self.assertFalse(merged[0]['supported'])
                current = self.bridge._command_details([{'name': name, 'supported': True}], details)
                self.assertTrue(current[0]['supported'])

    def test_root_init_has_priority_over_late_and_duplicate_ack(self):
        self.init(slash_commands=['usage', 'exit'], terminal_slash_commands=['exit'])
        self.initialize({'terminal_slash_commands': ['other']})
        self.assertEqual(['exit'], self.bridge.connection_state()['terminalSlashCommands'])
        self.init(terminal_slash_commands=['usage'])
        kind, state = self.events[-1]
        self.assertEqual('connected', kind)
        self.assertEqual(['usage'], state['terminalSlashCommands'])
        self.initialize({'commands': ['other'], 'terminal_slash_commands': []})
        self.assertEqual(['usage'], self.bridge.connection_state()['terminalSlashCommands'])
        self.assertEqual(['usage', 'exit'], self.bridge.slash_commands)

    def test_unused_sdk_speed_fields_never_reach_app_events_or_diagnostics(self):
        private = {'fast_mode_state': 'on', 'fast_mode_disabled_reason': 'PRIVATE'}
        self.initialize(private)
        self.bridge.busy = self.bridge._turn_submitted = True
        progress = self.bridge._progress_capture_state = Mock()
        self.init(**private)
        for fields in ({}, {'is_error': True, 'subtype': 'error_during_execution', 'result': 'fixture failure'}):
            self.result(**private, **fields)
            public = json.dumps([self.bridge.connection_state(), self.events, self.bridge.last_result])
            for field in ('fast_mode_state', 'fast_mode_disabled_reason', 'fastModeDisabledReason', 'PRIVATE'):
                self.assertNotIn(field, public)
                self.assertNotIn(field, str(progress.handle.call_args_list))
        self.assertEqual(['connected', 'result', 'error'], [kind for kind, _ in self.events])
        self.assertFalse(self.bridge.closed)

    def test_local_output_recognizes_the_exact_command_the_user_sent(self):
        self.init()
        for prompt in ('/cost', '/stats', '/proactive', '/proactive 5m check', '/usage', '/loop 5m check',
                       '/cost other', '/stats xyz', '/proactive-test', '/proactive <local-command-stdout>'):
            with self.subTest(prompt=prompt), patch('local_app.bridge.threading.Thread'):
                self.events.clear()
                self.bridge.send(prompt)
                self.bridge._turn_submitted = True
                self.bridge.handle({'type': 'user', 'session_id': self.native,
                                    'local_command_run': {'command': prompt.split()[0][1:]},
                                    'message': {'content': '<local-command-stdout>fixture</local-command-stdout>'}})
                self.result(result='')
                answers = [data['text'] for kind, data in self.events if kind == 'assistant']
                expected = prompt in ('/cost', '/stats', '/proactive', '/proactive 5m check', '/usage', '/loop 5m check')
                self.assertEqual(['fixture'] if expected else [], answers)

    def test_unrelated_controls_subagents_and_replays_cannot_set_restrictions(self):
        self.bridge.session_id = self.native
        detail = dict(terminal_slash_commands=['usage'], commands=['foreign'])
        for fields in ({'isReplay': True}, {'parent_tool_use_id': 'worker'}, {'session_id': 'foreign'}):
            self.initialize(detail, **fields)
            self.init(**detail, **fields, slash_commands=['foreign'])
            self.bridge.handle({'type': 'system', 'subtype': 'commands_changed', 'session_id': self.native,
                                **detail, **fields})
        self.bridge.handle({'type': 'control_response', 'response': {
            'subtype': 'success', 'request_id': 'other', 'response': detail}})
        self.assertFalse(self.bridge.ready.is_set())
        self.assertEqual([], self.events)
        self.initialize({'commands': ['usage'], 'metadata': detail})
        self.assertEqual([], self.bridge.connection_state()['terminalSlashCommands'])
        self.assertEqual(['usage'], self.bridge.slash_commands)

    def test_command_changes_project_only_bounded_runtime_names(self):
        self.init(slash_commands=['usage', 'exit'], terminal_slash_commands=['/exit', 'exit', 'bad arg', '../bad',
                  'bad/name', '', '//bad', 'a' * 202, {'name': 'other'}, None, 'apps/web:deploy'])
        self.assertEqual(['exit', 'apps/web:deploy'], self.events[-1][1]['terminalSlashCommands'])
        change = {'type': 'system', 'subtype': 'commands_changed', 'session_id': self.native,
                  'commands': ['new-name'], 'terminal_slash_commands': ['new-name'] * MAX_COMMANDS + ['extra']}
        self.bridge.handle(change)
        self.assertEqual('commands_changed', self.events[-1][0])
        self.assertEqual(['new-name'], self.events[-1][1]['terminalSlashCommands'])
        self.assertEqual(['new-name'], self.bridge.connection_state()['terminalSlashCommands'])
        self.bridge.handle(dict(change, terminal_slash_commands=[]))
        self.assertEqual([], self.events[-1][1]['terminalSlashCommands'])
        self.bridge.handle(change)
        self.init(slash_commands=['new-name'])
        self.assertEqual([], self.bridge.connection_state()['terminalSlashCommands'])

    def test_clear_and_close_retire_previous_terminal_metadata(self):
        self.init(terminal_slash_commands=['exit'])
        self.bridge.busy = self.bridge._turn_submitted = True
        self.bridge.handle({'type': 'conversation_reset', 'trigger': 'clear', 'session_id': self.native,
                            'new_conversation_id': str(uuid.uuid4()), 'uuid': str(uuid.uuid4())})
        self.assertEqual([], self.bridge.connection_state()['terminalSlashCommands'])
        self.init(session_id=str(uuid.uuid4()), terminal_slash_commands=['other'])
        self.assertEqual(['other'], self.bridge.connection_state()['terminalSlashCommands'])
        self.bridge.close()
        self.assertEqual([], self.bridge.connection_state()['terminalSlashCommands'])


if __name__ == '__main__':
    unittest.main()
