"""Archived task cleanup uses isolated app records, never the working folder."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from local_app.app_dispatch import DispatchController
from local_app.extension_tasks import ExtensionTasks
from local_app.progress_log import ProgressStore
from local_app.work_queue import WorkQueue


class ArchivedQueueCleanupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sid, self.other = str(uuid.uuid4()), str(uuid.uuid4())
        self.dispatch = DispatchController(SimpleNamespace(state=self.root, lock=threading.RLock()))
        self.queue = self.dispatch.queue
        self.now = 1800000000
        self.queue.clock = lambda: self.now
        self.context = {'workspace': str(self.root), 'model': 'current-model',
                        'effort': 'high', 'permissionMode': 'default'}

    def schedule(self, client_id):
        return self.queue.add_schedule(self.sid, 'schedule', kind='once', run_at=self.now + 60,
                                       context=self.context, client_id=client_id)

    def test_delete_only_finished_records_holds_and_owned_receipts(self):
        shared = self.root / 'shared.txt'
        shared.write_text('keep')
        row = self.queue.enqueue(self.sid, 'secret', [str(shared)], self.context, client_id='old')
        # Legacy receipt without an owner hash can be linked by row ID.
        next(iter(self.queue.data['receipts'].values())).pop('owner', None)
        self.queue.cancel(self.sid, row['id'])
        self.queue.cancel_schedule(self.sid, self.schedule('withdrawn')['id'])
        self.schedule('finished')
        self.now += 61
        self.queue.tick()
        self.queue.cancel(self.sid, self.queue.snapshot(self.sid)['queue'][0]['id'])
        self.queue.pause(self.sid, 'stopped')
        other = self.queue.enqueue(self.other, 'keep', [str(shared)], self.context, client_id='old')
        self.queue.pause(self.other, 'user')
        self.dispatch.require_deletable(self.sid)
        self.dispatch.delete_session(self.sid)
        data = deepcopy(self.queue.data)
        self.dispatch.delete_session(self.sid)
        self.assertEqual(data, self.queue.data)
        self.assertEqual([other], data['queue'])
        self.assertEqual([], data['schedules'])
        self.assertEqual({self.other: 'user'}, data['holds'])
        self.assertEqual([other['id']], [row['id'] for row in data['receipts'].values()])
        self.assertEqual('keep', shared.read_text())
        self.assertNotIn(self.sid, self.queue.path.read_text('utf-8'))
        self.assertFalse(WorkQueue(self.root).warning)

    def test_recheck_blocks_pending_uncertain_and_paused_work(self):
        self.dispatch.require_deletable(self.sid)
        schedule = self.schedule('retained')
        for enabled in (True, False):
            self.queue.set_schedule_enabled(self.sid, schedule['id'], enabled)
            with self.assertRaises(ValueError):
                self.dispatch.delete_session(self.sid)
        self.queue.cancel_schedule(self.sid, schedule['id'])
        self.queue.enqueue(self.sid, 'pending', [], self.context)
        self.queue.pause(self.sid)
        for status in ('queued', 'dispatching', 'submitted', 'needs_review'):
            self.queue.data['queue'][0]['status'] = status
            with self.assertRaises(ValueError):
                self.dispatch.delete_session(self.sid)
            self.assertEqual('pending', self.queue.data['queue'][0]['text'])

    def test_unavailable_dispatch_and_preparations_block_deletion(self):
        self.dispatch.steering[self.sid] = {}
        with self.assertRaises(ValueError):
            self.dispatch.delete_session(self.sid)
        self.dispatch.steering.clear()
        self.dispatch._dispatching_sessions.add(self.sid)
        with self.assertRaises(ValueError):
            self.dispatch.delete_session(self.sid)
        self.dispatch.require_deletable(self.other)
        self.dispatch.error = 'unavailable'
        with self.assertRaises(ValueError):
            self.dispatch.delete_session(self.other)
        self.dispatch.error = None
        self.dispatch.stop()
        with self.assertRaises(ValueError):
            self.dispatch.delete_session(self.other)

    def test_failed_write_keeps_in_memory_records_and_blocks_retry_until_reload(self):
        self.queue.pause(self.sid, 'stopped')
        before = deepcopy(self.queue.data)
        with patch('local_app.work_queue.HistoryStore._write', side_effect=OSError('busy')):
            with self.assertRaises(OSError):
                self.dispatch.delete_session(self.sid)
        self.assertEqual(before, self.queue.data)
        with self.assertRaises(ValueError):
            self.dispatch.delete_session(self.sid)
        reopened = WorkQueue(self.root)
        reopened.delete_session(self.sid)
        self.assertEqual({}, WorkQueue(self.root).data['holds'])

    def test_progress_removes_only_the_exact_uuid_and_sidecars(self):
        store = ProgressStore(self.root)
        files = [self.root / (self.sid + '.sqlite3' + suffix) for suffix in ('', '-wal', '-shm', '-journal')]
        keep = [self.root / (self.other + '.sqlite3'), self.root / (self.sid + '.sqlite3.bak')]
        for path in files + keep:
            path.write_bytes(b'log')
        store._metadata_cache[self.sid] = {'truncated': False}
        store.failures.add(self.sid)
        with self.assertRaises(ValueError):
            store.delete_session('../' + self.sid)
        def blocked_link(path):
            if path == files[2]:
                raise ValueError('linked SQLite sidecar')
            return path
        with patch('local_app.progress_log.safe', side_effect=blocked_link), self.assertRaises(ValueError):
            store.delete_session(self.sid)
        self.assertTrue(all(path.exists() for path in files))
        store.delete_session(self.sid)
        store.delete_session(self.sid)
        self.assertIsNone(store.cached_metadata(self.sid))
        self.assertNotIn(self.sid, store.failures)
        self.assertFalse(any(path.exists() for path in files))
        self.assertTrue(all(path.read_bytes() == b'log' for path in keep))

    def test_extension_requests_cannot_replay_even_if_backup_write_is_interrupted(self):
        tasks = ExtensionTasks(self.dispatch.app)
        download = self.root / 'original.zip'
        download.write_bytes(b'keep')
        request = dict(requestId=str(uuid.uuid4()), scope='work', sessionId=self.sid,
                       action='prepareInstallRequest', payload={}, confirmed=True)
        other = dict(request, requestId=str(uuid.uuid4()), sessionId=self.other)
        def receipt(data):
            binding = hashlib.sha256(json.dumps(['test', data], sort_keys=True).encode()).hexdigest()
            return dict(binding=binding, sessionId=data['sessionId'],
                        result=dict(sessionId=data['sessionId'], file=str(download)))
        backup = {data['requestId']: receipt(data) for data in (request, other)}
        tasks.path.write_text(json.dumps(backup), encoding='utf-8')
        with patch('local_app.extension_tasks.HistoryStore._write', side_effect=OSError('busy')):
            with self.assertRaises(OSError):
                tasks.delete_session(self.sid)
        tasks = ExtensionTasks(self.dispatch.app)
        # Force legacy re-import to simulate a stale recovery file after restart.
        tasks.path.write_text(json.dumps(backup, indent=2), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '삭제'):
            tasks.request('test', request)
        tasks.delete_session(self.sid)
        tasks.delete_session(self.sid)
        self.assertNotIn(self.sid, tasks.path.read_text('utf-8'))
        self.assertEqual(receipt(other)['result'], tasks.request('test', other))
        with self.assertRaisesRegex(ValueError, '삭제'):
            tasks.request('test', dict(request, sessionId=self.other))
        self.assertEqual(b'keep', download.read_bytes())

    def test_unused_extension_store_is_not_created_and_busy_installer_is_protected(self):
        tasks = ExtensionTasks(self.dispatch.app)
        tasks.delete_session(self.sid)
        self.assertFalse(tasks.database.exists())
        with tasks.lock, self.assertRaises(ValueError):
            tasks.delete_session(self.sid)
