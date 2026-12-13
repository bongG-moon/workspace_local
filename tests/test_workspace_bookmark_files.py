"""Local file reference contracts. No CLI, network, external apps or user state."""
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from local_app import bookmark_files as files
from local_app.server import LocalApp


class BookmarkFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'source'
        self.root.mkdir()
        self.state = self.base / 'state'
        self.app = LocalApp(self.state, demo=True)
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(self.root), trusted=True)['id']
        self.item = self.app.sessions[self.sid]
        self.source = self.base / '첨부.csv'
        self.source.write_bytes('분기,실적\n1,123'.encode('cp949'))
        self.question = dict(role='user', text='분석', files=[str(self.source)], runId='run')
        self.answer = dict(role='assistant', text='결과 ' + str(self.root / '링크.txt'), runId='run')
        self.item['messages'] = [self.question, self.answer]

    def listing(self):
        return files.candidates(self.app, self.sid, 'run', self.question)

    def result(self, name, **kwargs):
        row = dict(path=str(self.root / name), name=name, runId='run', observedAt=10,
                   attribution='tool', change='created')
        row.update(kwargs)
        self.item['artifacts'].append(row)
        return row

    def read(self, row):
        return files.excerpt(self.app, self.sid, row)

    def test_listing_uses_only_history_and_exact_attached_or_attributed_files(self):
        self.question['files'] *= 2
        self.item['attachments'] = [str(self.root / '다른 요청.txt')]
        self.item['messages'].append(dict(role='user', text='다른 질문', runId='other',
                                          files=[str(self.root / '다른 요청.txt')]))
        self.result('하위/보고서.md')
        self.result('결과.xlsx', attribution='confirmed', change='modified')
        self.result('다른 결과.txt', runId='other')
        self.result('동시 변경.txt', conflict=True)
        self.result('관찰.txt', attribution='observed')
        self.result('불확실.txt', attribution=None)
        self.result('삭제.txt', change='deleted')
        self.result('외부.txt', path=str(self.base / '외부.txt'))
        self.result('이름오류.txt', path=str(self.root / '다른이름.txt'))
        with (patch.object(Path, 'open', side_effect=AssertionError),
              patch.object(Path, 'stat', side_effect=AssertionError),
              patch.object(self.app, 'get', side_effect=AssertionError)):
            listed = self.listing()
            self.assertEqual(listed, self.listing())
        self.assertEqual([('첨부.csv', 'input'), ('보고서.md', 'result'), ('결과.xlsx', 'result')],
                         [(row['name'], row['kind']) for row in listed.values()])
        for key in listed:
            self.assertRegex(key, '^[0-9a-f]{32}$')
        self.assertEqual({}, files.candidates(self.app, self.sid, None, self.question))
        self.assertEqual(2, len(files.candidates(self.app, self.sid, 'run', None)))

    def test_current_content_only_no_cache_or_grant_and_hard_character_limit(self):
        row, = self.listing().values()
        with (patch.object(self.app, 'allowed_file', side_effect=AssertionError),
              patch.object(self.app.result_file_access, 'propose', side_effect=AssertionError),
              patch.object(files.reader, '_cache_save', side_effect=AssertionError)):
            self.assertEqual(dict(name='첨부.csv', text='분기,실적\n1,123', truncated=False), self.read(row))
            self.source.write_text('새' * 4001, encoding='utf-16')
            self.assertEqual(dict(name='첨부.csv', text='새' * 4000, truncated=True), self.read(row))
        self.assertEqual([], self.item['attachments'])
        self.assertFalse(self.app.result_file_access.pending)

    def test_detached_history_restarts_without_hydrating_or_switching_session(self):
        self.result('현재.md')
        (self.root / '현재.md').write_text('새 결과', encoding='utf-8')
        self.app.save(self.sid)
        self.app.close()
        self.app = LocalApp(self.state, demo=True)
        self.addCleanup(self.app.close)
        original = self.app.history.read_body

        def detached(meta):
            self.assertFalse(self.app.lock._is_owned())
            return original(meta)

        with (patch.object(self.app, 'get', side_effect=AssertionError),
              patch.object(self.app.history, 'read_body', side_effect=detached)):
            attached, result = self.listing().values()
            self.assertIn('실적', self.read(attached)['text'])
            self.assertEqual('새 결과', self.read(result)['text'])
        self.assertTrue(self.app.sessions[self.sid]['_historyUnloaded'])
        self.assertFalse(self.app._history_access)
        self.assertIsNone(self.app.history.warning)

    def test_private_internal_unc_device_traversal_and_nontext_are_never_offered(self):
        self.question['files'] = [str(self.root / name) for name in (
            'credentials.json', '.env.txt', '.git/readme.txt', 'report.pdf', 'data.zip',
            'test.exe', 'test.csv:more.txt', '../outside.md', '실적\u202e.txt')]
        self.question['files'] += [str(self.state / 'history.json'), r'\\server\share\foo.txt', 'relative.txt']
        self.assertEqual({}, self.listing())

    def test_immutable_upload_ownership_and_changed_copies(self):
        other = self.app.create(str(self.root), trusted=True)['id']
        own, foreign = [self.app.attachment_store.save(sid, '업로드.txt', io.BytesIO(b'owned'), 5)['path']
                        for sid in (self.sid, other)]
        self.question['files'] = [own, foreign]
        row, = self.listing().values()
        self.assertEqual('owned', self.read(row)['text'])
        Path(own).write_text('changed', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.read(row)

    def test_cannot_inject_or_reuse_another_sessions_path(self):
        row, = self.listing().values()
        other = self.app.create(str(self.root), trusted=True)['id']
        self.app.sessions[other]['messages'] = [dict(self.question), dict(self.answer)]
        with patch.object(files.reader, '_open_checked', side_effect=AssertionError):
            with self.assertRaises(ValueError):
                self.read(dict(row, path=str(self.root / '링크.txt')))
            with self.assertRaises(ValueError):
                files.excerpt(self.app, other, row)
            self.question['files'] = []
            with self.assertRaises(ValueError):
                self.read(row)

    def test_work_only_trust_recovery_visibility_and_replaced_folder(self):
        row, = self.listing().values()
        for item, change in [(self.item, dict(trusted=False)), (self.item, dict(kind='chat')),
                             (self.answer, dict(workspaceDetached=True)), (self.item, dict(_removingFromList=True))]:
            with patch.dict(item, change):
                self.assertFalse(self.listing())
                with self.assertRaises(ValueError):
                    self.read(row)
        self.root.rename(self.base / 'old')
        self.root.mkdir()
        with self.assertRaises(ValueError):
            self.read(row)

    def test_hardlink_and_redirect_rejected_before_any_text_is_read(self):
        row, = self.listing().values()
        with (patch.object(files.reader, '_open_checked', return_value=(io.BytesIO(), SimpleNamespace(st_nlink=2))),
              patch.object(files.reader, '_text', side_effect=AssertionError)):
            with self.assertRaises(ValueError):
                self.read(row)
        with (patch('local_app.windows_paths.redirects_path', return_value=True),
              patch.object(files.reader, '_open_checked', side_effect=AssertionError)):
            with self.assertRaises(ValueError):
                self.read(row)

    def test_session_hidden_during_read_discards_the_excerpt(self):
        row, = self.listing().values()
        extract = files.reader._text

        def hide_source(stream):
            self.assertFalse(self.app.lock._is_owned())
            self.app.session_visibility.set_hidden(self.sid, True)
            return extract(stream)

        with patch.object(files.reader, '_text', side_effect=hide_source):
            with self.assertRaises(ValueError):
                self.read(row)

    def test_folders_missing_empty_binary_and_oversize_never_leak_a_path(self):
        row, = self.listing().values()
        self.source.unlink()
        for case in ('missing', 'directory', 'empty', 'binary', 'oversize'):
            with self.subTest(case=case):
                if case == 'directory':
                    self.source.mkdir()
                elif case == 'empty':
                    self.source.rmdir()
                    self.source.touch()
                elif case == 'binary':
                    self.source.write_bytes(b'\x00not text')
                elif case == 'oversize':
                    self.source.write_bytes(b'x' * (files.reader.MAX_TEXT_BYTES + 1))
                with self.assertRaises(ValueError) as error:
                    self.read(row)
                self.assertNotIn(str(self.base), str(error.exception))

    def test_text_only_office_extraction_and_malformed_documents(self):
        self.question['files'] = []
        documents = [
            ('기록.docx', 'word/document.xml', '<document><body><p><t>완료</t></p></body></document>'),
            ('발표.pptx', 'ppt/slides/slide1.xml', '<slide><p><t>완료</t></p></slide>'),
            ('표.xlsx', 'xl/worksheets/sheet1.xml', '<sheet><row><c><f>NEVER()</f><v>완료</v></c></row></sheet>'),
        ]
        for name, member, xml in documents:
            row = self.result(name)
            with zipfile.ZipFile(row['path'], 'w') as archive:
                archive.writestr(member, xml)
                archive.writestr('embedded/script', 'NEVER()')
        for row in self.listing().values():
            excerpt = self.read(row)
            self.assertIn('완료', excerpt['text'])
            self.assertNotIn('NEVER', excerpt['text'])
            Path(row['path']).write_bytes(b'not a document')
            with self.assertRaises(ValueError):
                self.read(row)
        document = next(iter(self.listing().values()))
        with zipfile.ZipFile(document['path'], 'w') as archive:
            archive.writestr('word/document.xml', '<?xml version="1.0" encoding="unknown-charset"?><document/>')
        with self.assertRaises(ValueError):
            self.read(document)
