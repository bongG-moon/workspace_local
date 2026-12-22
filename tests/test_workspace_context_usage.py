from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_app.bridge import ClaudeSession
from local_app.context_usage import normalize_snapshot, reported_usage, supports_summary
from local_app.history import HistoryStore


class ContextUsageTests(unittest.TestCase):
    def setUp(self):
        self.session = str(uuid.uuid4())
        self.events = []
        self.bridge = ClaudeSession(['fixture'], {}, Path.cwd(), lambda k, d: self.events.append((k, d)))
        self.addCleanup(self.bridge.close)
        self.bridge.session_id = self.session
        self.bridge.busy = self.bridge._turn_submitted = True

    def frame(self, kind, **fields):
        self.bridge.handle({'type': kind, 'session_id': self.session, **fields})

    def message(self, usage, model='gateway-model', ident='model-message'):
        return {'model': model, 'id': ident, 'usage': usage, 'content': []}

    def result(self, models=None, **fields):
        if models is None:
            models = {'gateway-model': {'contextWindow': 1000, 'inputTokens': 99999}}
        self.frame('result', modelUsage=models, usage={'input_tokens': 999999}, **fields)
        return self.events[-1][1].get('contextUsage')

    def test_only_last_root_response_cache_inclusive_and_exact_model(self):
        self.frame('assistant', message=self.message({'input_tokens': 880}))
        self.frame('assistant', message=self.message({'input_tokens': 401, 'cache_creation_input_tokens': 88,
            'cache_read_input_tokens': 120, 'output_tokens': 800}, ident='last'))
        self.frame('assistant', isReplay=True, message=self.message({'input_tokens': 920}))
        self.frame('assistant', parent_tool_use_id='worker', message=self.message({'input_tokens': 10}))
        with patch.object(self.bridge, '_write', side_effect=AssertionError('unexpected CLI request')):
            self.assertEqual({'usedTokens': 609, 'windowTokens': 1000, 'percent': 61}, self.result({
                'worker': {'contextWindow': 200000}, 'gateway-model': {'contextWindow': 1000}}))

    def test_missing_inconsistent_or_unknown_model_yields_no_usage(self):
        for message, models in [
            (self.message({'input_tokens': 900}, model='alias'), {'actual': {'contextWindow': 1000}}),
            (self.message({'input_tokens': '900'}), {'gateway-model': {'contextWindow': 1000}}),
            (self.message({'input_tokens': 700}), {'gateway-model': {'contextWindow': True}}),
            (self.message({'input_tokens': 3, 'cache_read_input_tokens': -5}), {}),
            (self.message({'output_tokens': 700}), {'gateway-model': {'contextWindow': 1000}}),
        ]:
            with self.subTest(message=message, models=models):
                self.bridge.busy = True
                self.frame('assistant', message=message)
                self.assertIsNone(self.result(models))

    def test_compaction_drops_old_reading_and_next_response_can_start_low(self):
        self.frame('assistant', message=self.message({'input_tokens': 800}))
        self.frame('system', subtype='compact_boundary')
        self.assertIsNone(self.result())
        self.bridge.busy = True
        self.frame('assistant', message=self.message({'input_tokens': 101}))
        self.assertEqual(10, self.result()['percent'])
        self.bridge.busy = True
        self.assertIsNone(self.result())  # Aggregate-only response on another turn.

    def test_stream_usage_is_reused_only_for_the_matching_final_message(self):
        for ident, expected in [('first', 620), ('next', None)]:
            with self.subTest(ident=ident):
                self.bridge.busy = True
                self.frame('stream_event', event={'type': 'message_start',
                    'message': self.message({'input_tokens': 620}, ident='first')})
                self.frame('assistant', message=self.message(None, ident=ident))
                reading = self.result()
                self.assertEqual(expected, reading and reading['usedTokens'])

    def test_stored_session_percentage_is_recomputed_from_verified_model_capacity(self):
        legacy = dict(usedTokens=198000, windowTokens=220000, percent=90, estimated=True)
        full = dict(legacy, modelWindowTokens=1000000)
        self.assertEqual(normalize_snapshot(full), dict(full, percent=20))
        for invalid in (None, '1000000', 220000, 100000, 2**31):
            with self.subTest(invalid=invalid):
                self.assertEqual(normalize_snapshot(dict(legacy, modelWindowTokens=invalid)), legacy)

    def test_zero_total_is_unknown_in_history_and_reports_but_positive_cache_is_valid(self):
        self.assertIsNone(normalize_snapshot(dict(usedTokens=0, windowTokens=1000000, percent=0)))
        self.assertIsNone(reported_usage(dict(totalTokens=0, maxTokens=220000)))
        self.frame('assistant', message=self.message({'input_tokens': 0, 'output_tokens': 300}))
        self.assertIsNone(self.result({'gateway-model': {'contextWindow': 1000000}}))
        self.start_turn('/context')
        self.assertIsNone(self.result({}, result='Context Usage\nTokens: 0 / 1M (0%)'))
        self.start_turn('cached')
        self.frame('assistant', message=self.message({'input_tokens': 0, 'cache_read_input_tokens': 700,
                                                       'cache_creation_input_tokens': 25}))
        self.assertEqual(self.result()['usedTokens'], 725)
        self.start_turn('small')
        self.frame('assistant', message=self.message({'input_tokens': 1}))
        self.assertEqual(self.result(), dict(usedTokens=1, windowTokens=1000, percent=0))

    def test_final_zero_only_inherits_matching_stream_message(self):
        for ident, model, expected in [('first', 'gateway-model', 620), ('next', 'gateway-model', None),
                                       ('first', 'other-model', None), (None, 'gateway-model', None)]:
            with self.subTest(ident=ident, model=model):
                self.start_turn('question')
                self.frame('stream_event', event={'type': 'message_start',
                    'message': self.message({'input_tokens': 20, 'cache_read_input_tokens': 600}, ident='first')})
                self.frame('assistant', message=self.message({'input_tokens': 0, 'output_tokens': 35},
                                                              ident=ident, model=model))
                reading = self.result({model: {'contextWindow': 1000}})
                self.assertEqual(reading and reading['usedTokens'], expected)

    def test_stream_delta_updates_components_once_and_ignores_unrelated_frames(self):
        self.frame('stream_event', event={'type': 'message_start',
            'message': self.message({'input_tokens': 0, 'cache_read_input_tokens': 1700})})
        delta = dict(type='message_delta', usage=dict(input_tokens=15000, output_tokens=300))
        self.frame('stream_event', event=delta)
        self.frame('stream_event', event=delta)
        self.frame('stream_event', event=dict(type='message_delta', usage=dict(output_tokens=304)))
        wrong = dict(type='message_delta', usage=dict(input_tokens=90000))
        self.frame('stream_event', event=wrong, isReplay=True)
        self.frame('stream_event', event=wrong, parent_tool_use_id='worker')
        self.frame('stream_event', event=wrong, session_id=str(uuid.uuid4()))
        self.frame('stream_event', event=wrong, message_id='earlier')
        self.frame('stream_event', event=wrong, model='other-model')
        self.frame('stream_event', event=dict(wrong, message_id='earlier'))
        self.frame('stream_event', event=dict(wrong, model='other-model'))
        self.frame('assistant', message=self.message({'input_tokens': 0, 'cache_read_input_tokens': 0}))
        self.assertEqual(self.result({'gateway-model': {'contextWindow': 220000}}),
                         dict(usedTokens=16700, windowTokens=220000, percent=8))

    def test_explicit_context_response_uses_its_reported_window(self):
        self.frame('assistant', message=self.message(None), context_usage={
            'totalTokens': 751, 'maxTokens': 1000, 'rawMaxTokens': 1000, 'categories': []})
        self.assertEqual(75, self.result({'gateway-model': {'contextWindow': 2000}})['percent'])

    def test_slash_context_native_fields_and_synthetic_message(self):
        self.bridge._context_summary_enabled = self.bridge._initialized = True
        self.frame('assistant', message=self.message(None, '<synthetic>'), context_usage={
            'model': 'sonnet', 'total_tokens': 360000, 'raw_max_tokens': 400000, 'percentage': 13})
        with patch.object(self.bridge, '_write') as write:
            self.assertEqual(self.result({'sonnet': {'contextWindow': 1000000}}),
                             dict(usedTokens=360000, windowTokens=400000, modelWindowTokens=1000000, percent=36))
            write.assert_not_called()

    def test_structured_context_keeps_only_display_fields_for_the_current_session(self):
        self.start_turn('/context')
        self.frame('assistant', message=self.message(None, '<synthetic>'), context_usage={
            'model': 'sonnet', 'total_tokens': 300, 'max_tokens': 500,
            'categories': [{'name': 'System prompt', 'tokens': 40},
                           {'id': 'mcp_tools', 'kind': 'used', 'tokens': 75},
                           {'name': 'MCP tools', 'tokens': 250, 'is_deferred': True},
                           {'kind': 'used', 'name': 'new private category', 'tokens': 13}],
            'memory_files': [{'path': 'C:\\Users\\secret\\CLAUDE.md', 'type': 'User', 'tokens': 7,
                              'body': 'private'}, {'path': '/work/CLAUDE.md', 'type': 'Project', 'tokens': 9}]})
        with patch.object(self.bridge, '_write') as write:
            usage = self.result({'sonnet': {'contextWindow': 1000}})
            write.assert_not_called()
        self.assertEqual(usage['breakdown'], {
            'groups': {'system': 40, 'tools': 75, 'other': 13},
            'files': [{'name': 'CLAUDE.md', 'scope': 'user', 'tokens': 7},
                      {'name': 'CLAUDE.md', 'scope': 'project', 'tokens': 9}]})
        self.assertEqual(normalize_snapshot(usage, live=True), usage)
        self.assertEqual(normalize_snapshot(usage), dict(usedTokens=300, windowTokens=500,
                                                         modelWindowTokens=1000, percent=30))

    def test_summary_grouping_never_adds_buffer_deferred_or_free_to_the_usage(self):
        self.reply(self.request_summary(), maxTokens=1000000, categories=[
            dict(id='system_tools', kind='used', tokens=14642),
            dict(id='mcp_tools', kind='used', tokens=200),
            dict(id='mcp_instructions', kind='used', tokens=15),
            dict(id='system_tools_deferred', kind='deferred', tokens=13085, isDeferred=True),
            dict(id='autocompact_buffer', kind='buffer', tokens=33000),
            dict(id='free_space', kind='free', tokens=947047),
            dict(id='messages', kind='used', tokens=449),
            dict(id='memory_files', kind='used', tokens=13),
            dict(id='skills', kind='used', tokens=2147),
            dict(id='system_prompt', kind='used', tokens=2700),
        ], memoryFiles=[dict(path='/work/private.md', type='Project', tokens=13)])
        self.assertEqual(self.events[-1][0], 'context_usage')
        usage = self.events[-1][1]['contextUsage']
        self.assertEqual((usage['usedTokens'], usage['windowTokens'], usage['modelWindowTokens'], usage['percent']),
                         (85000, 1000000, 1000000, 9))
        self.assertEqual(usage['breakdown']['groups'], dict(tools=14857, messages=449,
                                                           memory=13, skills=2147, system=2700))
        self.assertEqual(usage['breakdown']['files'], [dict(name='private.md', scope='project', tokens=13)])

    def test_bad_or_absent_breakdown_does_not_replace_counts_or_publish_unsanitized_strings(self):
        fields = dict(totalTokens=37, maxTokens=100, categories=[
            None, dict(name='secret', tokens=3), dict(id=[], tokens=18), dict(id='messages', tokens=False),
            dict(id='messages', tokens=-1), dict(id='mcp_tools', tokens=30, isDeferred=True)],
            memoryFiles=[{}, dict(path='private\ntext.md', tokens=4), dict(path='body text', tokens=5),
                         dict(path='file.md', tokens=True), dict(path='malformed\u202e.md', tokens=5)])
        self.assertEqual(reported_usage(fields), dict(usedTokens=37, windowTokens=100, percent=37))
        fields['memoryFiles'] = [dict(path='a/file.md', type='sensitive', tokens=8)] * 1000
        result = reported_usage(fields)['breakdown']
        self.assertTrue(result['limited'])
        self.assertEqual(len(result['files']), 32)
        self.assertEqual(result['files'][0], dict(name='file.md', scope='unknown', tokens=8))

    def start_turn(self, prompt):
        self.bridge.busy = False
        with patch('local_app.bridge.threading.Thread'):
            self.bridge.send(prompt)
        self.bridge._turn_submitted = True
        self.bridge._tool_activity_run_id = 'current-run'

    def test_workspace_context_command_uses_actual_report_not_suffix_or_category_totals(self):
        text = ('## Context Usage\n\n**Model:** Example-Latest[1m]  \n\n**Tokens:** 16.7k / 220k (8%)\n\n'
                'Estimated usage by category\nFree space 174.3k\nAutocompact buffer 29k')
        for source in ('assistant', 'result', 'both', 'stdout'):
            with self.subTest(source=source):
                self.start_turn('/context')
                if source in ('assistant', 'both'):
                    self.frame('assistant', message={'model': '<synthetic>', 'content': [{'type': 'text', 'text': text}]})
                if source == 'stdout':
                    self.frame('user', message={'content': '<local-command-stdout>' + text + '</local-command-stdout>'})
                with patch.object(self.bridge, '_write') as write:
                    usage = self.result({'Example-Latest': {'contextWindow': 1000000}},
                                        result=text if source in ('result', 'both') else '')
                    self.assertEqual(usage, dict(usedTokens=16700, windowTokens=220000,
                                                 modelWindowTokens=1000000, percent=2, estimated=True))
                    write.assert_not_called()
                self.assertIsNone(self.bridge._context_sample)
                self.assertFalse(self.bridge._context_command)

    def test_text_report_requires_one_matching_model_to_override_usage_basis(self):
        for name, models in [
            ('Example-Latest[1m]', {}),
            ('Example-Latest[1m]', {'other': 1000000}),
            ('Example-Latest[1m]', {'Example-Latest[200k]': 400000}),
            ('Example-Latest[1m]', {'Example-Latest': 1000000, 'EXAMPLE-LATEST': 800000}),
            ('', {'Example-Latest': 1000000}),
        ]:
            with self.subTest(name=name, models=models):
                self.start_turn('/context')
                model = f'Model: {name}\n' if name else ''
                text = f'Context Usage\n{model}Tokens: 16.7k / 220k (8%)'
                usage = self.result({key: {'contextWindow': value} for key, value in models.items()}, result=text)
                self.assertEqual(usage, dict(usedTokens=16700, windowTokens=220000, percent=8, estimated=True))

    def test_split_command_body_and_wrapped_user_blocks(self):
        for role in ('assistant', 'user'):
            self.start_turn('/context')
            text = '## Context Usage\n**Tokens:** 3k / 5k (60%)'
            if role == 'user':
                text = '<local-command-stdout>' + text + '</local-command-stdout>'
            self.frame(role, message={'content': [{'type': 'text', 'text': t} for t in (text[:24], text[24:])]})
            self.assertEqual(self.result({})['percent'], 60)

    def test_report_does_not_override_native_totals_or_change_another_turn(self):
        text = 'Context Usage\nModel: Example\nTokens: 1.25M / 2.5M (50%)'
        self.start_turn('/context')
        self.frame('assistant', message={'content': [{'type': 'text', 'text': text}]})
        fields = dict(contextUsage={'totalTokens': 1250123, 'maxTokens': 2500000})
        self.assertEqual(self.result({}, result=text, **fields),
                         dict(usedTokens=1250123, windowTokens=2500000, percent=50))
        for prompt in ('Show /context', '/context is a command', 'hello', '/compact'):
            self.start_turn(prompt)
            self.frame('assistant', message={'content': [{'type': 'text', 'text': text}]})
            self.assertIsNone(self.result({}, result=text))
        self.start_turn('/context')
        for excluded in [dict(isReplay=True), dict(parent_tool_use_id='worker'), dict(session_id=str(uuid.uuid4()))]:
            self.frame('assistant', message={'content': [{'type': 'text', 'text': text}]}, **excluded)
        self.assertIsNone(self.result({}))
        self.start_turn('/context')
        self.assertIsNone(self.result({}, result=text, session_id=str(uuid.uuid4())))

    def test_model_case_and_optional_suffix_only_when_unambiguous(self):
        for name, models, window in [
            ('Example[1m]', {'example': 220000, 'other': 900000}, 220000),
            ('example', {'Example [2M]': 64000}, 64000),
            ('example', {'example': 80000, 'EXAMPLE[1M]': 30000}, 80000),
            ('example', {'Example[1m]': 220000, 'Example[200k]': 50000}, None),
            ('example[1m]', {'Example[200k]': 50000}, None),
            ('example[1m]', {'different': 1000000}, None),
            ('example[1m]', {}, None),
        ]:
            with self.subTest(name=name, models=models):
                self.bridge.busy = True
                self.frame('assistant', message=self.message({'input_tokens': 16700}, model=name))
                result = self.result({k: {'contextWindow': v} for k,v in models.items()})
                self.assertEqual(result and result['windowTokens'], window)

    def test_missing_window_or_count_can_receive_first_summary_after_completion(self):
        bridge = self.bridge
        bridge._context_summary_enabled = bridge._initialized = True
        for tokens in ({'input_tokens': 16700}, None):
            self.start_turn('question')
            self.frame('assistant', message=self.message(tokens, model='Example[1m]'))
            with patch.object(bridge, '_write') as write:
                self.assertIsNone(self.result({'unrelated': {'contextWindow': 999999}}))
                self.assertTrue(self.events[-1][1]['contextPending'])
                write.assert_called_once()
                request = write.call_args.args[0]
                self.assertEqual(request['request'], {'subtype': 'get_context_usage', 'detail': 'summary'})
            self.assertFalse(bridge.busy or bridge._control_active or bridge._control_waiters)
            self.reply(request['request_id'], model='example', totalTokens=16700, maxTokens=220000)
            self.assertEqual(self.events[-1], ('context_usage', dict(sessionId=self.session, runId='current-run',
                             contextUsage=dict(usedTokens=16700, windowTokens=220000, percent=8))))

    def test_zero_provider_usage_can_be_replaced_by_first_positive_summary(self):
        self.bridge._context_summary_enabled = self.bridge._initialized = True
        for total in (0, 16700):
            with self.subTest(total=total):
                self.start_turn('question')
                self.frame('assistant', message=self.message({'input_tokens': 0, 'cache_read_input_tokens': 0,
                                                              'cache_creation_input_tokens': 0, 'output_tokens': 50}))
                with patch.object(self.bridge, '_write') as write:
                    self.assertIsNone(self.result({'gateway-model': {'contextWindow': 1000000}}))
                    self.assertTrue(self.events[-1][1]['contextPending'])
                    write.assert_called_once()
                self.reply(write.call_args.args[0]['request_id'], totalTokens=total, maxTokens=220000)
                if total:
                    self.assertEqual(self.events[-1][0], 'context_usage')
                    self.assertEqual(self.events[-1][1]['contextUsage'],
                                     dict(usedTokens=16700, windowTokens=220000, modelWindowTokens=1000000, percent=2))
                else:
                    self.assertEqual(self.events[-1][0], 'context_unavailable')
                    self.assertFalse(self.events[-1][1].get('contextUsage'))

    def test_no_initial_summary_on_wrong_model_count_compaction_or_stale_turn(self):
        bridge = self.bridge
        bridge._context_summary_enabled = bridge._initialized = True
        for action in ('wrong', 'count', 'compaction', 'new-turn', 'fallback'):
            self.start_turn('question')
            self.frame('assistant', message=self.message({'input_tokens': 16700}, model='Example[1m]'))
            with patch.object(bridge, '_write') as write:
                self.assertIsNone(self.result({}))
                request = write.call_args.args[0]
            if action == 'compaction':
                self.frame('system', subtype='compact_boundary')
            if action == 'fallback':
                self.frame('system', subtype='model_fallback')
            if action == 'new-turn':
                self.start_turn('next')
            self.reply(request['request_id'], model='other' if action == 'wrong' else 'example',
                       totalTokens=42 if action == 'count' else 16700, maxTokens=220000)
            self.assertNotIn('context_usage', [k for k, _ in self.events])

    def test_live_gateway_summary_is_self_contained_across_turns(self):
        bridge = self.bridge
        self.assertFalse(bridge._context_summary_enabled)
        self.frame('control_response', response=dict(request_id=bridge.initialize_id,
                                                    subtype='success', response={}))
        for n, count in enumerate((0, 16323, None, None)):
            self.start_turn('ordinary question')
            self.frame('system', subtype='init', model='test-gateway[1m]', claude_code_version='2.1.346')
            self.assertTrue(bridge._context_summary_enabled)
            if count is not None:
                self.frame('assistant', message=self.message({'input_tokens': count}, model='internal-v3'))
            if n == 3:
                self.frame('assistant', message=dict(content=[dict(type='text', text='answer')]))
            with patch.object(bridge, '_write') as write:
                self.assertIsNone(self.result({'test-gateway': {'contextWindow': 1000000}}, result='' if n == 3 else 'answer'))
                self.assertTrue(self.events[-1][1]['contextPending'])
                write.assert_called_once()
                request = write.call_args.args[0]
                self.assertEqual(request['request'], {'subtype': 'get_context_usage', 'detail': 'summary'})
            self.reply(request['request_id'], totalTokens=16700+n, maxTokens=220000, model='Test-Gateway')
            self.assertEqual(self.events[-1], ('context_usage', dict(sessionId=self.session, runId='current-run',
                             contextUsage=dict(usedTokens=16700+n, windowTokens=220000, modelWindowTokens=1000000, percent=2))))
            self.assertIsNone(bridge._context_request)

    def test_first_summary_uses_only_this_turns_confirmed_model_limit(self):
        b = self.bridge
        b._context_summary_enabled = b._initialized = True
        b.model = 'custom'
        b.available_models = [dict(value='custom', resolvedModel='gateway')]
        for source, windows, expected in [
            ('gateway', {'worker': 2000000, 'custom': 512000}, 512000),
            ('custom', {'gateway': 1000000}, 1000000),
            ('gateway', {'gateway': 220000}, None),
            ('gateway', {'gateway': '1000000'}, None),
            ('gateway', {'gateway[1m]': 1000000, 'gateway[500k]': 500000}, None),
            ('gateway[500k]', {'gateway[1m]': 1000000}, None),
            ('gateway', {'worker': 1000000}, None),
        ]:
            with self.subTest(source=source, windows=windows):
                self.start_turn('ordinary question')
                self.frame('assistant', message=self.message(None, model='internal-v3'))
                with patch.object(b, '_write') as write:
                    self.frame('result', model_usage={k: dict(context_window=v) for k, v in windows.items()})
                    self.assertTrue(self.events[-1][1]['contextPending'])
                    write.assert_called_once()
                self.reply(write.call_args.args[0]['request_id'], model=source, totalTokens=198000, maxTokens=220000)
                event, data = self.events[-1]
                self.assertEqual(event, 'context_usage')
                self.assertNotIn('previousUsedTokens', data)
                self.assertEqual(data['contextUsage'].get('modelWindowTokens'), expected)
                self.assertEqual(data['contextUsage']['percent'], {None: 90, 512000: 39, 1000000: 20}[expected])

    def test_pending_limit_cannot_cross_explicit_variants_through_a_short_name(self):
        b = self.bridge
        b._context_summary_enabled = b._initialized = True
        for active, resolved, source in [('gateway', 'gateway', 'gateway[500k]'),
                                         ('gateway', 'gateway[1m]', 'gateway[500k]'),
                                         ('gateway[500k]', None, 'gateway')]:
            with self.subTest(active=active, resolved=resolved, source=source):
                b.model = active
                b.available_models = [dict(value=active, resolvedModel=resolved)] if resolved else []
                self.start_turn('ordinary question')
                self.frame('assistant', message=self.message({'input_tokens': 0}, model='gateway'))
                with patch.object(b, '_write') as write:
                    self.assertIsNone(self.result({'gateway[1m]': {'contextWindow': 1000000}}))
                self.reply(write.call_args.args[0]['request_id'], model=source, totalTokens=16700, maxTokens=220000)
                self.assertEqual(self.events[-1][1]['contextUsage'], dict(usedTokens=16700, windowTokens=220000, percent=8))

    def test_inline_full_limit_survives_missing_count_but_does_not_override_controller_model(self):
        b = self.bridge
        b._context_summary_enabled = b._initialized = True
        b.model = 'gateway'
        for source, expected in [('gateway', None), ('backend', 1000000)]:
            self.start_turn('question')
            self.frame('assistant', message=self.message({'context_window': 1000000}, model='backend'))
            with patch.object(b, '_write') as write:
                self.assertIsNone(self.result({}))
            self.reply(write.call_args.args[0]['request_id'], model=source, maxTokens=220000)
            self.assertEqual(self.events[-1][1]['contextUsage'].get('modelWindowTokens'), expected)

    def test_controller_alias_is_explicit_and_model_switch_invalidates_reading(self):
        b = self.bridge
        b._context_summary_enabled = b._initialized = True
        b.available_models = [dict(value='custom', resolvedModel='gateway[1m]')]
        for mode in ('exact', 'other', 'ambiguous', 'switched', 'wrong-suffix'):
            b.model = 'custom'
            self.start_turn('answer')
            self.frame('assistant', message=self.message({'input_tokens': 0}, model='internal-v3'))
            with patch.object(b, '_write') as write:
                self.result({})
            if mode == 'switched':
                b.model = 'changed'
            if mode == 'ambiguous':
                b.available_models.append(dict(value='custom', resolvedModel='another'))
            self.reply(write.call_args.args[0]['request_id'],
                       model={'other':'other', 'wrong-suffix':'gateway[200k]'}.get(mode, 'gateway'))
            if mode == 'ambiguous':
                b.available_models.pop()
            expected = 'context_usage' if mode == 'exact' else 'result' if mode == 'switched' else 'context_unavailable'
            self.assertEqual(self.events[-1][0], expected, mode)

    def test_transient_or_invalid_summary_releases_pending_and_next_turn_can_retry(self):
        b = self.bridge
        b._context_summary_enabled = b._initialized = True
        b.model = 'gateway-model'
        for mode in ('broken-pipe', 'temporary-error', 'malformed', 'recovered'):
            self.start_turn('ordinary')
            self.frame('assistant', message=self.message(None))
            with patch.object(b, '_write', side_effect=BrokenPipeError if mode == 'broken-pipe' else None) as write:
                self.assertIsNone(self.result({}))
            rid = write.call_args.args[0]['request_id']
            if mode == 'temporary-error':
                self.frame('control_response', response=dict(request_id=rid, subtype='error', error='busy'))
            elif mode == 'malformed':
                self.reply(rid, totalTokens=0)
            elif mode == 'recovered':
                self.reply(rid)
                self.assertEqual(self.events[-1][0], 'context_usage')
                return
            self.assertEqual(self.events[-1], ('context_unavailable', dict(runId='current-run', sessionId=self.session)))
            self.assertIsNone(b._context_request)
            self.assertTrue(b._context_summary_enabled)

    def test_recent_versions_and_wrapper_fallback_only_from_live_init(self):
        for version in ('2.1.306', '2.1.318 (Claude Code)', '2.1.346', 'v2.2.0+vendor', '3.0.1'):
            self.assertTrue(supports_summary(version), version)
        for exclusion in (dict(isReplay=True), dict(parent_tool_use_id='other')):
            self.frame('system', subtype='init', model='model', claude_code_version='2.1.346', **exclusion)
            self.assertFalse(self.bridge._context_summary_enabled)
        self.frame('system', subtype='init', model='model', claude_code_version='2.1.306')
        self.assertTrue(self.bridge._context_summary_enabled)

    def test_direct_message_window_survives_matching_stream_delta_without_controller(self):
        self.start_turn('question')
        self.frame('stream_event', event={'type':'message_start',
            'message': self.message(dict(input_tokens=0, context_window=220000))})
        self.frame('stream_event', event=dict(type='message_delta', usage=dict(input_tokens=16700)))
        self.frame('assistant', message=self.message(dict(input_tokens=0)))
        self.assertEqual(self.result({}), dict(usedTokens=16700, windowTokens=220000, percent=8))

    def test_text_only_fallback_excludes_commands_and_compaction(self):
        b = self.bridge
        b._context_summary_enabled = b._initialized = True
        b.model = 'gateway-model'
        for prompt in ('/compact', '/clear', '/context', 'ordinary'):
            self.start_turn(prompt)
            if prompt == 'ordinary':
                self.frame('system', subtype='compact_boundary')
            with patch.object(b, '_write') as write:
                self.result({}, result='done')
                write.assert_not_called()

    def test_effective_window_with_full_session_count_replaces_exact_input_reading(self):
        self.start_turn('ordinary question')
        b = self.bridge
        b.model = 'company-latest[1m]'
        b._context_summary_enabled = b._initialized = True
        self.frame('assistant', message=self.message(dict(input_tokens=16323), model='company-latest'))
        with patch.object(b, '_write') as write:
            initial = self.result({b.model: dict(contextWindow=1000000)})
            self.assertEqual(initial['percent'], 2)
        self.reply(write.call_args.args[0]['request_id'], model=b.model, totalTokens=16353, maxTokens=220000)
        self.assertEqual(self.events[-1], ('context_usage', dict(sessionId=self.session, runId='current-run',
                         previousUsedTokens=16323, contextUsage=dict(usedTokens=16353, windowTokens=220000,
                         modelWindowTokens=1000000, percent=2))))

    def request_summary(self):
        bridge = self.bridge
        bridge.busy = bridge._context_summary_enabled = bridge._initialized = True
        bridge._tool_activity_run_id = 'current-run'
        self.frame('assistant', message=self.message({'input_tokens': 85000}))
        with patch.object(bridge, '_write') as write:
            self.assertEqual(self.result({'gateway-model': {'contextWindow': 1000000}})['percent'], 9)
            write.assert_called_once()
            frame = write.call_args.args[0]
            self.assertEqual(frame['request'], {'subtype': 'get_context_usage', 'detail': 'summary'})
            self.assertFalse(bridge.busy or bridge._control_active or bridge._control_waiters)
            return frame['request_id']

    def reply(self, rid, **extra):
        data = dict(totalTokens=85000, maxTokens=400000, model='gateway-model')
        self.frame('control_response', response=dict(request_id=rid, subtype='success', response={**data, **extra}))

    def test_wrong_session_replay_and_child_cannot_consume_summary_request(self):
        rid = self.request_summary()
        response = dict(request_id=rid, subtype='success', response=dict(
            totalTokens=85000, maxTokens=400000, model='gateway-model'))
        for excluded in [dict(isReplay=True), dict(parent_tool_use_id='worker'), dict(session_id=str(uuid.uuid4()))]:
            self.frame('control_response', response=response, **excluded)
            self.assertEqual(self.events[-1][0], 'result')
        self.bridge.handle(dict(type='control_response', response=response))
        self.assertEqual(self.events[-1][0], 'context_usage')

    def test_idle_resume_summary_only_once_after_handshake_without_a_turn(self):
        b = self.bridge
        b.busy = b._turn_submitted = False
        b.model = 'gateway-model'
        b.resume_id = self.session
        b._initialized = True
        self.assertIsNone(b.plan_resume_summary(self.session, 'old-run'))
        b._context_summary_enabled = True
        self.assertIsNone(b.plan_resume_summary('other', 'old-run'))
        with patch.object(b, '_write') as write:
            send = b.plan_resume_summary(self.session, 'old-run')
            write.assert_not_called()
            send()
            write.assert_called_once()
            frame = write.call_args.args[0]
            self.assertEqual(frame['request'], {'subtype':'get_context_usage','detail':'summary'})
        self.reply(frame['request_id'], totalTokens=16700, maxTokens=220000)
        self.assertEqual(self.events[-1], ('context_usage', dict(sessionId=self.session, runId='old-run',
                         contextUsage=dict(usedTokens=16700, windowTokens=220000, percent=8))))
        self.assertIsNone(b.plan_resume_summary(self.session, 'old-run'))
        self.assertFalse(b.busy or b._control_active or b._control_waiters)

    def test_concurrent_prompt_cancels_planned_resume_summary(self):
        b = self.bridge
        b.busy = b._turn_submitted = False
        b._context_summary_enabled = b._initialized = True
        b.model, b.resume_id = 'gateway-model', self.session
        send = b.plan_resume_summary(self.session, 'old-run')
        b._turn_epoch += 1
        with patch.object(b, '_write') as write:
            send()
            write.assert_not_called()

    def test_async_session_window_once_only_after_result(self):
        rid = self.request_summary()
        self.assertEqual(self.events[-1][0], 'result')
        self.reply(rid)
        self.reply(rid)
        self.assertEqual([k for k,d in self.events].count('context_usage'), 1)
        self.assertEqual(self.events[-1], ('context_usage', dict(sessionId=self.session, runId='current-run',
                         contextUsage=dict(usedTokens=85000, windowTokens=400000, modelWindowTokens=1000000, percent=9))))
        self.assertIsNone(self.bridge._context_request)

    def test_unknown_old_controllers_and_stale_or_wrong_readings(self):
        self.assertTrue(supports_summary('2.1.346 (Claude Code)'))
        for version in ('2.1.290', 'unknown', '', None):
            self.assertFalse(supports_summary(version))
        for fields in [dict(model='other'), dict(totalTokens=84000), dict(maxTokens=True),
                       dict(maxTokens=200), dict(maxTokens=1000000), dict(maxTokens=1400000)]:
            self.reply(self.request_summary(), **fields)
        rid = self.request_summary()
        self.bridge._turn_epoch += 1
        self.reply(rid)
        rid = self.request_summary()
        self.frame('control_response', response=dict(request_id=rid, subtype='error', error='unsupported'))
        self.assertFalse(self.bridge._context_summary_enabled)
        self.assertFalse(any(k != 'result' for k, _ in self.events))

    def test_optional_history_failure_does_not_retire_the_reader(self):
        rid = self.request_summary()
        with patch.object(self.bridge, 'emit', side_effect=OSError('disk unavailable')):
            self.reply(rid)
        self.assertIsNone(self.bridge._context_request)
        self.assertFalse(self.bridge.closed)
        self.assertEqual(self.events[-1][0], 'result')

    def test_missing_summary_has_no_blocking_wait_and_failed_transport_keeps_the_reading(self):
        rid = self.request_summary()
        with patch.object(self.bridge, '_send_when_ready'):
            self.bridge.send('another prompt')
        self.reply(rid)
        self.assertIsNone(self.bridge._context_request)
        self.bridge._turn_submitted = True
        self.frame('assistant', message=self.message({'input_tokens': 110}))
        with patch.object(self.bridge, '_write', side_effect=BrokenPipeError):
            self.assertEqual(self.result()['percent'], 11)
        self.assertIsNone(self.bridge._context_request)

    def test_reconnect_and_stale_other_session_result_cannot_publish_previous_usage(self):
        self.frame('assistant', message=self.message({'input_tokens': 800}))
        self.assertIsNone(self.result(session_id=str(uuid.uuid4())))
        self.bridge.busy = False
        self.frame('assistant', message=self.message({'input_tokens': 750}))
        self.bridge.busy = True
        self.assertIsNone(self.result())

    def test_history_saves_only_counts_and_reloads_them_only_with_selected_body(self):
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder))
            item = {'id': str(uuid.uuid4()), 'title': 'task', 'workspace': folder, 'created': 1.0,
                    'sessionId': self.session, 'messages': [],
                    'contextUsage': {'usedTokens': 610, 'windowTokens': 1000, 'percent': 90, 'private': 'omit'}}
            store.save([item], item['id'])
            restored = HistoryStore(Path(folder))
            single, = restored.load(lazy=True)
            self.assertNotIn('contextUsage', single)
            restored.hydrate(single)
            self.assertEqual({'percent': 61, 'usedTokens': 610, 'windowTokens': 1000}, single['contextUsage'])


if __name__ == '__main__':
    unittest.main()
