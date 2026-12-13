"""Search and bookmark contracts use isolated local app state and no CLI."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
import uuid

from local_app.history import HistoryStore
from local_app.server import LocalApp, Server


class MessageLibraryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / 'state'

    def start(self):
        self.app = LocalApp(self.state, demo=True)
        self.addCleanup(self.app.close)
        self.library = self.app.message_library

    def seed(self, count=1, messages=1):
        history = [dict(id=str(uuid.uuid4()), title=f'점검 {i}', workspace=str(self.root),
                        created=i + 1, updated=i + 1, pinned=False, sessionId=None,
                        messages=[dict(role='assistant', text=f'보고서 {j}') for j in range(messages)])
                   for i in range(count)]
        HistoryStore(self.state).save(history)
        self.start()
        return [x['id'] for x in history]

    def page(self, query='보고서', *, saved=False, kind='work', cursor=None, disconnected=None):
        return self.library.page(self.app, {'query': query, 'kind': kind, 'cursor': cursor},
                                 saved=saved, disconnected=disconnected)

    def mark(self, sid, key, value=True):
        return self.library.change(self.app, {'id': sid, 'entryId': key, 'bookmarked': value})

    def test_search_does_not_hydrate_dormant_chats_or_hold_app_lock(self):
        ids = self.seed(42)
        called = []
        read = self.app.history.read_body

        def detached(meta):
            self.assertFalse(self.app.lock._is_owned())
            called.append(meta['id'])
            return read(meta)

        with patch.object(self.app.history, 'read_body', side_effect=detached):
            self.app.bootstrap()
            self.app.attention()
            self.assertEqual([], called)
            page = self.page('일치 없음')
            self.assertTrue(page['cursor'])
            self.assertGreater(len(called), 0)
            self.assertLessEqual(len(called), 20)
            self.assertEqual(list(reversed(ids))[:len(called)], called)
            self.assertIsNone(self.page(disconnected=lambda _: True))
        self.assertTrue(all(item['_historyUnloaded'] for item in self.app.sessions.values()))
        self.assertFalse(self.app._history_access)
        self.assertIsNone(self.app.history.warning)

    def test_previous_and_next_pages_resume_at_exact_entry_and_isolate_queries(self):
        sid, = self.seed(messages=61)
        first = self.page()
        self.assertEqual(20, len(first['items']))
        self.assertEqual('보고서 60', first['items'][0]['snippet'])
        self.app.emit(sid, 'assistant', {'text': '보고서 최신'})
        second = self.page(cursor=first['cursor'])
        third = self.page(cursor=second['cursor'])
        fourth = self.page(cursor=third['cursor'])
        self.assertIsNone(fourth['cursor'])
        self.assertEqual([f'보고서 {n}' for n in range(60, -1, -1)],
                         [row['snippet'] for page in (first, second, third, fourth) for row in page['items']])
        again = self.page(cursor=second['pageCursor'])
        self.assertEqual(second['items'], again['items'])
        self.assertEqual(third['items'], self.page(cursor=again['cursor'])['items'])
        for invalid in (dict(saved=True), dict(kind='chat'), dict(query='다른 질문')):
            with self.assertRaises(ValueError):
                self.page(cursor=again['cursor'], **invalid)
        self.page('다른 질문')
        with self.assertRaises(ValueError):
            self.page(cursor=first['cursor'])

    def test_visibility_content_mode_and_message_status(self):
        sid, other = self.seed(2)
        self.app.session_visibility.set_hidden(other, True)
        chat = self.app.create(kind='chat')['id']
        self.app.emit(chat, 'assistant', {'text': '보고서 채팅'})
        item = self.app.get(sid)
        item['messages'].append(dict(role='user', text='보고서 USER',
                                     files=['C:/private'], _handoffPromptDigest='private'))
        item['handoff'] = {'summary': 'private'}
        item['artifacts'] = [{'name': 'private'}]
        self.app.emit(sid, 'assistant_delta', {'text': 'private', 'messageId': 'live'})
        self.assertEqual([], self.page('private')['items'])
        self.assertEqual([chat], [r['id'] for r in self.page(kind='chat')['items']])
        self.assertEqual([sid, sid], [r['id'] for r in self.page()['items']])
        prompt, = self.page('user')['items']
        with self.assertRaises(ValueError):
            self.mark(sid, prompt['entryId'])
        item.pop('handoff')
        item['artifacts'] = []
        item['_removingFromList'] = True
        self.assertFalse(self.page()['items'])
        item.pop('_removingFromList')
        # A transiently invalid cold file cannot poison unrelated sessions.
        self.app.session_visibility.set_hidden(other, False)
        (self.state / 'history-sessions' / (other + '.json')).write_text('{', encoding='utf-8')
        self.assertEqual(1, self.page()['skipped'])
        self.assertIsNone(self.app.history.warning)

    def test_concurrent_archive_hides_earlier_hit_and_pending_queue_is_private(self):
        first, second = self.seed(2)
        self.app.get(second).update(trusted=True, state='running')
        self.app.dispatch.action(second, {'action': 'enqueue', 'text': 'UNSENT private', 'attachments': []})
        self.assertFalse(self.page('UNSENT')['items'])
        read = self.app.history.read_body

        def hide_before_return(meta):
            if meta['id'] == first:
                self.app.session_visibility.set_hidden(second, True)
            return read(meta)

        with patch.object(self.app.history, 'read_body', side_effect=hide_before_return), \
                patch('local_app.message_library.SCAN_SECONDS', 10):
            result = self.page()
        self.assertEqual([first], [row['id'] for row in result['items']])

    def test_delete_never_waits_for_bookmarks_under_the_app_lock(self):
        self.start()
        sid = self.app.create(kind='chat')['id']
        self.app.emit(sid, 'assistant', {'text': '저장'})
        entry = self.app.session_response(sid)['messages'][0]['entryId']
        self.mark(sid, entry)
        cleanup = self.library.delete_session

        def check(owner):
            self.assertFalse(self.app.lock._is_owned())
            cleanup(owner)

        with patch.object(self.library, 'delete_session', side_effect=check):
            self.assertFalse(self.app.delete_chat(sid, True)['cleanupPending'])
        self.assertNotIn(sid, self.library.path.read_text())

    def test_delete_cannot_confirm_cleanup_of_corrupt_bookmarks(self):
        self.state.mkdir()
        path = self.state / 'answer-bookmarks.json'
        path.write_bytes(b'broken')
        self.start()
        with self.assertRaises(ValueError):
            self.library.delete_session(str(uuid.uuid4()))
        self.assertEqual(b'broken', path.read_bytes())

    def test_bookmark_persists_only_reference_and_survives_archive(self):
        sid, other = self.seed(2)
        answer = self.page()['items'][1]
        entry = answer['entryId']
        with self.assertRaises(ValueError):
            self.mark(other, entry)
        self.mark(sid, entry)
        self.assertFalse(any('messages' in x for x in self.app.sessions.values()))
        self.assertEqual(entry, self.page('점검 0', saved=True)['items'][0]['entryId'])
        before = self.library.path.read_bytes()
        self.assertNotIn('보고서', before.decode())
        self.assertEqual({sid, entry}, set(json.loads(before)['entries'][0][:2]))
        self.mark(sid, entry)
        self.assertEqual(before, self.library.path.read_bytes())
        self.app.close()
        self.start()
        self.assertTrue(self.app.session_response(sid)['messages'][0]['bookmarked'])
        self.app.hide_session(sid, True)
        self.assertFalse(self.page('', saved=True)['items'])
        self.app.restore_session(sid)
        self.assertEqual(entry, self.page('', saved=True)['items'][0]['entryId'])
        with patch.object(HistoryStore, '_write', side_effect=OSError):
            with self.assertRaises(ValueError):
                self.mark(sid, entry, False)
        self.assertTrue(self.page('', saved=True)['items'])
        self.mark(sid, entry, False)
        self.assertFalse(self.page('', saved=True)['items'])

    def test_legacy_repeated_text_and_retention_never_retarget(self):
        sid, = self.seed(messages=150)
        path = self.state / 'history-sessions' / (sid + '.json')
        old = json.loads(path.read_bytes())
        for row in old['messages']:
            row.pop('entryId')
            row['text'] = '같은 답변'
        path.write_text(json.dumps(old), encoding='utf-8')
        untouched = path.read_bytes()
        latest = self.page('같은 답변')['items'][0]
        rows = self.app.session_response(sid)['messages']
        self.assertEqual(150, len({r['entryId'] for r in rows}))
        self.assertEqual(rows[-1]['entryId'], latest['entryId'])
        self.mark(sid, rows[0]['entryId'])
        self.mark(sid, rows[1]['entryId'])
        self.assertEqual(untouched, path.read_bytes())
        self.app.emit(sid, 'assistant', {'text': '같은 답변'})
        self.app.close()
        self.start()
        marks = {r['entryId']: r for r in self.page('', saved=True)['items']}
        self.assertTrue(marks[rows[0]['entryId']]['missing'])
        self.assertFalse(marks[rows[1]['entryId']]['missing'])
        after = self.app.session_response(sid)['messages']
        self.assertEqual(rows[1]['entryId'], after[0]['entryId'])
        self.assertTrue(after[0]['bookmarked'])
        self.assertNotIn('bookmarked', after[-1])
        self.mark(sid, rows[0]['entryId'], False)

    def test_chat_deletion_and_bookmark_pagination_do_not_skip_following_hits(self):
        self.start()
        sid = self.app.create(kind='chat')['id']
        self.app.get(sid)['messages'] = [dict(role='assistant', text=f'예시 {i}') for i in range(22)]
        rows = self.app.session_response(sid)['messages']
        for row in rows:
            self.mark(sid, row['entryId'])
        first = self.page('', saved=True, kind='chat')
        self.mark(sid, first['items'][0]['entryId'], False)
        second = self.page('', saved=True, kind='chat', cursor=first['cursor'])
        self.assertEqual(['예시 1', '예시 0'], [x['snippet'] for x in second['items']])
        self.assertFalse(self.app.delete_chat(sid, True)['cleanupPending'])
        self.assertNotIn(sid, self.library.path.read_text())

    def test_live_answer_and_same_stream_id_distinct_from_history_location(self):
        sid, = self.seed()
        for kind in ('assistant', 'background_assistant'):
            self.app.emit(sid, kind, {'messageId': 'same', 'text': '보고서 완료'})
            event = self.app.get(sid)['events'][-1]['data']
            self.assertEqual(event['entryId'], self.page()['items'][0]['entryId'])
            self.mark(sid, event['entryId'])
        self.assertEqual(2, len(self.page('', saved=True)['items']))

    def test_loopback_auth_and_http_send_contract(self):
        self.start()
        server = Server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        http = build_opener(ProxyHandler({}))
        sid = self.app.create(kind='chat')['id']

        def post(path, body, auth=True):
            headers = {'Content-Type': 'application/json', 'Origin': server.origin}
            if auth:
                headers['Authorization'] = 'Bearer ' + self.app.token
            try:
                reply = http.open(Request(server.origin + '/api/' + path, headers=headers,
                                          data=json.dumps(body).encode()), timeout=5)
            except HTTPError as exc:
                reply = exc
            with reply:
                return reply.status, json.load(reply)

        for path in ('bookmarks', 'bookmark', 'message-search'):
            self.assertEqual(403, post(path, {}, auth=False)[0])
            self.assertEqual(400, post(path, {'kind': 'chat', 'path': 'private.file'})[0])
        for query in ('', '  ', 'A' * 161, None):
            self.assertEqual(400, post('message-search', {'kind': 'chat', 'query': query})[0])
        status, response = post('send', {'id': sid, 'text': '검색 확인', 'attachments': []})
        self.assertEqual(200, status)
        status, result = post('message-search', {'kind': 'chat', 'query': '검색 확인'})
        self.assertEqual(response['entryId'], result['items'][0]['entryId'])
        reply = self.app.session_response(sid)['messages'][-1]
        self.assertEqual(200, post('bookmark', {'id': sid, 'entryId': reply['entryId'], 'bookmarked': True})[0])
        self.assertEqual(reply['entryId'], post('bookmarks', {'kind': 'chat'})[1]['items'][0]['entryId'])
