import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_app.server import Handler, LocalApp


class ContextNoticeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.app = LocalApp(root / 'state', demo=True)
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(root), True)['id']
        self.item = self.app.get(self.sid)

    def usage(self, used):
        self.item['contextUsage'] = {'usedTokens': used, 'windowTokens': 100000, 'percent': 60}

    def post(self, **data):
        handler = SimpleNamespace(server=SimpleNamespace(app=self.app), reply=lambda result: result)
        return Handler.dispatch_post(handler, '/api/session/context-notice', {'id': self.sid, **data})

    def test_exact_threshold_and_busy_states_do_not_consume_notice_or_save(self):
        with patch.object(self.app, 'save') as save:
            self.assertFalse(self.app.claim_context_notice(self.sid)['show'])
            self.usage(60000)
            self.assertFalse(self.app.claim_context_notice(self.sid)['show'])
            self.usage(60001)
            for state in ('running', 'starting', 'approval', 'question', 'stopping', 'error'):
                self.item['state'] = state
                self.assertFalse(self.app.claim_context_notice(self.sid)['show'], state)
            save.assert_not_called()
        self.item['state'] = 'done'
        self.assertTrue(self.app.claim_context_notice(self.sid)['show'])

    def test_auto_compact_limit_does_not_consume_model_notices(self):
        self.item.update(state='done', sessionId='native', lastRunId='one')
        self.item['contextUsage'] = dict(usedTokens=198000, windowTokens=220000, modelWindowTokens=1000000)
        with patch.object(self.app, 'save') as save:
            self.assertFalse(self.post()['show'])
            self.assertFalse(self.post(critical=True, runId='one')['show'])
            save.assert_not_called()
        self.assertEqual(self.app.public(self.item)['contextUsage']['percent'], 20)

        self.item['contextUsage'] = dict(usedTokens=600000, windowTokens=650000, modelWindowTokens=1000000)
        self.assertFalse(self.post()['show'])
        self.item['contextUsage']['usedTokens'] += 1
        self.assertFalse(self.post(critical=True, runId='one')['show'])
        self.assertTrue(self.post(critical=False, runId='one')['show'])
        self.assertFalse(self.post()['show'])

        self.item['contextUsage'] = dict(usedTokens=899999, windowTokens=950000, modelWindowTokens=1000000)
        self.assertFalse(self.post()['show'])
        self.item['contextUsage']['usedTokens'] += 1
        self.assertTrue(self.post(critical=True, runId='one')['show'])
        self.assertFalse(self.post()['show'])

    def test_invalid_model_capacity_falls_back_to_session_window(self):
        self.item['contextUsage'] = dict(usedTokens=198000, windowTokens=220000, modelWindowTokens='1000000')
        self.assertTrue(self.post()['contextCriticalNoticeShown'])

    def test_concurrent_views_get_one_notice_and_no_replay_after_restart(self):
        self.usage(60001)
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(self.app.claim_context_notice, [self.sid] * 4))
        self.assertEqual(sum(reply['show'] for reply in replies), 1)
        self.assertTrue(self.app.public(self.item)['contextNoticeShown'])
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        restored = restarted.get(self.sid)
        self.assertTrue(restarted.public(restored)['contextNoticeShown'])
        with patch.object(restarted, 'save') as save:
            self.assertFalse(restarted.claim_context_notice(self.sid)['show'])
            save.assert_not_called()

    def test_failed_save_can_retry_and_other_task_is_independent(self):
        self.usage(60001)
        with patch.object(self.app, 'save', side_effect=OSError('fixture')):
            with self.assertRaises(OSError):
                self.app.claim_context_notice(self.sid)
        self.assertFalse(self.app.public(self.item)['contextNoticeShown'])
        self.assertTrue(self.app.claim_context_notice(self.sid)['show'])
        other = self.app.create(self.item['workspace'], True)['id']
        self.app.get(other)['contextUsage'] = dict(self.item['contextUsage'])
        self.assertTrue(self.app.claim_context_notice(other)['show'])

    def test_critical_has_one_claim_after_advisory_and_persists_across_restart(self):
        self.item.update(sessionId='native', lastRunId='first')
        self.usage(89999)  # Rounded display alone cannot claim a critical warning.
        self.assertFalse(self.post(critical=True, runId='first')['show'])
        self.assertEqual(self.post(critical=False, runId='first'), {'show': True, 'contextNoticeShown': True})
        self.item['lastRunId'] = 'next'
        self.usage(90000)
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _: self.post(critical=True, runId='next'), range(4)))
        self.assertEqual(sum(reply['show'] for reply in replies), 1)
        self.assertTrue(all(r['contextCriticalNoticeShown'] and r['contextNoticeShown'] for r in replies))
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        restored = restarted.public(restarted.get(self.sid))
        self.assertTrue(restored['contextNoticeShown'])
        self.assertTrue(restored['contextCriticalNoticeShown'])
        self.assertEqual(restored['contextUsage']['usedTokens'], 90000)
        with patch.object(restarted, 'save') as save:
            self.assertFalse(restarted.claim_context_notice(self.sid)['show'])
            save.assert_not_called()

    def test_direct_critical_supersedes_advisory_without_altering_receipt(self):
        self.item['resultReceipt'] = {'runId': 'receipt', 'revision': 3, 'seenRevision': 2}
        before = self.app.public(self.item)['resultReceipt'].copy()
        self.usage(100000)
        self.assertEqual(self.post(critical=True, runId=None),
                         {'show': True, 'contextNoticeShown': True, 'contextCriticalNoticeShown': True})
        self.usage(70000)
        self.assertFalse(self.post(critical=False, runId=None)['show'])
        self.assertEqual(self.app.public(self.item)['resultReceipt'], before)

    def test_stale_claim_bad_measurement_and_chat_do_not_consume_warning(self):
        self.item['lastRunId'] = 'current'
        self.usage(92000)
        with patch.object(self.app, 'save') as save:
            self.assertFalse(self.post(critical=True, runId='older')['show'])
            self.assertFalse(self.post(critical=False, runId='current')['show'])
            for bad in ({'critical': True}, {'critical': 1, 'runId': 'current'},
                        {'critical': True, 'runId': []}, {'critical': True, 'runId': 'current', 'extra': 1}):
                with self.assertRaises(ValueError):
                    self.post(**bad)
            for used in (100001, True, 90000.0):
                self.usage(used)
                self.assertFalse(self.post()['show'])
            save.assert_not_called()
        chat = self.app.create(kind='chat')['id']
        self.app.get(chat)['contextUsage'] = {'usedTokens': 90, 'windowTokens': 100}
        with self.assertRaises(ValueError):
            self.app.claim_context_notice(chat)
        self.usage(95000)
        self.assertTrue(self.post(critical=True, runId='current')['show'])

    def test_failed_critical_save_rolls_back_only_new_flags(self):
        for earlier in (False, True):
            if earlier:
                self.usage(80000)
                self.assertTrue(self.post()['show'])
            self.usage(99000)
            with patch.object(self.app, 'save', side_effect=OSError('fixture')):
                with self.assertRaises(OSError):
                    self.post(critical=True, runId=None)
            public = self.app.public(self.item)
            self.assertEqual(public['contextNoticeShown'], earlier)
            self.assertFalse(public['contextCriticalNoticeShown'])
        self.assertTrue(self.post(critical=True, runId=None)['show'])

    def test_compact_result_without_usage_keeps_boundary_and_discards_old_reading(self):
        self.item.update(state='running', sessionId='native', lastRunId='compact')
        self.item['messages'] = [{'role': 'user', 'text': '/compact', 'runId': 'compact'}]
        self.usage(94000)
        self.app.emit(self.sid, 'result', {'sessionId': 'native', 'contextCompacted': True})
        self.assertIsNone(self.app.public(self.item)['contextUsage'])
        result = self.item['events'][-1]
        self.assertEqual(result['type'], 'result')
        self.assertTrue(result['data']['contextCompacted'])
        self.assertIsNone(result['data']['contextUsage'])
        self.assertFalse(self.post(critical=True, runId='compact')['show'])
        self.assertIs(self.app.public(self.item)['contextCompacted'], True)
        self.assertNotIn('contextCompacted', self.app.bootstrap()['sessions'][0])
        snapshot = self.app.poll_events(self.sid, self.item['seq'] + 1, timeout=0)['recovery']['session']
        self.assertIs(snapshot['contextCompacted'], True)
        self.assertEqual(snapshot['lastRunId'], 'compact')
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        loaded = restarted.get(self.sid)
        self.assertIs(restarted.public(loaded)['contextCompacted'], True)
        loaded['lastRunId'] = 'another'
        self.assertNotIn('contextCompacted', restarted.public(loaded))
        loaded.update(lastRunId='compact', sessionId='another-session')
        self.assertNotIn('contextCompacted', restarted.public(loaded))

    def test_auto_compaction_is_only_a_detail_of_the_current_boundary(self):
        self.item.update(state='running', sessionId='native', lastRunId='compact')
        self.app.emit(self.sid, 'result', dict(sessionId='native', contextCompacted=True, contextAutoCompacted=True))
        self.assertEqual(self.item['contextCompaction'], dict(sessionId='native', runId='compact', auto=True))
        self.assertNotIn('contextAutoCompacted', self.item)
        self.assertNotIn('contextAutoCompacted', self.app.bootstrap()['sessions'][0])
        snapshot = self.app.poll_events(self.sid, self.item['seq'] + 1, timeout=0)['recovery']['session']
        for output in (self.item['events'][-1]['data'], snapshot, self.app.public(self.item)):
            self.assertIs(output['contextCompacted'], True)
            self.assertIs(output['contextAutoCompacted'], True)
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        loaded = restarted.get(self.sid)
        self.assertIs(restarted.public(loaded)['contextAutoCompacted'], True)
        loaded['lastRunId'] = 'next'
        self.assertNotIn('contextAutoCompacted', restarted.public(loaded))
        loaded.update(lastRunId='compact', sessionId='another')
        self.assertNotIn('contextAutoCompacted', restarted.public(loaded))
        self.app.emit(self.sid, 'status', {'state': 'starting'})
        self.assertNotIn('contextCompaction', self.item)
        self.assertNotIn('contextAutoCompacted', self.app.public(self.item))

    def test_spoofed_auto_compaction_does_not_survive_projection_or_result(self):
        self.item.update(state='done', sessionId='native', lastRunId='compact', contextAutoCompacted=True,
                         contextCompaction=dict(runId='compact', sessionId='native', auto=1, trigger='auto'))
        self.assertNotIn('contextAutoCompacted', self.app.public(self.item))
        for fields in ({'contextAutoCompacted': True}, {'contextCompacted': True, 'contextAutoCompacted': 1},
                       {'contextCompacted': True, 'contextAutoCompacted': True, 'runId': 'old'},
                       {'contextCompacted': True, 'contextAutoCompacted': True, 'sessionId': 'other'}):
            self.app.emit(self.sid, 'result', {'sessionId': 'native', **fields})
            self.assertNotIn('contextAutoCompacted', self.item['events'][-1]['data'])
            self.assertNotIn('contextAutoCompacted', self.app.public(self.item))

    def test_unconfirmed_and_unrelated_results_cannot_keep_completion(self):
        self.item.update(state='running', sessionId='native', lastRunId='compact')
        self.item['messages'] = [{'role': 'user', 'text': '/compact', 'runId': 'compact'}]
        self.app.emit(self.sid, 'result', {'sessionId': 'native', 'contextCompacted': True})
        for fields in ({}, {'contextCompacted': 1}, {'contextCompacted': True, 'runId': 'old'},
                       {'contextCompacted': True, 'sessionId': 'other'}):
            self.app.emit(self.sid, 'result', {'sessionId': 'native', **fields})
            self.assertNotIn('contextCompacted', self.app.public(self.item))
            self.assertNotIn('contextCompacted', self.item['events'][-1]['data'])
        chat = self.app.create(kind='chat')['id']
        entry = self.app.get(chat)
        entry.update(state='running', sessionId='chat', lastRunId='chat-run')
        self.app.emit(chat, 'result', {'sessionId': 'chat', 'contextCompacted': True})
        self.assertNotIn('contextCompacted', self.app.public(entry))
        self.assertNotIn('contextCompacted', entry['events'][-1]['data'])

    def test_rearm_only_after_confirmed_compact_or_clear(self):
        self.item.update(state='done', sessionId='native', lastRunId='first')
        self.usage(95000)
        self.assertTrue(self.post(critical=True, runId='first')['show'])
        for data in ({}, dict(contextCompacted=True, runId='old')):
            self.app.emit(self.sid, 'result', dict(sessionId='native', **data))
            self.assertTrue(self.item['contextCriticalNoticeShown'])
        self.item.update(state='running', lastRunId='auto-compact')
        self.app.emit(self.sid, 'result', dict(sessionId='native', contextCompacted=True))
        self.assertFalse(self.app.public(self.item)['contextNoticeShown'])
        self.usage(91000)
        self.assertTrue(self.post(critical=True, runId='auto-compact')['show'])
        self.item.update(state='running', lastRunId='clear')
        self.app.emit(self.sid, 'conversation_reset', {
            'sessionId': 'native', 'trigger': 'clear', 'conversationId': 'a' * 8 + '-aaaa-aaaa-aaaa-' + 'a' * 12})
        self.assertFalse(self.app.public(self.item)['contextCriticalNoticeShown'])
        self.assertFalse(self.app.public(self.item)['contextNoticeShown'])

    def test_live_breakdown_expires_on_reconnect_and_never_enters_saved_history(self):
        self.item.update(state='running', sessionId='native', lastRunId='turn', trusted=True)
        self.app.emit(self.sid, 'result', dict(sessionId='native',
                      contextUsage=dict(usedTokens=500, windowTokens=1000)))
        details = dict(groups=dict(tools=450, secret=13),
                       files=[dict(name='fixture-only.md', scope='project', tokens=5, body='hidden')])
        update = dict(runId='turn', sessionId='native', contextUsage=dict(
            usedTokens=500, windowTokens=1000, modelWindowTokens=1000, breakdown=details))
        self.app.emit(self.sid, 'context_usage', dict(update, runId='older'))
        self.assertNotIn('breakdown', self.item['contextUsage'])
        self.app.emit(self.sid, 'context_usage', update)
        event = self.item['events'][-1]['data']['contextUsage']
        self.assertEqual(event['breakdown'], dict(groups=dict(tools=450), files=[
            dict(name='fixture-only.md', scope='project', tokens=5)]))
        self.assertNotIn('breakdown', self.app.public(self.item)['contextUsage'])  # disconnected
        self.assertTrue(self.app._progress_history.flush())
        path = self.app.state / 'history-sessions' / (self.sid + '.json')
        self.assertNotIn('fixture-only', path.read_text(encoding='utf-8'))
        self.app.emit(self.sid, 'connected', dict(sessionId='native', model='sample'))
        self.assertNotIn('breakdown', self.item['contextUsage'])
        self.assertNotIn('breakdown', event)
        self.assertEqual(self.item['contextUsage']['percent'], 50)

    def test_async_measurement_persists_and_cannot_reopen_a_previous_turn(self):
        self.item.update(state='running', sessionId='native', lastRunId='new')
        self.app.emit(self.sid, 'result', dict(sessionId='native',
                      contextUsage=dict(usedTokens=360000, windowTokens=1000000)))
        update = dict(runId='new', sessionId='native', contextUsage=dict(
                      usedTokens=360000, windowTokens=400000, modelWindowTokens=1000000))
        for fields in (dict(runId='old'), dict(sessionId='other'), dict(contextUsage={})):
            self.app.emit(self.sid, 'context_usage', {**update, **fields})
        self.assertEqual(self.item['contextUsage']['percent'], 36)
        self.app.emit(self.sid, 'context_usage', update)
        self.assertEqual(self.item['contextUsage']['percent'], 36)
        self.assertEqual(self.item['contextUsage']['windowTokens'], 400000)
        self.assertFalse(self.post(critical=True, runId='new')['show'])
        self.assertFalse(self.post()['show'])
        # With no warning to persist, normal history batching saves the refinement.
        self.assertTrue(self.app._progress_history.flush())
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.public(restarted.get(self.sid))['contextUsage'],
                         dict(usedTokens=360000, windowTokens=400000, modelWindowTokens=1000000, percent=36))
        self.app.emit(self.sid, 'model_changed', {'model': 'another'})
        self.app.emit(self.sid, 'context_usage', update)
        self.assertIsNone(self.app.public(self.item)['contextUsage'])

    def test_refinement_with_distinct_session_total_only_replaces_exact_provisional_reading(self):
        self.item.update(state='running', sessionId='native', lastRunId='new')
        self.app.emit(self.sid, 'result', dict(sessionId='native',
                      contextUsage=dict(usedTokens=16323, windowTokens=1000000)))
        update = dict(runId='new', sessionId='native', contextUsage=dict(
                      usedTokens=16353, windowTokens=220000, modelWindowTokens=1000000))
        seq = self.item['seq']
        for expected in (None, '16323', 16200, True):
            self.app.emit(self.sid, 'context_usage', dict(update, previousUsedTokens=expected))
        self.app.emit(self.sid, 'context_usage', update)
        self.assertEqual(self.item['seq'], seq)
        self.app.emit(self.sid, 'context_usage', dict(update, previousUsedTokens=16323))
        self.assertEqual(self.item['contextUsage']['percent'], 2)
        self.assertEqual(self.item['events'][-1]['data']['previousUsedTokens'], 16323)
        self.app.emit(self.sid, 'context_usage', dict(update, previousUsedTokens=16323))
        self.assertEqual(self.item['seq'], seq + 1)

    def test_reconnected_idle_reading_needs_matching_session_run_and_grant(self):
        self.item.update(state='idle', sessionId='native', lastRunId='original')
        data = dict(runId='original', sessionId='native', contextUsage=dict(usedTokens=16700, windowTokens=220000))
        self.app.emit(self.sid, 'context_usage', data)
        self.assertIsNone(self.item.get('contextUsage'))
        self.app.emit(self.sid, 'connected', dict(sessionId='native', model='sample', contextPending=True))
        self.assertTrue(self.app.public(self.item)['contextPending'])
        self.assertNotIn('contextPending', self.item['connection'])
        self.app.emit(self.sid, 'context_usage', dict(data, runId='old'))
        self.app.emit(self.sid, 'context_usage', dict(data, sessionId='other'))
        self.assertIsNone(self.item.get('contextUsage'))
        self.app.emit(self.sid, 'context_usage', data)
        self.assertEqual(self.item['contextUsage']['percent'], 8)
        self.assertFalse(self.app.public(self.item)['contextPending'])
        self.app.emit(self.sid, 'connected', dict(sessionId='native', model='sample[1m]'))
        self.assertEqual(self.item['contextUsage']['percent'], 8)
        self.assertEqual(self.item['events'][-1]['data']['contextUsage']['percent'], 8)
        self.app.emit(self.sid, 'connected', dict(sessionId='native', model='another'))
        self.assertIsNone(self.item.get('contextUsage'))
        self.app.save(self.sid)
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        self.assertTrue(restarted.get(self.sid).get('_contextInvalidated'))

    def test_failed_lookup_only_releases_the_matching_grant_and_never_erases_a_reading(self):
        self.item.update(state='running', sessionId='native', lastRunId='new')
        self.app.emit(self.sid, 'result', dict(sessionId='native', contextPending=True))
        update = dict(runId='new', sessionId='native')
        self.app.emit(self.sid, 'context_unavailable', dict(update, runId='old'))
        self.app.emit(self.sid, 'context_unavailable', dict(update, sessionId='other'))
        self.assertTrue(self.app.public(self.item)['contextPending'])
        self.app.emit(self.sid, 'context_unavailable', dict(update, error='private'))
        self.assertEqual(self.item['events'][-1]['data'], update)
        self.assertFalse(self.app.public(self.item)['contextPending'])
        self.assertEqual(self.item['state'], 'done')
        self.usage(61000)
        seq = self.item['seq']
        self.app.emit(self.sid, 'context_unavailable', update)
        self.assertEqual(self.item['seq'], seq)
        self.assertEqual(self.item['contextUsage']['usedTokens'], 61000)

    def test_silent_controller_does_not_prevent_history_recovery_indefinitely(self):
        self.item.update(state='running', sessionId='native', lastRunId='new')
        self.app.emit(self.sid, 'result', dict(sessionId='native', contextPending=True))
        self.assertTrue(self.app.public(self.item)['contextPending'])
        with patch('local_app.server.time.monotonic', return_value=float('inf')):
            self.assertFalse(self.app.public(self.item)['contextPending'])
            self.app.emit(self.sid, 'context_usage', dict(runId='new', sessionId='native',
                          contextUsage=dict(usedTokens=15000, windowTokens=220000)))
            self.assertIsNone(self.item.get('contextUsage'))

    def test_pending_first_measurement_survives_view_recovery_but_not_restart(self):
        self.item.update(state='running', sessionId='native', lastRunId='new')
        self.app.emit(self.sid, 'result', dict(sessionId='native', contextUsage=None, contextPending=True))
        result = self.item['events'][-1]['data']
        self.assertIs(result['contextPending'], True)
        self.assertIsNone(result['contextUsage'])
        snapshot = self.app.poll_events(self.sid, self.item['seq'] + 1, timeout=0)['recovery']['session']
        self.assertIs(snapshot['contextPending'], True)
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        self.assertFalse(restarted.public(restarted.get(self.sid)).get('contextPending'))
        update = dict(runId='new', sessionId='native', contextUsage=dict(usedTokens=16700, windowTokens=220000))
        for fields in (dict(runId='old'), dict(sessionId='other'), dict(contextUsage={})):
            self.app.emit(self.sid, 'context_usage', {**update, **fields})
        self.assertIsNone(self.item['contextUsage'])
        self.app.emit(self.sid, 'context_usage', update)
        self.assertFalse(self.app.public(self.item).get('contextPending'))
        self.assertEqual(self.item['contextUsage'], dict(usedTokens=16700, windowTokens=220000, percent=8))
        # The grant is consumed. A later correction still needs the original
        # input count and the matching model capacity.
        seq = self.item['seq']
        for used, capacity in ((16699, 220000), (16700, 200000), (16700, None)):
            usage = dict(usedTokens=used, windowTokens=180000, modelWindowTokens=capacity)
            self.app.emit(self.sid, 'context_usage', dict(update, contextUsage=usage))
        self.assertEqual(self.item['seq'], seq)

    def test_first_pending_summary_preserves_full_limit_without_premature_notice(self):
        self.item.update(state='running', sessionId='native', lastRunId='new')
        self.app.emit(self.sid, 'result', dict(sessionId='native', contextPending=True))
        counts = dict(usedTokens=198000, windowTokens=220000, modelWindowTokens=1000000)
        self.app.emit(self.sid, 'context_usage', dict(runId='new', sessionId='native', contextUsage=counts))
        self.assertFalse(self.app.public(self.item)['contextPending'])
        self.assertEqual(self.item['contextUsage'], dict(counts, percent=20))
        self.assertFalse(self.post(critical=True, runId='new')['show'])
        self.assertFalse(self.post()['show'])
        self.assertTrue(self.app._progress_history.flush())
        restarted = LocalApp(self.app.state, demo=True)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.public(restarted.get(self.sid))['contextUsage'], dict(counts, percent=20))

    def test_missing_measurement_does_not_accept_unsolicited_or_retired_updates(self):
        update = dict(runId='new', sessionId='native', contextUsage=dict(usedTokens=16700, windowTokens=220000))
        for fields in ({}, dict(contextPending=1), dict(contextPending=True, contextCompacted=True),
                       dict(contextPending=True, runId='old'), dict(contextPending=True, lastRunId='old')):
            self.item.update(state='running', sessionId='native', lastRunId='new')
            self.app.emit(self.sid, 'result', dict(sessionId='native', **fields))
            self.assertNotIn('contextPending', self.item['events'][-1]['data'])
            self.app.emit(self.sid, 'context_usage', update)
            self.assertIsNone(self.item.get('contextUsage'))
        for kind, data in [('model_changed', {'model': 'other'}), ('connected', {'sessionId': 'native'}),
                           ('status', {'state': 'starting'}), ('status', {'state': 'stopped'}),
                           ('error', {'message': 'failed'})]:
            self.item.update(state='running', sessionId='native', lastRunId='new')
            self.app.emit(self.sid, 'result', dict(sessionId='native', contextPending=True))
            self.app.emit(self.sid, kind, data)
            self.assertFalse(self.app.public(self.item).get('contextPending'), kind)
            self.app.emit(self.sid, 'context_usage', update)
            self.assertIsNone(self.item.get('contextUsage'), kind)

    def test_reset_and_next_run_retire_completion(self):
        self.item.update(state='running', sessionId='native', lastRunId='compact')
        self.app.emit(self.sid, 'result', {'sessionId': 'native', 'contextCompacted': True})
        self.item['state'] = 'running'
        self.app.emit(self.sid, 'conversation_reset', {
            'sessionId': 'native', 'trigger': 'clear', 'conversationId': 'a' * 8 + '-aaaa-aaaa-aaaa-' + 'a' * 12})
        self.assertNotIn('contextCompaction', self.item)
        self.app.emit(self.sid, 'connected', {'sessionId': 'native'})
        self.app.emit(self.sid, 'result', {'sessionId': 'native', 'contextCompacted': True})
        self.assertIs(self.app.public(self.item)['contextCompacted'], True)
        self.app.emit(self.sid, 'status', {'state': 'starting'})
        self.assertNotIn('contextCompaction', self.item)
