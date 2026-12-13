"""Cross-work references opt into one bounded, saved answer, never a session import."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
import uuid

from local_app import bookmark_files, bookmark_references
from local_app.history import HistoryStore
from local_app.server import LocalApp, Server


def message(role, run, text, **extra):
    return dict(role=role, runId=run, entryId=uuid.uuid4().hex, text=text, **extra)


class BookmarkReferenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / 'state'
        self.source, self.target, self.other = (str(uuid.uuid4()) for _ in range(3))
        rows = [
            message('user', 'early', 'SECRET older question'),
            message('assistant', 'early', 'SECRET older answer'),
            message('user', 'prior', '어제 수량\n\n〔표 인용 1〕 SECRET\n내역'),
            message('assistant', 'prior', '어제 10개'),
            message('assistant', 'early', 'SECRET late reply', backgroundReply=True),
            message('user', 'current', '오늘 수량\r\n\r\n〔책갈피 참고〕\nSECRET citation',
                    files=[str(self.root / 'SECRET.txt')], _handoffPromptDigest='a' * 64),
            message('assistant', 'current', '오늘 12개'),
            message('user', 'next', 'SECRET future turn'),
        ]
        self.entry = rows[-2]['entryId']
        HistoryStore(self.state).save([
            dict(id=sid, title=title, workspace=str(self.root), created=1, updated=2, messages=body)
            for sid, title, body in [(self.source, '출하', rows), (self.target, '계획', []), (self.other, '기타', [])]
        ])
        self.app = LocalApp(self.state, demo=True)
        self.addCleanup(self.app.close)
        self.library = self.app.message_library
        self.request = {'id': self.source, 'entryId': self.entry, 'targetId': self.target}
        self.mark(True)

    def mark(self, enabled):
        self.library.change(self.app, {'id': self.source, 'entryId': self.entry, 'bookmarked': enabled})

    def preview(self, **options):
        return bookmark_references.preview(self.app, self.request | options)

    def test_cold_snapshot_is_read_only_detached_and_opt_in(self):
        original = self.library.path.read_bytes()
        read = self.app.history.read_body

        def detached(item):
            self.assertFalse(self.app.lock._is_owned())
            self.assertEqual(item['id'], self.source)
            return read(item)

        with patch.object(self.app.history, 'read_body', side_effect=detached), \
                patch.object(HistoryStore, '_write', side_effect=AssertionError('unexpected write')), \
                patch.object(self.app, 'get', side_effect=AssertionError('unexpected hydration')):
            answer = self.preview()
            self.assertEqual('오늘 12개', answer['answer'])
            self.assertEqual('', answer['context'])
            self.assertEqual([], answer['excerpts'])
            self.assertEqual('출하', answer['title'])
            self.assertTrue(answer['canQuestion'] and answer['canPrevious'])
            self.assertFalse(answer['truncated'])
            self.assertRegex(answer['revision'], r'^[a-f0-9]{64}$')
            question = self.preview(context='question', revision=answer['revision'])
            self.assertEqual('오늘 수량', question['context'])
            previous = self.preview(context='previous', revision=answer['revision'])
            self.assertEqual(answer['revision'], previous['revision'])
            self.assertIn('어제 수량', previous['context'])
            self.assertIn('어제 10개', previous['context'])
            self.assertIn('오늘 수량', previous['context'])
            for result in (answer, question, previous):
                self.assertNotIn('SECRET', json.dumps(result))
        self.assertEqual(original, self.library.path.read_bytes())
        self.assertFalse(self.app._history_access)
        self.assertTrue(all(s['_historyUnloaded'] for s in self.app.sessions.values()))

    def test_hot_background_answer_uses_only_its_own_question(self):
        rows = self.app.get(self.source)['messages']
        answer = rows.pop(-2)
        rows.append(message('assistant', 'next', 'SECRET foreground'))
        rows.append(dict(answer, backgroundReply=True))
        self.assertEqual('오늘 수량', self.preview(context='question')['context'])
        self.assertNotIn('SECRET', self.preview(context='previous')['context'])
        rows.insert(-1, message('user', 'current', 'SECRET ambiguous'))
        self.assertFalse(self.preview()['canQuestion'])
        with self.assertRaises(ValueError):
            self.preview(context='question')
        rows[-1].pop('runId')
        with patch.object(bookmark_files, 'candidates') as candidates:
            self.assertFalse(self.preview()['canPrevious'])
            candidates.assert_not_called()

    def test_no_previous_across_clear_incomplete_or_detached_history(self):
        rows = self.app.get(self.source)['messages']
        rows[2]['text'] = '/clear'
        self.assertFalse(self.preview()['canPrevious'])
        rows[2]['text'] = '어제'
        rows.insert(5, message('user', 'incomplete', '중단된 질문'))
        self.assertFalse(self.preview()['canPrevious'])
        with self.assertRaises(ValueError):
            self.preview(context='previous')
        rows[-3]['text'] = '〔책갈피 참고〕\nSECRET'
        self.assertFalse(self.preview()['canQuestion'])
        rows[-2]['workspaceDetached'] = True
        with patch.object(bookmark_files, 'candidates') as candidates:
            self.assertEqual([], self.preview()['files'])
            candidates.assert_not_called()

    def test_caps_preserve_each_context_turn_and_stale_revisions_fail(self):
        rows = self.app.get(self.source)['messages']
        rows[3]['text'] = '긴' * 3000
        short = self.preview(context='previous')
        self.assertFalse(short['truncated'])
        self.assertIn(rows[3]['text'], short['context'])
        rows[2]['text'], rows[3]['text'], rows[5]['text'] = 'A' * 8000, 'B' * 8000, 'C' * 8000
        self.assertFalse(self.preview()['truncated'])
        self.assertEqual(4000, len(self.preview(context='question')['context']))
        previous = self.preview(context='previous')
        self.assertTrue(previous['truncated'])
        self.assertLessEqual(len(previous['context']), 4000)
        for letter in 'ABC':
            self.assertIn(letter * 100, previous['context'])
        rows[-2]['text'] = '답' * 13000
        answer = self.preview()
        self.assertEqual(12000, len(answer['answer']))
        self.assertTrue(answer['truncated'])
        with self.assertRaises(ValueError):
            self.preview(revision=previous['revision'])
        with self.assertRaises(ValueError):
            self.preview(revision=answer['revision'], targetId=self.other)
        rows[-2]['text'] += '바뀐 끝부분'
        with self.assertRaises(ValueError):
            self.preview(revision=answer['revision'])

    def test_only_explicit_opaque_candidates_are_read_and_projected(self):
        keys = [str(n) * 32 for n in range(4)]
        files = {key: dict(name=f'{n}.txt', kind='input' if n == 0 else 'result', path='SECRET')
                 for n, key in enumerate(keys)}

        def excerpt(app, sid, candidate, snapshot=None):
            self.assertFalse(app.lock._is_owned())
            self.assertEqual(self.source, sid)
            return dict(name=candidate['name'], text='본문', truncated=True, path='SECRET')

        with patch.object(bookmark_files, 'candidates', return_value=files) as listing, \
                patch.object(bookmark_files, 'excerpt', side_effect=excerpt) as read:
            info = self.preview()
            listing.assert_called_once()
            self.assertEqual((self.app, self.source, 'current'), listing.call_args.args[:3])
            self.assertEqual('user', listing.call_args.args[3]['role'])
            self.assertEqual([str(self.root / 'SECRET.txt')], listing.call_args.args[3]['files'])
            self.assertEqual([], info['excerpts'])
            for selection in (keys, keys[:1] * 2, [keys[0], 'f' * 32], ['../file'], [{}], None):
                with self.assertRaises(ValueError):
                    self.preview(files=selection)
            with self.assertRaises(ValueError):
                self.preview(files=keys[:1], revision='0' * 64)
            read.assert_not_called()
            pick = self.preview(files=keys[2::-1], revision=info['revision'])
            self.assertEqual(3, read.call_count)
            self.assertEqual(keys[2::-1], [e['key'] for e in pick['excerpts']])
            self.assertTrue(all(e['truncated'] and e['text'] == '본문' for e in pick['excerpts']))
            self.assertFalse(pick['truncated'])
            self.assertNotIn('SECRET', json.dumps(pick))

    def test_actual_input_and_result_select_only_current_file_text_without_path_or_grant(self):
        attached, result = self.root / '수량.csv', self.root / '보고서.md'
        attached.write_bytes('수량\n12'.encode('utf-8'))
        result.write_text('실적', encoding='utf-8')
        source = self.app.get(self.source)
        self.app.workspace_preferences.approve(source['workspace'])
        source['trusted'] = True
        source['messages'][-3]['files'] = [str(attached)]
        source['artifacts'] = [dict(path=str(result), name=result.name, runId='current',
                                    change='created', attribution='tool', observedAt=1)]
        info = self.preview()
        self.assertEqual(['input', 'result'], [row['kind'] for row in info['files']])
        self.assertEqual([], info['excerpts'])
        input_key, output_key = [row['key'] for row in info['files']]
        picked = self.preview(revision=info['revision'], files=[input_key], context='question')
        self.assertEqual('오늘 수량', picked['context'])
        self.assertEqual(['수량\n12'], [row['text'] for row in picked['excerpts']])
        result.write_text('오늘 실적', encoding='utf-8')
        output = self.preview(revision=info['revision'], files=[output_key])
        self.assertEqual(['오늘 실적'], [row['text'] for row in output['excerpts']])
        self.assertNotIn(str(self.root), str(output))
        self.assertTrue(self.app.sessions[self.target]['_historyUnloaded'])
        self.assertFalse(self.app.result_file_access.pending)

    def test_trusted_cold_preview_uses_one_body_per_request_and_checks_each_read(self):
        source = self.app.get(self.source)
        self.app.workspace_preferences.approve(source['workspace'])
        source['trusted'] = True
        paths = [self.root / name for name in ('요청.md', '입력.csv', '결과.txt')]
        for path in paths:
            path.write_text(path.stem, encoding='utf-8')
        source['messages'][-3]['files'] = [str(path) for path in paths[:2]]
        source['artifacts'] = [dict(path=str(paths[2]), name=paths[2].name, runId='current',
                                    change='created', attribution='tool', observedAt=1)]
        self.app.save(self.source)
        self.app.history.compact(source)
        before = dict(self.app._history_access)
        with (patch.object(self.app.history, 'read_body', wraps=self.app.history.read_body) as read,
              patch.object(self.app, 'get', side_effect=AssertionError('unexpected hydration'))):
            listing = self.preview()
            self.assertEqual(1, read.call_count)
            keys = [row['key'] for row in listing['files']]
            self.assertEqual(3, len(keys))
            picked = self.preview(files=keys, revision=listing['revision'])
            self.assertEqual(2, read.call_count)
            self.assertEqual([path.stem for path in paths], [f['text'] for f in picked['excerpts']])

            excerpt = bookmark_files.excerpt

            def revoke_after_first(*args):
                value = excerpt(*args)
                source['trusted'] = False
                return value

            with (patch.object(bookmark_files, 'excerpt', side_effect=revoke_after_first),
                  patch.object(bookmark_files.reader, '_text', wraps=bookmark_files.reader._text) as extract,
                  self.assertRaises(ValueError)):
                self.preview(files=keys, revision=listing['revision'])
            self.assertEqual(3, read.call_count)
            self.assertEqual(1, extract.call_count)
        self.assertTrue(source['_historyUnloaded'])
        self.assertEqual(before, self.app._history_access)

    def test_require_valid_fields_visible_distinct_work_and_actual_mark(self):
        chat = self.app.create(kind='chat')['id']
        with patch.object(self.app.history, 'read_body', side_effect=AssertionError('unexpected read')):
            for invalid in (dict(targetId=self.source), dict(id=chat), dict(targetId=chat),
                            dict(targetId=str(uuid.uuid4())), dict(id='../source'), dict(targetId=[]),
                            dict(path='private'), dict(context='all'), dict(revision=None), dict(entryId='0' * 32)):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    self.preview(**invalid)
            for sid in (self.source, self.target):
                self.app.session_visibility.set_hidden(sid, True)
                with self.assertRaises(ValueError):
                    self.preview()
                self.app.session_visibility.set_hidden(sid, False)
                self.app.sessions[sid]['_removingFromList'] = True
                with self.assertRaises(ValueError):
                    self.preview()
                self.app.sessions[sid].pop('_removingFromList')
            self.mark(False)
            with self.assertRaises(ValueError):
                self.preview()

    def test_stale_missing_non_answer_duplicate_and_unreadable_history_fail_closed(self):
        path = self.state / 'history-sessions' / (self.source + '.json')
        data = path.read_bytes()
        path.write_bytes(b'{')
        with self.assertRaises(ValueError):
            self.preview()
        self.assertIsNone(self.app.history.warning)
        path.write_bytes(data)
        rows = self.app.get(self.source)['messages']
        for role in ('user', 'tool', 'system'):
            rows[-2]['role'] = role
            with self.assertRaises(ValueError):
                self.preview()
        rows[-2]['role'] = 'assistant'
        rows.append(rows[-2].copy())
        with self.assertRaises(ValueError):
            self.preview()
        del rows[-3:]
        with self.assertRaises(ValueError):
            self.preview()

    def test_visibility_and_marks_rechecked_after_read(self):
        for sid in (self.target, self.source):
            def archive(*args):
                self.app.session_visibility.set_hidden(sid, True)
                return {}

            with patch.object(bookmark_files, 'candidates', side_effect=archive), self.assertRaises(ValueError):
                self.preview()
            self.app.session_visibility.set_hidden(sid, False)
        with patch.object(bookmark_files, 'candidates', side_effect=lambda *args: self.mark(False) or {}), \
                self.assertRaises(ValueError):
            self.preview()

    def test_authenticated_loopback_preview_only(self):
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        http = build_opener(ProxyHandler({}))

        def post(data, auth=True):
            headers = {'Content-Type': 'application/json', 'Origin': server.origin}
            if auth:
                headers['Authorization'] = 'Bearer ' + self.app.token
            try:
                reply = http.open(Request(server.origin + '/api/bookmark/preview', headers=headers,
                                          data=json.dumps(data).encode()), timeout=5)
            except HTTPError as exc:
                reply = exc
            with reply:
                return reply.status, json.load(reply)

        self.assertEqual(403, post(self.request, False)[0])
        self.assertEqual(400, post(dict(self.request, path='private'))[0])
        status, result = post(self.request)
        self.assertEqual(200, status)
        self.assertEqual('오늘 12개', result['answer'])
        self.assertEqual('', result['context'])
        self.assertFalse(self.app._history_access)
