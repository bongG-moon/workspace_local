"""New conversation snapshots retain observed text/tool ordering, not inferred history."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_app.event_recovery import snapshot_recovery
from local_app.history import HistoryStore, row as history_row
from local_app.server import LocalApp


class ResponseOrderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.app = LocalApp(self.root / 'state', demo=True)
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(self.root), True)['id']
        with patch('local_app.demo.run', lambda *_: None):
            self.app.send(self.sid, 'test request', [])
        self.item = self.app.get(self.sid)

    def emit_at(self, at, kind, data):
        with patch('local_app.server.time.time', return_value=at):
            self.app.emit(self.sid, kind, data)
        return self.item['events'][-1]['data']

    def test_first_delta_timestamp_survives_later_chunks_final_history_and_recovery(self):
        base = 1_800_000_000
        first = self.emit_at(base, 'assistant_delta', {'messageId': 'reply', 'text': 'Checking '})
        second = self.emit_at(base + 2, 'assistant_delta', {'messageId': 'reply', 'text': 'files'})
        self.assertEqual(base, first['createdAt'])
        self.assertEqual(base, second['createdAt'])
        snapshot = snapshot_recovery(self.item, self.app.public(self.item), 0)['session']
        self.assertEqual(base, snapshot['streams'][0]['createdAt'])
        run = self.item['lastRunId']
        self.emit_at(base + 3, 'tool_activity', {'id': 'read-1', 'runId': run,
                     'tool': 'Read', 'state': 'requested', 'startedAt': base + 3})
        final = self.emit_at(base + 4, 'assistant', {'messageId': 'reply', 'text': 'Checking files'})
        self.assertEqual(base, final['createdAt'])
        self.assertEqual(base, self.item['messages'][-1]['createdAt'])
        self.assertLess(self.item['messages'][-1]['createdAt'], self.item['toolActivity'][0]['startedAt'])
        self.assertEqual({}, self.item.get('_displayStreams', {}))
        self.emit_at(base + 5, 'assistant', {'messageId': 'result', 'text': 'Done'})
        saved = next(item for item in HistoryStore(self.app.state).load() if item['id'] == self.sid)
        self.assertEqual([base, base + 5], [m['createdAt'] for m in saved['messages'] if m['role'] == 'assistant'])

    def test_independent_text_blocks_keep_their_own_start_times(self):
        for at, index in [(1_800_000_001, 0), (1_800_000_003, 1)]:
            self.emit_at(at, 'assistant_delta', {'messageId': 'reply', 'index': index, 'text': str(index)})
        last = self.emit_at(1_800_000_010, 'assistant', {'messageId': 'reply', 'index': 1, 'text': 'one'})
        self.assertEqual(1_800_000_003, last['createdAt'])
        first = self.emit_at(1_800_000_011, 'assistant', {'messageId': 'reply', 'index': 0, 'text': 'zero'})
        self.assertEqual(1_800_000_001, first['createdAt'])

    def test_old_history_does_not_acquire_an_invented_time_and_invalid_times_are_ignored(self):
        for value in [None, True, -1, 0, float('nan'), float('inf'), 1e12, '123']:
            self.item['messages'] = [{'role': 'assistant', 'text': 'old', 'createdAt': value}]
            saved = history_row(self.item)
            self.assertNotIn('createdAt', saved['messages'][0])
        self.item['messages'] = [{'role': 'assistant', 'text': 'old'}]
        self.assertNotIn('createdAt', history_row(self.item)['messages'][0])


if __name__ == '__main__':
    unittest.main()
