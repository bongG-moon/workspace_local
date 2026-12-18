"""Unrelated task views can read during disk waits without changing transactions."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from local_app.history_read_window import HistoryReadWindow
from local_app.server import Handler, LocalApp


def decoded(value):
    return json.loads(value) if isinstance(value, bytes) else value


class ReadWindowTests(unittest.TestCase):
    def test_window_reader_and_touch_bounds_without_response_retention(self):
        window = HistoryReadWindow()
        self.assertFalse(window.acquire('other'))
        with window.writing('writing') as touches:
            self.assertFalse(window.acquire('writing'))
            for _ in range(window.MAX_READERS):
                self.assertTrue(window.acquire('other'))
            self.assertFalse(window.acquire('other'))
            for index in range(window.MAX_TOUCHES):
                self.assertTrue(window.touch(str(index)))
            self.assertFalse(window.touch('overflow'))
            self.assertTrue(window.touch('0'))
            for _ in range(window.MAX_READERS):
                window.release()
        self.assertEqual(window.MAX_TOUCHES, len(touches))
        self.assertEqual({}, window.touches)
        self.assertEqual(0, window.readers)
        self.assertFalse(window.acquire('other'))

    def test_writer_closes_admission_then_drains_before_future_mutation(self):
        window = HistoryReadWindow()
        opened, disk_done, completed = threading.Event(), threading.Event(), threading.Event()
        def write():
            with window.writing('writing'):
                opened.set()
                disk_done.wait(3)
            completed.set()
        thread = threading.Thread(target=write)
        thread.start()
        try:
            self.assertTrue(opened.wait(1))
            self.assertTrue(window.acquire('other'))
            disk_done.set()
            deadline = time.monotonic() + 1
            while window.accepting and time.monotonic() < deadline:
                time.sleep(.001)
            self.assertFalse(window.accepting)
            self.assertFalse(window.acquire('third'))
            self.assertFalse(completed.is_set())
            window.release()
            self.assertTrue(completed.wait(1))
        finally:
            disk_done.set()
            if window.readers:
                window.release()
            thread.join(2)

    def test_failure_and_disabled_write_never_leave_an_open_window(self):
        window = HistoryReadWindow()
        with window.writing('writing', enabled=False):
            self.assertFalse(window.acquire('other'))
        with self.assertRaises(OSError):
            with window.writing('writing'):
                raise OSError('synthetic')
        self.assertFalse(window.acquire('other'))
        self.assertIsNone(window.writing_sid)


class HistoryReadWindowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = LocalApp(self.root / 'state', command=['not-started'], managed_workspace_root=self.root / 'managed')
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(self.root), True, title='foreground')['id']
        self.other = self.app.create(str(self.root), True, title='background')['id']
        self.app.emit(self.sid, 'assistant', {'text': 'committed foreground'})
        self.item = self.app.get(self.sid)
        self.app.public(self.item)  # Normal view populates lightweight progress metadata.
        self.pool = ThreadPoolExecutor(max_workers=5)
        self.addCleanup(self.pool.shutdown)

    @contextmanager
    def blocked_save(self, action=None, *, saving_sid='default'):
        entered, release = threading.Event(), threading.Event()
        original = self.app.history.save
        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('test did not release its history write')
            return original(*args, **kwargs)
        with patch.object(self.app.history, 'save', side_effect=blocked):
            future = self.pool.submit(action or self.app.save,
                self.other if saving_sid == 'default' else saving_sid)
            self.assertTrue(entered.wait(2))
            try:
                yield future, release
            finally:
                release.set()
                future.result(timeout=3)

    def assert_waiting(self, future):
        with self.assertRaises(TimeoutError):
            future.result(timeout=.08)

    def test_leased_session_includes_the_same_live_text_and_cursor_as_normal_read(self):
        self.item.update(state='running', lastRunId='current')
        self.app.emit(self.sid, 'assistant_delta', {'messageId': 'live', 'text': 'partial'})
        normal = decoded(self.app.session_response(self.sid))
        self.assertEqual('partial', normal['streams'][0]['text'])
        with self.blocked_save():
            leased = self.pool.submit(self.app.session_response, self.sid).result(timeout=1)
        self.assertIsInstance(leased, bytes)
        self.assertEqual(normal, decoded(leased))

    def test_other_loaded_session_and_ready_events_do_not_wait_for_disk(self):
        session = self.app.public(self.item)
        events = self.app.poll_events(self.sid, 0, timeout=0)
        old_access = self.app._history_access[self.sid]
        with self.blocked_save() as (saving, _):
            with patch.object(self.app.progress_logs, 'metadata', side_effect=AssertionError('lease must not read storage')):
                current = self.pool.submit(self.app.session_response, self.sid).result(timeout=1)
            self.assertIsInstance(current, bytes)
            self.assertEqual(session, decoded(current))
            current_events = self.pool.submit(self.app.poll_events, self.sid, 0,
                timeout=0, _encoded=True).result(timeout=1)
            self.assertEqual(events, decoded(current_events))
            self.assertFalse(saving.done())
            self.assertEqual(old_access, self.app._history_access[self.sid])
        self.assertGreater(self.app._history_access[self.sid], old_access)
        self.assertEqual({}, self.app._history_reads.touches)

    def test_latest_cursor_is_read_fresh_and_current_cursor_keeps_long_poll(self):
        cursor = self.item['seq']
        self.app.poll_events(self.sid, 0, timeout=0, _encoded=True)
        self.app.emit(self.sid, 'notice', {'message': 'new event'})
        with self.blocked_save():
            result = decoded(self.pool.submit(self.app.poll_events, self.sid, cursor,
                timeout=0, _encoded=True).result(timeout=1))
            self.assertGreater(result['seq'], cursor)
            self.assertEqual(['notice'], [event['type'] for event in result['events']])
            waits = []
            def disconnect(interval):
                waits.append(interval)
                return True
            response = self.pool.submit(self.app.poll_events, self.sid, result['seq'],
                wait_for_disconnect=disconnect, _encoded=True).result(timeout=1)
            self.assertIsNone(response)
            self.assertEqual([.15], waits)
            started = time.monotonic()
            empty = decoded(self.pool.submit(self.app.poll_events, self.sid, result['seq'],
                timeout=.12, _encoded=True).result(timeout=1))
            self.assertGreaterEqual(time.monotonic() - started, .1)
            self.assertEqual([], empty['events'])

    def test_same_session_response_stays_hidden_until_save_completes(self):
        def append(_):
            self.app.emit(self.sid, 'assistant', {'text': 'not yet committed'})
        with self.blocked_save(append):
            reading = self.pool.submit(self.app.session_response, self.sid)
            self.assert_waiting(reading)
        result = decoded(reading.result(timeout=2))
        self.assertEqual('not yet committed', result['messages'][-1]['text'])

    def test_encoding_finishes_before_writer_mutates_after_disk_returns(self):
        projecting, finish_projection = threading.Event(), threading.Event()
        original = self.app._public_snapshot
        def delayed_projection(*args, **kwargs):
            projecting.set()
            if not finish_projection.wait(3):
                raise RuntimeError('test did not release its projection')
            return original(*args, **kwargs)
        def save_then_change(sid):
            with self.app.lock:
                self.app.save(sid)
                self.item['messages'][-1]['text'] = 'changed after transaction'
        with self.blocked_save(save_then_change) as (saving, disk_done):
            with patch.object(self.app, '_public_snapshot', side_effect=delayed_projection):
                reading = self.pool.submit(self.app.session_response, self.sid)
                try:
                    self.assertTrue(projecting.wait(1))
                    disk_done.set()
                    deadline = time.monotonic() + 1
                    while self.app._history_reads.accepting and time.monotonic() < deadline:
                        time.sleep(.001)
                    self.assertFalse(self.app._history_reads.accepting)
                    self.assertFalse(saving.done())
                finally:
                    finish_projection.set()
                response = reading.result(timeout=2)
        self.assertEqual('committed foreground', decoded(response)['messages'][-1]['text'])
        self.assertEqual('changed after transaction', self.item['messages'][-1]['text'])

    def test_all_session_save_and_uncommitted_unloaded_or_cold_views_wait(self):
        for kind in ('all', 'unsaved', 'unloaded', 'cold'):
            with self.subTest(kind=kind):
                self.app.get(self.sid)
                self.app.public(self.item)
                self.item['_historySaved'] = True
                if kind == 'unsaved':
                    self.item['_historySaved'] = False
                elif kind == 'unloaded':
                    self.app.history.compact(self.item)
                elif kind == 'cold':
                    self.app.progress_logs.forget(self.sid)
                with self.blocked_save(saving_sid=None if kind == 'all' else 'default'):
                    reading = self.pool.submit(self.app.session_response, self.sid)
                    self.assert_waiting(reading)
                self.assertEqual(self.sid, decoded(reading.result(timeout=2))['id'])

    def test_committed_change_without_sequence_is_fresh_and_not_an_old_cache(self):
        self.app.session_response(self.sid)
        self.app.update_session(self.sid, {'title': 'new committed title'})
        with self.blocked_save():
            result = decoded(self.pool.submit(self.app.session_response, self.sid).result(timeout=1))
            self.assertEqual('new committed title', result['title'])

    def test_archived_deleted_and_removing_sessions_never_return_old_views(self):
        for kind in ('archive', 'delete', 'removing'):
            with self.subTest(kind=kind):
                sid = self.app.create(str(self.root), True, title=kind)['id']
                self.app.session_response(sid)
                if kind == 'archive':
                    self.app.hide_session(sid, confirmed=True)
                else:
                    with self.app.lock:
                        if kind == 'delete':
                            self.app.sessions.pop(sid)
                        else:
                            self.app.sessions[sid]['_removingFromList'] = True
                with self.blocked_save():
                    with self.assertRaises(ValueError):
                        self.pool.submit(self.app.session_response, sid).result(timeout=1)

    def test_encoding_failure_releases_lease_and_write_failure_keeps_rollback(self):
        with self.blocked_save():
            with patch.object(self.app, '_public_snapshot', side_effect=ValueError('synthetic encoding failure')):
                with self.assertRaises(ValueError):
                    self.pool.submit(self.app.session_response, self.sid).result(timeout=1)
            self.assertEqual(0, self.app._history_reads.readers)
        title = self.app.get(self.other)['title']
        with patch.object(self.app.history, 'save', side_effect=OSError('synthetic disk failure')):
            with self.assertRaises(OSError):
                self.app.update_session(self.other, {'title': 'must roll back'})
        self.assertEqual(title, self.app.get(self.other)['title'])
        self.assertFalse(self.app._history_reads.accepting)
        self.assertEqual(0, self.app._history_reads.readers)

    def test_large_view_normal_path_does_not_encode_under_global_lock(self):
        self.item['messages'].append({'role': 'assistant', 'text': 'large' * 100000})
        with patch('local_app.server.json.dumps', side_effect=AssertionError('normal view must encode in handler')):
            result = self.app.session_response(self.sid)
        self.assertIsInstance(result, dict)
        self.assertEqual(500000, len(result['messages'][-1]['text']))

    def handler(self):
        handler = object.__new__(Handler)
        handler.server = SimpleNamespace(app=self.app)
        handler.connection = Mock()
        handler.connection.getsockname.return_value = ('127.0.0.1', 12345)
        handler.client_address = ('127.0.0.1', 54321)
        return handler

    @unittest.skipUnless(os.name == 'nt', 'administrator transport is Windows-only')
    def test_admin_checks_each_request_while_another_task_saves(self):
        self.app.execution_mode = 'administrator'
        peer = Mock()
        peer.check.side_effect = [True, False]
        self.app._execution_peer = peer
        handler = self.handler()
        with self.blocked_save():
            self.assertTrue(self.pool.submit(handler.execution_access).result(timeout=1))
            self.assertFalse(self.pool.submit(handler.execution_access, identity_only=True).result(timeout=1))
        self.assertEqual(2, peer.check.call_count)
        self.assertEqual({'identity_only': False}, peer.check.call_args_list[0].kwargs)
        self.assertEqual({'identity_only': True}, peer.check.call_args_list[1].kwargs)

    @unittest.skipUnless(os.name == 'nt', 'administrator transport is Windows-only')
    def test_admin_helper_initializes_once_and_failed_initialization_denies(self):
        self.app.execution_mode = 'administrator'
        handler = self.handler()
        peer = Mock()
        peer.check.return_value = True
        with self.blocked_save():
            with patch('local_app.windows_peer.WindowsPeer', side_effect=OSError('synthetic native failure')):
                self.assertFalse(self.pool.submit(handler.execution_access).result(timeout=1))
                self.assertIsNone(self.app._execution_peer)
            with patch('local_app.windows_peer.WindowsPeer', return_value=peer) as create:
                calls = [self.pool.submit(handler.execution_access) for _ in range(4)]
                self.assertTrue(all(call.result(timeout=1) for call in calls))
            create.assert_called_once_with()
        self.assertEqual(4, peer.check.call_count)


if __name__ == '__main__':
    unittest.main()
