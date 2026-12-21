"""Read-only answer UUID matching on known local JSONL fixtures."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from local_app.answer_boundary import resolve_answer, verify_boundary
from local_app.session_import import SessionImporter


def _uuid():
    return str(uuid.uuid4())


def _turn(question, *answers):
    run = uuid.uuid4().hex
    return [dict(role=role, text=text, entryId=uuid.uuid4().hex, runId=run)
            for role, text in [('user', question), *(('assistant', a) for a in answers)]]


def _line(row):
    return json.dumps(row, ensure_ascii=False).encode('utf-8') + b'\r\n'


class AnswerBoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = self.root / '한글 업무'
        self.workspace.mkdir()
        self.sid = _uuid()
        self.path = self.root / 'projects' / 'task' / (self.sid + '.jsonl')
        self.path.parent.mkdir(parents=True)
        self.reader = SessionImporter(self.root)
        self.rows = []

    def row(self, kind, content='', **attrs):
        row = dict(type=kind, uuid=_uuid(), sessionId=self.sid, cwd=str(self.workspace),
                   parentUuid=self.rows[-1].get('uuid') if self.rows else None,
                   message=dict(role=kind, content=content))
        row.update(attrs)
        self.rows.append(row)
        return row

    def write(self):
        data = b''.join(_line(r) for r in self.rows)
        self.path.write_bytes(data)
        return data

    def resolve(self, messages, selected=-1, **kwargs):
        return resolve_answer(self.reader, self.sid, self.workspace,
                              messages, messages[selected]['entryId'], **kwargs)

    def test_legacy_exact_middle_answer_preserves_long_text_and_raw_prefix_identity(self):
        long = '기준과 수치 ' * 11000
        app = _turn('처음', '답변') + _turn('질문', long) + _turn('나중', '후속')
        self.row('user', '처음')
        self.row('assistant', '답변')
        self.row('user', '질문')
        self.rows.append(dict(type='api-request', sessionId=self.sid, private='필터링되는 메타데이터'))
        uid = self.row('assistant', long, parentUuid=self.rows[-2]['uuid'])['uuid']
        prefix = hashlib.sha256(self.write()).hexdigest()
        self.row('user', '나중')
        self.row('assistant', '후속')
        original = self.write()
        with patch.object(self.reader, '_records', wraps=self.reader._records) as scan:
            self.assertEqual(self.resolve(app, 3, with_fingerprint=True), (uid, prefix))
            scan.assert_called_once()
        self.assertEqual(verify_boundary(self.reader, self.sid, self.workspace, uid), prefix)
        self.assertEqual(self.path.read_bytes(), original)
        self.rows[3]['private'] = '이전 기록 변경'
        self.write()
        self.assertNotEqual(verify_boundary(self.reader, self.sid, self.workspace, uid), prefix)
        for mode in (True, False):
            loaded = self.reader.load(self.sid, sync=mode)
            self.assertNotIn('_nativeUuid', str(loaded))
            self.assertNotIn('이전 기록 변경', str(loaded))

    def test_tool_roundtrip_and_multi_block_preserve_last_terminal_record(self):
        self.row('user', [{'type':'text', 'text':'요청'}])
        self.row('attachment')
        step = self.row('assistant', [{'type':'text', 'text':'확인 중'}, {'type':'tool_use'}])
        self.row('user', [{'type':'tool_result', 'content':'hidden tool payload'}])
        self.row('assistant', [{'type':'thinking'}])
        final = self.row('assistant', [{'type':'text','text':'결과'}, {'type':'text','text':'완료'}])
        self.write()
        app = _turn('요청', '확인 중', '결과', '완료')
        self.assertEqual(self.resolve(app), final['uuid'])
        for target in (1, 2):
            with self.assertRaises(ValueError):
                self.resolve(app, target)
        with self.assertRaises(ValueError):
            verify_boundary(self.reader, self.sid, self.workspace, step['uuid'])
        self.row('assistant', [{'type':'tool_use'}])
        self.write()
        with self.assertRaises(ValueError):
            verify_boundary(self.reader, self.sid, self.workspace, final['uuid'])

    def test_competing_exchanges_require_distinct_neighbour_or_exact_persisted_uuid(self):
        self.row('user', '동일')
        a = self.row('assistant', '동일 답변')
        self.row('user', '중간 조건')
        self.row('assistant', '확인')
        self.row('user', '동일')
        b = self.row('assistant', '동일 답변')
        self.write()
        app = _turn('동일', '동일 답변')
        with self.assertRaises(ValueError):
            self.resolve(app)
        adjacent = _turn('중간 조건', '확인')
        self.assertEqual(self.resolve(app + adjacent, 1), a['uuid'])
        self.assertEqual(self.resolve(adjacent + app), b['uuid'])
        for row in (a, b):
            app[-1]['_nativeUuid'] = row['uuid']
            self.assertEqual(self.resolve(app), row['uuid'])
        app[-1]['_nativeUuid'] = _uuid()
        with self.assertRaises(ValueError):
            self.resolve(adjacent + app)

    def test_uuid_alone_never_overrides_wrong_prompt_run_or_incomplete_answer(self):
        self.row('user', '질문')
        uid = self.row('assistant', '답변')['uuid']
        self.write()
        for key, value, index in (('text', '다른 질문', 0), ('text', '다른 답변', 1),
                                  ('runId', 'other', 0), ('interrupted', True, 1),
                                  ('backgroundReply', True, 1), ('pending', True, 1)):
            with self.subTest(key=key):
                app = _turn('질문', '답변')
                app[-1]['_nativeUuid'] = uid
                app[index][key] = value
                with self.assertRaises(ValueError):
                    self.resolve(app)

    def test_legacy_never_uses_a_later_copy_when_order_would_reverse(self):
        self.row('user', '나중 질문')
        self.row('assistant', '나중 답변')
        self.row('user', '질문')
        self.row('assistant', '답변')
        self.write()
        app = _turn('질문', '답변') + _turn('/context', '조회') + _turn('나중 질문', '나중 답변')
        for selected in (1, 5):
            with self.assertRaises(ValueError):
                self.resolve(app, selected)

    def test_legacy_does_not_infer_a_match_from_forward_parent_references(self):
        self.row('user', '질문')
        self.row('assistant', '답변')
        self.rows.reverse()
        self.row('user', '이후', parentUuid=self.rows[0]['uuid'])
        self.write()
        with self.assertRaises(ValueError):
            self.resolve(_turn('질문', '답변'))

    def test_ignores_abandoned_and_sidechain_messages(self):
        root = self.row('user', '질문')
        abandoned = self.row('assistant', '이전 답변')
        active = self.row('assistant', '최종 답변', parentUuid=root['uuid'])
        self.row('assistant', '최종 답변', isSidechain=True)
        self.row('assistant', '최종 답변', sessionId=_uuid())
        self.write()
        self.assertEqual(self.resolve(_turn('질문', '최종 답변')), active['uuid'])
        with self.assertRaises(ValueError):
            verify_boundary(self.reader, self.sid, self.workspace, abandoned['uuid'])
        with self.assertRaises(ValueError):
            self.resolve(_turn('질문', '이전 답변'))

    def test_malformed_duplicate_or_truncated_chain_and_other_workspaces_fail_closed(self):
        q = self.row('user', '질문')
        a = self.row('assistant', '답변')
        for values in (dict(parentUuid=_uuid()), dict(parentUuid=a['uuid']), dict(uuid=q['uuid']),
                       dict(uuid='unknown'), dict(isReplay=True), dict(isApiErrorMessage=True),
                       dict(cwd=str(self.root)), dict(parent_tool_use_id='child')):
            with self.subTest(values=values), patch.dict(a, values):
                self.write()
                with self.assertRaises(ValueError):
                    self.resolve(_turn('질문', '답변'))
        self.write()
        with self.path.open('ab') as stream:
            stream.write(b'{"type": "user"')
        with self.assertRaises(ValueError):
            self.resolve(_turn('질문', '답변'))

    def test_file_and_handoff_prompt_wrappers_require_exact_input(self):
        files = [str(self.workspace / '지금은 없는 파일.txt')]
        prompt = '질문\n\n사용자가 선택한 원본 파일 경로(JSON):\n' + json.dumps(files, ensure_ascii=False)
        q = self.row('user', prompt)
        a = self.row('assistant', '답변')
        self.write()
        app = _turn('질문', '답변')
        with self.assertRaises(ValueError):
            self.resolve(app)
        app[0]['files'] = files
        self.assertEqual(self.resolve(app), a['uuid'])
        q['message']['content'] += '\n인계문'
        self.write()
        with self.assertRaises(ValueError):
            self.resolve(app)
        app[0]['_handoffPromptDigest'] = hashlib.sha256(q['message']['content'].encode()).hexdigest()
        self.assertEqual(self.resolve(app), a['uuid'])

    def test_legacy_cannot_jump_to_a_duplicate_after_compaction(self):
        first = self.row('user', '질문')
        old = self.row('assistant', '답변')
        self.row('user', '후속')
        last = self.row('assistant', '나중 내용')
        self.row('system', parentUuid=None, subtype='compact_boundary', logicalParentUuid=last['uuid'])
        self.row('user', '후속 대화 요약', isCompactSummary=True)
        self.row('user', '질문')
        new = self.row('assistant', '답변')
        self.write()
        legacy = _turn('질문', '답변')
        with self.assertRaises(ValueError):
            self.resolve(legacy)
        legacy[-1]['_nativeUuid'] = old['uuid']
        with self.assertRaises(ValueError):
            self.resolve(legacy)
        legacy[-1]['_nativeUuid'] = new['uuid']
        self.assertEqual(self.resolve(legacy), new['uuid'])
        # A short answer shared by different prompts is still distinguishable.
        first['message']['content'] = '다른 질문'
        self.write()
        self.assertEqual(self.resolve(_turn('질문', '답변')), new['uuid'])

    def test_never_cross_clear_or_compaction_to_find_an_old_similar_exchange(self):
        self.row('user', '질문')
        self.row('assistant', '답변')
        self.row('user', '/clear')
        self.row('assistant', '초기화됨')
        self.write()
        with self.assertRaises(ValueError):
            self.resolve(_turn('질문', '답변'))
        self.row('system', parentUuid=None, subtype='compact_boundary')
        self.row('user', '요약', isCompactSummary=True)
        self.row('user', '새 요청')
        uid = self.row('assistant', '새 답변')['uuid']
        self.write()
        with self.assertRaises(ValueError):
            self.resolve(_turn('질문', '답변'))
        self.assertEqual(self.resolve(_turn('새 요청', '새 답변')), uid)
