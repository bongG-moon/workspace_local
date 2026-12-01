"""Exact per-tool expansion is bounded, read-only and lifecycle scoped."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import uuid

from local_app.progress_log import ProgressCapture, ProgressStore
from local_app.server import LocalApp, Server


class ToolDetailStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = ProgressStore(Path(self.temp.name) / 'progress')
        self.sid = str(uuid.uuid4())

    def add(self, identifier='one', kind='tool_input', run='run-one', tool='Read', parent=None, **fields):
        prefix = 'tool:' if kind == 'tool_input' else 'tool-result:'
        row = dict(key=prefix + identifier, runId=run, time=1, kind=kind, tool=tool,
                   title=tool + (' 호출' if kind == 'tool_input' else ' 결과'), text='stored ' + kind)
        if parent:
            row['parentToolUseId'] = parent
        row.update(fields)
        self.store.append(self.sid, row)

    def read(self, identifier='one', run='run-one', tool='Read', parent=None):
        return self.store.tool_detail(self.sid, run_id=run, tool_use_id=identifier,
                                      tool=tool, parent_tool_use_id=parent)

    def test_all_tool_types_and_children_return_only_exact_input_and_result(self):
        for index, tool in enumerate(('Read', 'Skill', 'mcp__files__read_file', 'PowerShell')):
            identifier = 'call-' + str(index)
            parent = 'worker-' + str(index) if index % 2 else None
            self.add(identifier, tool=tool, parent=parent)
            self.add(identifier, 'tool_result', tool=tool, parent=parent)
            with self.subTest(tool=tool):
                response = self.read(identifier, tool=tool, parent=parent)
                self.assertTrue(response['available'])
                self.assertFalse(response['truncated'])
                self.assertEqual(['tool_input', 'tool_result'], [r['kind'] for r in response['records']])
                self.assertTrue(all(r['toolUseId'] == identifier for r in response['records']))
                self.assertTrue(all(r.get('parentToolUseId') == parent for r in response['records']))

    def test_run_tool_and_parent_mismatches_cannot_disclose_other_calls(self):
        self.add(text='ROOT INPUT')
        self.add(kind='tool_result', text='ROOT OUTPUT')
        self.add(run='run-two', tool='Skill', parent='worker', text='CHILD INPUT')
        self.add(kind='tool_result', run='run-two', tool='Skill', parent='worker', text='CHILD OUTPUT')
        self.assertEqual('ROOT OUTPUT', self.read(parent='')['records'][1]['text'])
        self.assertEqual('CHILD OUTPUT', self.read(run='run-two', tool='Skill', parent='worker')['records'][1]['text'])
        for filters in (dict(run='absent'), dict(tool='Skill'), dict(parent='worker'),
                        dict(run='run-two', tool='Skill'), dict(run='run-two', tool='Read', parent='worker')):
            with self.subTest(filters=filters):
                result = self.read(**filters)
                self.assertEqual([], result['records'])
                self.assertFalse(result['available'])
                self.assertNotIn('ROOT INPUT', json.dumps(result))
                self.assertNotIn('CHILD OUTPUT', json.dumps(result))

    def test_legacy_overwritten_identity_never_falls_back_to_wrong_parent_or_tool(self):
        self.add(parent='old', text='OLD INPUT')
        self.add(kind='tool_result', parent='old', text='OLD OUTPUT')
        self.add(parent='new', text='NEW INPUT')
        # The old schema can retain only one input per run/ID. Do not pair it
        # with an old result belonging to another parent or hide the limitation.
        old, new = self.read(parent='old'), self.read(parent='new')
        self.assertEqual(['tool_result'], [r['kind'] for r in old['records']])
        self.assertEqual(['tool_input'], [r['kind'] for r in new['records']])
        self.assertNotIn('NEW INPUT', json.dumps(old))
        self.assertNotIn('OLD OUTPUT', json.dumps(new))

    def test_missing_and_partial_history_are_explicit_without_creating_files(self):
        missing = self.read()
        self.assertFalse(missing['available'])
        self.assertFalse(missing['truncated'])
        self.assertNotIn('readFailed', missing)
        self.assertIn('저장되어 있지', missing['notice'])
        self.assertFalse(self.store.directory.exists())
        self.add()
        partial = self.read()
        self.assertTrue(partial['available'])
        self.assertEqual(1, len(partial['records']))
        self.assertFalse(partial['truncated'])
        self.assertFalse(self.read(identifier='missing')['available'])

    def test_lookup_uses_one_bounded_indexed_query_even_for_old_non_shell_call(self):
        self.add()
        self.add(kind='tool_result')
        for index in range(70):
            self.add(identifier='later-' + str(index), tool='Skill')
        original, lookups = self.store._connect, []

        class TracedConnection:
            def __init__(self, db):
                self.db = db

            def execute(self, query, args=()):
                if 'FROM records' in query:
                    plan = self.db.execute('EXPLAIN QUERY PLAN ' + query, args).fetchall()
                    lookups.append((query, args, plan))
                return self.db.execute(query, args)

            def close(self):
                self.db.close()

        with patch.object(self.store, '_connect', side_effect=lambda *a, **k: TracedConnection(original(*a, **k))):
            response = self.read()
        self.assertEqual(2, len(response['records']))
        self.assertEqual(1, len(lookups))
        query, args, plan = lookups[0]
        self.assertIn('LIMIT 2', query)
        self.assertEqual(('run-one', 'tool:one', 'tool-result:one'), args)
        self.assertIn('SEARCH records USING INDEX sqlite_autoindex_records_1', '\n'.join(r[-1] for r in plan))
        self.assertNotIn('SCAN records', '\n'.join(r[-1] for r in plan))

    def test_redaction_and_result_error_are_preserved_without_rewriting_storage(self):
        capture = ProgressCapture(lambda row: self.store.append(self.sid, row), run_id='run-one', clock=lambda: 2)
        capture.handle(dict(type='assistant', message=dict(id='message', content=[dict(
            type='tool_use', id='one', name='Read', input=dict(file_path='report.md', token='PRIVATE_INPUT'))])))
        capture.handle(dict(type='user', message=dict(content=[dict(type='tool_result', tool_use_id='one',
            content='Authorization: Bearer PRIVATE_RESULT', is_error=True)])))
        path = self.store.directory / (self.sid + '.sqlite3')
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        response = self.read()
        self.assertTrue(response['records'][1]['isError'])
        self.assertNotIn('PRIVATE_INPUT', json.dumps(response))
        self.assertNotIn('PRIVATE_RESULT', json.dumps(response))
        self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_truncation_and_storage_errors_are_not_execution_failures(self):
        self.add(truncated=True)
        self.assertTrue(self.read()['truncated'])
        with patch.object(self.store, '_connect', side_effect=sqlite3.OperationalError('PRIVATE DISK PATH')):
            response = self.read()
        self.assertEqual([], response['records'])
        self.assertFalse(response['available'])
        self.assertTrue(response['truncated'])
        self.assertTrue(response['readFailed'])
        self.assertNotIn('PRIVATE DISK PATH', json.dumps(response))
        self.assertNotIn('state', response)
        self.assertNotIn('isError', response)

    def test_invalid_filters_are_rejected_before_opening_database(self):
        valid = dict(sid=self.sid, run_id='run-one', tool_use_id='one', tool='Read', parent_tool_use_id=None)
        invalid = [dict(sid='../escape'), dict(sid=2), dict(run_id=None), dict(run_id='../bad'),
                   dict(tool_use_id=''), dict(tool_use_id='bad id'), dict(tool_use_id=[]),
                   dict(tool=None), dict(tool='Read WHERE 1=1'), dict(tool='1bad'),
                   dict(parent_tool_use_id='bad parent'), dict(parent_tool_use_id=[])]
        with patch.object(self.store, '_connect') as opened:
            for fields in invalid:
                with self.subTest(fields=fields), self.assertRaises(ValueError):
                    self.store.tool_detail(**{**valid, **fields})
        opened.assert_not_called()


class ToolDetailAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = LocalApp(Path(self.temp.name) / 'state', demo=True)
        self.addCleanup(self.app.close)
        self.sid = self.app.create(self.temp.name, True)['id']
        self.filters = dict(run_id='run-one', tool_use_id='one', tool='Read', parent_tool_use_id=None)
        self.app.progress_logs.append(self.sid, dict(key='tool:one', runId='run-one', time=1,
            kind='tool_input', title='Read 호출', tool='Read', text='saved input'))

    def test_slow_detail_read_releases_app_lock_and_rechecks_archived_session(self):
        entered, release = threading.Event(), threading.Event()
        original = self.app.progress_logs.tool_detail
        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(3):
                raise AssertionError('test read gate not released')
            return original(*args, **kwargs)
        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(self.app.progress_logs, 'tool_detail', side_effect=delayed):
            reading = pool.submit(self.app.progress_tool_detail, self.sid, **self.filters)
            self.assertTrue(entered.wait(1))
            try:
                self.assertTrue(pool.submit(self.app.hide_session, self.sid, True).result(1)['ok'])
            finally:
                release.set()
            with self.assertRaises(ValueError):
                reading.result(2)
        with patch.object(self.app.progress_logs, 'tool_detail') as read:
            with self.assertRaises(ValueError):
                self.app.progress_tool_detail(self.sid, **self.filters)
            read.assert_not_called()

    def test_route_requires_auth_origin_valid_filters_and_visible_session(self):
        server = Server(self.app, 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        def shutdown():
            server.shutdown()
            server.server_close()
            worker.join(2)
        self.addCleanup(shutdown)
        params = dict(id=self.sid, runId='run-one', toolUseId='one', tool='Read', parentToolUseId='')
        def fetch(changes=None, headers=None):
            request = Request(server.origin + '/api/progress/tool?' + urlencode({**params, **(changes or {})}),
                headers=headers if headers is not None else {'Authorization': 'Bearer ' + self.app.token})
            with urlopen(request, timeout=3) as response:
                return json.loads(response.read())
        self.assertEqual('saved input', fetch()['records'][0]['text'])
        self.assertFalse(fetch({'parentToolUseId': 'other'})['available'])
        for headers in ({}, {'Authorization': 'Bearer bad'},
                        {'Authorization': 'Bearer ' + self.app.token, 'Origin': 'https://invalid.example'}):
            with self.subTest(headers=list(headers)), self.assertRaises(HTTPError) as error:
                fetch(headers=headers)
            self.assertEqual(403, error.exception.code)
        for changes in (dict(id='../bad'), dict(id=str(uuid.uuid4())), dict(runId=''), dict(toolUseId=''), dict(tool='')):
            with self.subTest(changes=changes), self.assertRaises(HTTPError) as error:
                fetch(changes)
            self.assertEqual(400, error.exception.code)
        self.app.hide_session(self.sid, True)
        with self.assertRaises(HTTPError) as error:
            fetch()
        self.assertEqual(400, error.exception.code)


if __name__ == '__main__':
    unittest.main()
