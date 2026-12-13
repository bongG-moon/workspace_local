from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_app.bridge import ClaudeSession
from local_app.context_usage import supports_summary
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
                             dict(usedTokens=360000, windowTokens=400000, modelWindowTokens=1000000, percent=90))
            write.assert_not_called()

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
                    self.assertEqual(usage, dict(usedTokens=16700, windowTokens=220000, percent=8, estimated=True))
                    write.assert_not_called()
                self.assertIsNone(self.bridge._context_sample)
                self.assertFalse(self.bridge._context_command)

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

    def test_async_session_window_once_only_after_result(self):
        rid = self.request_summary()
        self.assertEqual(self.events[-1][0], 'result')
        self.reply(rid)
        self.reply(rid)
        self.assertEqual([k for k,d in self.events].count('context_usage'), 1)
        self.assertEqual(self.events[-1], ('context_usage', dict(sessionId=self.session, runId='current-run',
                         contextUsage=dict(usedTokens=85000, windowTokens=400000, modelWindowTokens=1000000, percent=21))))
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
