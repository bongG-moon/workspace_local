"""Shell record pairing preserves stored history, bounded reads, and page cursors."""
import hashlib
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

from local_app.progress_log import ProgressCapture, ProgressStore


class ProgressPairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = ProgressStore(Path(self.temp.name) / 'progress')
        self.sid = str(uuid.uuid4())

    def add(self, identifier, kind='tool_input', run='run-one', tool='Bash', parent=None, **changes):
        key = ('tool-result:' if kind == 'tool_result' else 'tool:') + identifier
        row = dict(key=key, runId=run, time=1, kind=kind, tool=tool,
                   title=tool + (' 결과' if kind == 'tool_result' else ' 호출'),
                   text='실제 출력' if kind == 'tool_result' else '{"command":"printf example"}')
        if parent:
            row['parentToolUseId'] = parent
        row.update(changes)
        self.store.append(self.sid, row)

    def test_legacy_identity_projects_ids_and_error_without_database_migration(self):
        self.add('old-input')
        self.add('old-input', 'tool_result', title='Bash 오류')
        self.add('normal', 'tool_result')
        self.add('unknown', 'tool_result', title='Other historical result')
        self.add('explicit', 'tool_result', title='Bash 오류', isError=False)
        filename = self.store.directory / (self.sid + '.sqlite3')
        before = hashlib.sha256(filename.read_bytes()).hexdigest()
        page = ProgressStore(self.store.directory).page(self.sid)
        rows = page['records']
        self.assertEqual(['old-input', 'old-input', 'normal', 'unknown', 'explicit'], [r['toolUseId'] for r in rows])
        self.assertTrue(rows[1]['isError'])
        self.assertFalse(rows[2]['isError'])
        self.assertNotIn('isError', rows[3])
        self.assertFalse(rows[4]['isError'])
        self.assertEqual(before, hashlib.sha256(filename.read_bytes()).hexdigest())

    def test_page_boundary_partners_do_not_change_primary_rows_or_cursor(self):
        self.add('shell')
        self.store.append(self.sid, dict(key='between', runId='run-one', time=2, kind='assistant', title='설명', text='중간 설명'))
        self.add('shell', 'tool_result')
        latest = self.store.page(self.sid, limit=1)
        self.assertEqual([3], [r['seq'] for r in latest['records']])
        self.assertEqual([1], [r['seq'] for r in latest['companions']])
        self.assertEqual(3, latest['nextBefore'])
        self.assertTrue(latest['hasMore'])
        older = self.store.page(self.sid, before=latest['nextBefore'], limit=2)
        self.assertEqual([1, 2], [r['seq'] for r in older['records']])
        self.assertEqual([3], [r['seq'] for r in older['companions']])
        self.assertFalse(older['hasMore'])
        self.assertIsNone(older['nextBefore'])
        whole = self.store.page(self.sid)
        self.assertEqual([], whole['companions'])
        self.assertEqual(3, whole['progress']['count'])

    def test_same_tool_id_never_pairs_across_runs_tools_or_parents(self):
        self.add('shared', run='old')
        self.add('shared', 'tool_result', run='old', text='OLD OUTPUT')
        self.add('shared', run='new', tool='PowerShell', parent='worker-new')
        self.add('shared', 'tool_result', run='new', tool='PowerShell', parent='worker-new', text='NEW OUTPUT')
        page = self.store.page(self.sid, run_id='new', limit=1)
        self.assertEqual(['new'], [r['runId'] for r in page['companions']])
        self.assertEqual('worker-new', page['companions'][0]['parentToolUseId'])
        self.assertNotIn('OLD OUTPUT', json.dumps(page))
        for identifier, input_fields, result_fields in (
            ('wrong-parent', dict(parent='one'), dict(parent='two')),
            ('wrong-tool', dict(tool='Bash'), dict(tool='PowerShell')),
            ('root-child', {}, dict(parent='worker')),
        ):
            self.add(identifier, **input_fields)
            self.add(identifier, 'tool_result', **result_fields)
            with self.subTest(identifier=identifier):
                self.assertEqual([], self.store.page(self.sid, limit=1)['companions'])

    def test_pair_lookup_is_one_bounded_indexed_query_and_non_shell_does_not_query(self):
        for index in range(70):
            self.add('shell-' + str(index))
        for index in range(70):
            self.add('shell-' + str(index), 'tool_result')
        original = self.store._connect
        lookups = []

        class TracedConnection:
            def __init__(self, db):
                self.db = db

            def execute(self, query, args=()):
                if query.startswith('SELECT seq,run,identity,body'):
                    plan = self.db.execute('EXPLAIN QUERY PLAN ' + query, args).fetchall()
                    lookups.append((query, args, plan))
                return self.db.execute(query, args)

            def close(self):
                self.db.close()

        with patch.object(self.store, '_connect', side_effect=lambda *a, **k: TracedConnection(original(*a, **k))):
            page = self.store.page(self.sid, limit=100)
        self.assertEqual(1, len(lookups))
        self.assertEqual(40, len(page['companions']))
        self.assertEqual(40, lookups[0][1][-1])
        plan = '\n'.join(row[-1] for row in lookups[0][2])
        self.assertIn('SEARCH records USING INDEX sqlite_autoindex_records_1', plan)
        self.assertNotIn('SCAN records', plan)
        self.add('read', tool='Read')
        self.add('read', 'tool_result', tool='Read')
        with patch('local_app.progress_log._shell_companions', wraps=__import__('local_app.progress_log', fromlist=['_shell_companions'])._shell_companions):
            lookups.clear()
            with patch.object(self.store, '_connect', side_effect=lambda *a, **k: TracedConnection(original(*a, **k))):
                page = self.store.page(self.sid, limit=1)
        self.assertEqual([], lookups)
        self.assertEqual([], page['companions'])

    def test_pair_read_failure_preserves_primary_evidence_and_cursor(self):
        self.add('shell')
        self.add('shell', 'tool_result')
        expected = self.store.page(self.sid, limit=1)
        with patch('local_app.progress_log._shell_companions', side_effect=sqlite3.OperationalError('PRIVATE ERROR')):
            actual = self.store.page(self.sid, limit=1)
        for field in ('records', 'hasMore', 'nextBefore', 'progress'):
            self.assertEqual(expected[field], actual[field])
        self.assertEqual([], actual['companions'])
        self.assertTrue(actual['pairingUnavailable'])
        self.assertIn('개별 기록', actual['notice'])
        self.assertNotIn('PRIVATE ERROR', json.dumps(actual))

    def test_capture_stores_explicit_result_status_and_companion_keeps_sanitized_text(self):
        capture = ProgressCapture(lambda row: self.store.append(self.sid, row), run_id='run-one', clock=lambda: 2)
        capture.handle(dict(type='assistant', message=dict(id='message', content=[
            dict(type='tool_use', id='one', name='PowerShell', input=dict(command='Write-Output example', token='PRIVATE_INPUT'))])))
        capture.handle(dict(type='user', message=dict(content=[dict(type='tool_result', tool_use_id='one',
            content='Authorization: Bearer PRIVATE_RESULT', is_error=True)])))
        page = self.store.page(self.sid, limit=1)
        self.assertTrue(page['records'][0]['isError'])
        self.assertEqual('one', page['records'][0]['toolUseId'])
        self.assertEqual('one', page['companions'][0]['toolUseId'])
        self.assertNotIn('PRIVATE_INPUT', json.dumps(page))
        self.assertNotIn('PRIVATE_RESULT', json.dumps(page))
        with closing(sqlite3.connect(self.store.directory / (self.sid + '.sqlite3'))) as db:
            stored = json.loads(db.execute("SELECT body FROM records WHERE identity='tool-result:one'").fetchone()[0])
        self.assertIs(stored['isError'], True)


if __name__ == '__main__':
    unittest.main()
