"""Offline trace summaries retain observation boundaries and bounded evidence."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('click_trace_summary', ROOT/'scripts/test-lab/click-diagnostic-r9/summarize.py')
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


def record(kind, qpc=1000000, **values):
    return {'qpc': qpc, 'data': {'kind': kind, **values}}


def native(message, qpc=1000000, layer=2, hwnd=20, pid=2, **values):
    return dict(layer=layer, message=message, qpc=qpc, hwnd=hwnd, pid=pid, tid=3,
                focus=20, capture=20, leftDown=int(message == 0x201), **values)


class ClickTraceSummaryTests(unittest.TestCase):
    def summarize(self, rows, footer=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'trace.jsonl'
            path.write_text('\n'.join(row if isinstance(row, str) else json.dumps(row) for row in rows)+'\n', encoding='utf-8')
            if footer is not None:
                Path(str(path)+'.summary.json').write_text(footer, encoding='utf-8')
            return summary.summarize(path)

    def test_successful_dom_release_without_procedure_release_is_not_loss(self):
        result = self.summarize([
            record('start', pid=1, qpcFrequency=1000000), record('user_mark'),
            record('native', rows=[native(0x201, 990000), native(0x202, 1010000),
                native(0x7, 980000, layer=3, hwnd=21), native(0x7, 980001, layer=4, hwnd=21)]),
            record('web', sentQpc=1020000, receivedQpc=1022000, sample={'now': 5000, 'events': [
                {'kind': 'pointerdown', 'observedMs': 4969}, {'kind': 'pointerup', 'observedMs': 4989},
                {'kind': 'click', 'observedMs': 4989.5}]}),
        ])
        release = next(row for row in result['windowMessageCoverage'] if row['message'] == '0x202')
        self.assertEqual((release['callbackPid'], release['hwnd']), (2, 20))
        self.assertEqual((release['queueRemovedCount'], release['beforeHookCount'], release['afterHookCount']), (1, 0, 0))
        self.assertEqual(result['crossProcessWindowProcedureCoverage'], 'observed_for_listed_messages')
        self.assertEqual(result['releaseDeliveryVerdict'], 'requires_per_input_review_not_counter_subtraction')
        self.assertEqual(result['web']['click'], 1)
        self.assertTrue(any('Successful real SendInput' in text for text in result['coverageWarnings']))
        self.assertNotIn('lostClicks', result)
        self.assertEqual(len(result['markedTimelines'][0]['events']), 7)

    def test_per_window_and_message_coverage_does_not_borrow_another_window_callback(self):
        result = self.summarize([record('start', pid=1, qpcFrequency=1000000), record('native', rows=[
            native(0x202, hwnd=20), native(0x202, hwnd=21, layer=3), native(0x202, hwnd=21, layer=4),
            native(0x201, hwnd=20, layer=3)])])
        rows = {(row['hwnd'], row['message']): row for row in result['windowMessageCoverage']}
        self.assertEqual(rows[(20, '0x202')]['beforeHookCount'], 0)
        self.assertEqual(rows[(21, '0x202')]['queueRemovedCount'], 0)
        self.assertEqual(rows[(20, '0x201')]['beforeHookCount'], 1)

    def test_web_alignment_uses_each_snapshot_not_start_or_event_timestamp(self):
        result = self.summarize([
            record('start', pid=1, qpcFrequency=1000000), record('user_mark'),
            # Written after F8, but callbacks straddle it with different page clocks.
            record('web', qpc=1500000, sentQpc=1000000, receivedQpc=1002000,
                sample={'now': 90000, 'epoch': 'first', 'events': [
                    {'kind': 'pointerdown', 'observedMs': 89990, 'eventTime': 123}]}),
            record('web', qpc=1600000, sentQpc=1010000, receivedQpc=1012000,
                sample={'now': 5, 'epoch': 'new-document', 'events': [
                    {'kind': 'pointerup', 'observedMs': 4, 'eventTime': 2}]}),
        ])
        rows = result['markedTimelines'][0]['events']
        self.assertEqual([row['relativeToMarkMs'] for row in rows], [-9, 10])
        self.assertEqual([row['clockUncertaintyMs'] for row in rows], [1, 1])
        self.assertEqual([row['eventTime'] for row in rows], [123, 2])
        self.assertEqual([row['webEpoch'] for row in rows], ['first', 'new-document'])

    def test_activation_results_are_scoped_to_actual_after_hook_and_window(self):
        events = [native(0x21, layer=4, mouseActivateResult=code) for code in (1, 2, 3, 4)]
        events += [native(0x21, layer=3, mouseActivateResult=2),
                   native(0x202, layer=4, mouseActivateResult=2),
                   native(0x21, layer=4, hwnd=21, mouseActivateResult=3),
                   native(0x21, layer=4, mouseActivateResult=0),
                   native(0x21, layer=4, mouseActivateResult=99),
                   native(0x21, layer=4, mouseActivateResult=True),
                   native(0x21, layer=4, reserved=2)]
        result = self.summarize([record('start', pid=1, qpcFrequency=1000000),
                                 record('user_mark'), record('native', rows=events)])
        rows = {(r['hwnd'], r['message']): r for r in result['windowMessageCoverage']}
        activation = rows[20, '0x21']
        self.assertEqual([r['value'] for r in activation['mouseActivationResults']], [1, 2, 3, 4])
        self.assertEqual([r['count'] for r in activation['mouseActivationResults']], [1, 1, 1, 1])
        self.assertEqual(activation['afterHookActivationResultUnavailable'], 4)
        self.assertEqual(rows[21, '0x21']['mouseActivationResults'],
                         [{'value': 3, 'name': 'MA_NOACTIVATE', 'count': 1}])
        self.assertNotIn('mouseActivationResults', rows[20, '0x202'])
        observed = [r for r in result['markedTimelines'][0]['events'] if 'mouseActivateResult' in r]
        self.assertEqual(len(observed), 5)
        self.assertTrue(all(r['layer'] == 4 and r['message'] == '0x21' for r in observed))

    def test_message_time_sources_do_not_treat_sent_callback_time_as_queue_time(self):
        events = [native(0x201, layer=layer, messageTime=123) for layer in (1, 2, 3, 4)]
        result = self.summarize([record('start', pid=1, qpcFrequency=1000000),
                                 record('user_mark'), record('native', rows=events)])
        rows = result['markedTimelines'][0]['events']
        self.assertEqual([r['messageTime'] for r in rows], [123] * 4)
        self.assertEqual(rows[1]['messageTimeSource'], 'removed_queue_message_time32')
        self.assertEqual(rows[2]['messageTimeSource'], 'last_retrieved_thread_message_time32_sample')
        self.assertEqual(rows[3]['messageTimeSource'], rows[2]['messageTimeSource'])

    def test_malformed_rows_missing_clocks_and_footer_are_reported_without_crashing(self):
        result = self.summarize([
            record('start', pid=1, qpcFrequency=1000000), record('user_mark'),
            '{broken', '[]', json.dumps({'data': []}),
            record('native', rows=[None, {'layer': 'bad'}, native(0x202)]),
            record('raw', rows=[None, {'flags': 'bad'}, {'flags': 3}]),
            record('web', sample={'events': [None, {'kind': 3}, {'kind': 'pointerup', 'observedMs': 7}]}),
            record('web', sample={'events': []}, sentQpc=2, receivedQpc=1),
            record('native', rows=None),
        ], footer='[]')
        self.assertEqual(result['malformedLines'], 7)
        self.assertEqual(result['raw'], {'down': 1, 'up': 1})
        self.assertEqual(result['unalignedWebEvents'], 1)
        self.assertTrue(result['malformedFooter'])
        self.assertIsNone(result['stop'])
        self.assertEqual(len(result['markedTimelines'][0]['events']), 1)

    def test_timeline_and_coverage_stay_bounded_with_many_marks_and_rows(self):
        events = [native(0x202, 500000+i*200, hwnd=i+1) for i in range(2200)]
        events += [native(0x201, 1000000+i*200, hwnd=i+1) for i in range(2200)]
        result = self.summarize([record('start', pid=1, qpcFrequency=1000000),
            *[record('user_mark') for _ in range(30)], record('native', rows=events)])
        self.assertEqual(len(result['markedTimelines']), summary.MAX_MARKS)
        self.assertEqual(result['summaryLimits']['omitted']['marks'], 14)
        self.assertLessEqual(len(result['windowMessageCoverage']), summary.MAX_COUNTER_KEYS)
        for mark in result['markedTimelines']:
            self.assertEqual(len(mark['events']), summary.MAX_TIMELINE_EVENTS)
            self.assertEqual(mark['omittedEvents'], len(events)-summary.MAX_TIMELINE_EVENTS)
            self.assertTrue(any(row['relativeToMarkMs'] < 0 for row in mark['events']))
            self.assertTrue(any(row['relativeToMarkMs'] >= 0 for row in mark['events']))
        self.assertLess(len(json.dumps(result)), 1500000)

    def test_oversized_line_is_skipped_and_does_not_hide_next_mark(self):
        result = self.summarize([record('start', pid=1, qpcFrequency=1000000),
            'x' * (summary.MAX_LINE_CHARACTERS + 20), record('user_mark')])
        self.assertEqual(result['malformedLines'], 1)
        self.assertEqual(len(result['markedTimelines']), 1)

    def test_unhashable_event_kind_and_invalid_clock_values_do_not_break_timeline(self):
        result = self.summarize([
            record('start', pid=1, qpcFrequency=10**400),
            record('start', pid=1, qpcFrequency=1000000), record('user_mark'),
            record('web', sentQpc=1000000, receivedQpc=1002000, sample={'now': 10, 'events': [
                {'kind': [], 'observedMs': 9}, {'kind': 'click', 'observedMs': 10**400},
                {'kind': 'pointerup', 'observedMs': 9}]}),
            record('web', sample=None, rows=[{'kind': 'pointerdown', 'observedMs': 3}]),
        ])
        self.assertEqual(result['malformedLines'], 2)
        self.assertEqual(result['unalignedWebEvents'], 1)
        rows = result['markedTimelines'][0]['events']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['kind'], 'pointerup')

    def test_existing_keys_and_missing_native_clock_remain_explicit(self):
        health = {'kind': 'health', 'rawStatus': 'active'}
        result = self.summarize([record('start', pid=1), record('user_mark'), {'qpc': 1, 'data': health},
            record('native_target', hwnd=20, pid=2, tid=3, error=0)], footer='{"rawReleased":true}')
        self.assertEqual(result['finalHealth'], health)
        self.assertEqual(result['stop'], {'rawReleased': True})
        self.assertEqual(result['targets'][0]['hwnd'], 20)
        self.assertEqual(result['timelineClock'], 'unavailable_no_valid_qpc_frequency')
        self.assertEqual(result['markedTimelines'][0]['events'], [])
        self.assertEqual(result['crossProcessWindowProcedureCoverage'], 'not_observed_or_unsupported')

    def test_opt_in_key_boundaries_are_separate_from_mouse_click_counts(self):
        escape = 0x40000101
        enter_result = 0x40000301 | (0x2004 << 16)
        result = self.summarize([
            record('start', pid=1, qpcFrequency=1000000, keyBoundaryObservation={
                'requested': True, 'domConfigured': True, 'nativeRequested': True}),
            record('native_start', keyBoundaryApplied=True), record('user_mark'),
            record('native', rows=[native(0x100, flags=escape), native(0x101, flags=escape),
                                  native(0x87, layer=4, flags=enter_result), native(0x201)]),
            record('web', sentQpc=1000000, receivedQpc=1002000, sample={'now': 10, 'epoch': 'one',
                'keyBoundary': {'enabled': True, 'compositionStarts': 2, 'compositionEnds': 1},
                'events': [{'kind': 'keydown', 'key': 'Escape', 'observedMs': 9},
                           {'kind': 'keyup', 'key': 'Escape', 'observedMs': 10},
                           {'kind': 'click', 'observedMs': 10}]}),
            record('web', sample={'events': [], 'epoch': 'one',
                'keyBoundary': {'enabled': True, 'compositionStarts': 2, 'compositionEnds': 2}}),
        ])
        keys = result['keyBoundary']
        self.assertTrue(keys['requested'])
        self.assertTrue(keys['nativeApplied'])
        self.assertTrue(keys['domEnabledObserved'])
        self.assertEqual(keys['nativeCoverage'], 'allowlisted_callbacks_observed')
        self.assertEqual(sum(v['count'] for v in keys['native']), 3)
        self.assertEqual(sum(v['count'] for v in keys['web']), 2)
        self.assertEqual((keys['compositionStarts'], keys['compositionEnds']), (2, 2))
        self.assertEqual(result['web']['click'], 1)
        self.assertEqual(result['raw'], {})
        dlg = next(e for e in result['markedTimelines'][0]['events'] if e.get('message') == '0x87')
        self.assertEqual(dlg['keyBoundaryName'], 'Enter')
        self.assertEqual(dlg['dialogCodeResult'], 0x2004)
        self.assertNotIn('x', dlg)
        self.assertNotIn('lostClicks', result)

    def test_missing_key_rows_remain_unobserved_with_unknown_legacy_settings(self):
        legacy = self.summarize([record('start', pid=1)])['keyBoundary']
        self.assertIsNone(legacy['requested'])
        self.assertIsNone(legacy['nativeApplied'])
        self.assertIsNone(legacy['domEnabledObserved'])
        enabled = self.summarize([record('start', pid=1, keyBoundaryObservation={
            'requested': True, 'nativeRequested': True}),
            record('native_start', keyBoundaryApplied=True)])['keyBoundary']
        self.assertEqual(enabled['nativeCoverage'], 'not_observed_or_unsupported')
        self.assertEqual(enabled['domCoverage'], 'not_observed')
        self.assertNotIn('failed', enabled)
        self.assertEqual(enabled['native'], [])

    def test_unapproved_key_payloads_are_not_reproduced_in_summary(self):
        result = self.summarize([
            record('start', pid=1, qpcFrequency=1000000), record('user_mark'),
            record('native', rows=[native(0x100, flags=0, keyBoundaryName='private-secret'),
                                  native(0x100, flags=0x40000201, keyBoundaryName='private-secret', x=123, y=456)]),
            record('web', sentQpc=1000000, receivedQpc=1002000, sample={'now': 10, 'events': [
                {'kind': 'keydown', 'key': 'private-secret', 'observedMs': 9},
                {'kind': 'keyup', 'key': ['private-secret'], 'observedMs': 9},
                {'kind': 'keydown', 'key': 'Enter', 'code': 'private-secret', 'data': 'private-secret', 'observedMs': 10}]}),
        ])
        self.assertNotIn('private-secret', json.dumps(result))
        self.assertEqual(result['keyBoundary']['native'][0]['key'], 'Shift')
        self.assertEqual(result['web'], {'keydown': 1})
        omitted = result['summaryLimits']['omitted']
        self.assertEqual(omitted['invalidKeyBoundaryRows'], 1)
        self.assertEqual(omitted['nonAllowlistedKeyEvents'], 2)

    def test_composition_counts_are_bounded_across_document_recreation(self):
        result = self.summarize([record('web', sample={'epoch': str(i), 'events': [],
            'keyBoundary': {'enabled': True, 'compositionStarts': 2, 'compositionEnds': 1}})
            for i in range(summary.MAX_TARGETS + 7)])
        self.assertEqual(result['keyBoundary']['compositionStarts'], summary.MAX_TARGETS * 2)
        self.assertEqual(result['keyBoundary']['compositionEnds'], summary.MAX_TARGETS)
        self.assertEqual(result['summaryLimits']['omitted']['compositionEpochs'], 7)


if __name__ == '__main__':
    unittest.main()
