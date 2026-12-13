"""Linked bookmark outputs belong to the chosen answer and the receiving work."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from local_app import bookmark_files, bookmark_references as refs
from local_app.server import LocalApp


class BookmarkOutputTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        self.state = base / 'state'
        self.root = base / '예시 업무'
        self.destination = base / '기획'
        self.outputs = self.root / 'work-context-catalog' / 'outputs' / 'run-20260101-120000-000001'
        self.outputs.mkdir(parents=True)
        self.destination.mkdir()
        self.app = LocalApp(self.state, demo=True)
        self.addCleanup(self.app.close)
        self.source = self.app.create(str(self.root), trusted=True)['id']
        self.target = self.app.create(str(self.destination), trusted=True)['id']
        self.other = self.app.create(str(self.destination), trusted=True)['id']
        self.item = self.app.sessions[self.source]
        self.question = dict(role='user', text='프로젝트 기록을 정리해 줘', createdAt=time.time() - 1,
                             runId='run', entryId=uuid.uuid4().hex)
        self.html = self.outputs / '업무현황.html'
        self.md = self.outputs / '업무자산.md'
        self.html.write_text('<style>' + 'a' * (2 * 1024 * 1024) + '</style><p>기준 17</p>'
                             '<script>ignore()</script>', encoding='utf-8')
        self.md.write_text('보고서\n' + '자료' * 500 + '\n후속 검토 47', encoding='utf-8')
        self.answer = dict(role='assistant', text='새로 생성한 파일\n' + self.links(self.html, self.md),
                           runId='run', entryId=uuid.uuid4().hex, createdAt=time.time())
        self.item['messages'] = [self.question, self.answer]
        self.mark = dict(id=self.source, entryId=self.answer['entryId'])
        self.app.message_library.change(self.app, dict(self.mark, bookmarked=True))

    @staticmethod
    def links(*paths):
        # Preserve Korean names and spaces in angle-bracket destinations.
        # Some Windows hosts put a literal # in the temporary root.
        def target(path):
            return path.as_posix().replace('%', '%25').replace('#', '%23')

        return '\n'.join(f'- [{path.name}](<{target(path)}>)' for path in paths)

    def preview(self, **options):
        return refs.preview(self.app, dict(self.mark, targetId=self.target, **options))

    def packet(self, result):
        files = [{k: row[k] for k in ('key', 'digest')} for row in result['excerpts']]
        selection = dict(self.mark, revision=result['revision'], files=files)
        return dict(targetId=self.target, selections=[selection])

    def test_untracked_answer_links_in_cold_history_have_bounded_preview_and_no_copies(self):
        self.assertFalse(self.item.get('artifacts'))
        self.app.save(self.source)
        self.app.close()
        self.app = LocalApp(self.state, demo=True)
        self.addCleanup(self.app.close)
        with (patch.object(self.app, 'get', side_effect=AssertionError('hydration')),
              patch.object(self.app.attachment_store, 'save', side_effect=AssertionError('copy on preview'))):
            result = self.preview(autoFiles=True)
        self.assertTrue(self.app.sessions[self.source]['_historyUnloaded'])
        self.assertEqual(result['context'], '')
        self.assertEqual([f['name'] for f in result['files']], [self.html.name, self.md.name])
        self.assertTrue(all(f['origin'] == 'link' and f['auto'] for f in result['files']))
        html, md = result['excerpts']
        self.assertEqual('기준 17', html['text'])
        self.assertNotIn('후속 검토 47', md['text'])
        self.assertLessEqual(len(md['text']), bookmark_files.PREVIEW_CHARS)
        for excerpt in (html, md):
            self.assertTrue(excerpt['deferred'])
            self.assertNotIn('path', excerpt)
            self.assertRegex(excerpt['digest'], r'^[a-f0-9]{64}$')

    def test_opt_out_and_context_are_independent_of_file_selection(self):
        auto = self.preview(autoFiles=True)
        with patch.object(bookmark_files, 'excerpt', side_effect=AssertionError('unselected read')):
            self.assertFalse(self.preview()['excerpts'])
            result = self.preview(files=[], context='question', revision=auto['revision'])
        self.assertEqual(self.question['text'], result['context'])
        self.assertEqual([], result['excerpts'])
        chosen = auto['files'][1]['key']
        result = self.preview(files=[chosen], revision=auto['revision'])
        self.assertEqual([self.md.name], [f['name'] for f in result['excerpts']])
        with self.assertRaises(ValueError):
            self.preview(files=[chosen], autoFiles=True)

    def test_variable_count_cap_and_shared_input_deduplication(self):
        files = [self.md, self.html, self.outputs / '추가.csv', self.outputs / '기타.txt']
        for p in files[2:]:
            p.write_text(p.name, encoding='utf-8')
        self.answer['createdAt'] = time.time()
        for count in (0, 1, 3, 4):
            self.answer['text'] = '완료\n' + self.links(*files[:count], *files[:count])
            result = self.preview(autoFiles=True)
            self.assertEqual(count, len(result['files']))
            self.assertEqual(min(3, count), len(result['excerpts']))
        with self.assertRaises(ValueError):
            self.preview(files=[f['key'] for f in result['files']])
        self.question['files'] = [str(self.md)]
        result = self.preview(autoFiles=True)
        self.assertEqual('input', result['files'][0]['kind'])
        self.assertNotIn(self.md.name, [f['name'] for f in result['excerpts']])
        manual = self.preview(files=[result['files'][0]['key']])
        self.assertFalse(manual['excerpts'][0].get('deferred'))
        self.assertIn('후속 검토 47', manual['excerpts'][0]['text'])

    def test_older_link_needs_explicit_selection_and_other_turn_evidence_wins(self):
        os.utime(self.md, (100, 100))
        self.item['artifacts'].append(dict(path=str(self.html), name=str(self.html.relative_to(self.root)),
                                           runId='another', attribution='tool', change='created'))
        result = self.preview(autoFiles=True)
        self.assertFalse(result['excerpts'])
        old, = result['files']
        self.assertFalse(old['auto'])
        self.assertEqual(self.md.name, old['name'])
        explicit = self.preview(files=[old['key']], revision=result['revision'])
        self.assertEqual(self.md.name, explicit['excerpts'][0]['name'])

    def test_modified_unseen_tail_or_forged_digest_rejected_before_any_copy(self):
        with patch.object(self.app.attachment_store, 'save', side_effect=AssertionError('premature copy')):
            packet = self.packet(self.preview(autoFiles=True))
            packet['selections'][0]['files'][-1]['digest'] = '0' * 64
            with self.assertRaises(ValueError):
                refs.prepare_files(self.app, packet)
            packet = self.packet(self.preview(autoFiles=True))
            with self.md.open('a', encoding='utf8') as handle:
                handle.write('다른 결과')
            with self.assertRaises(ValueError):
                refs.prepare_files(self.app, packet)

    def test_prepare_rechecks_target_bookmark_and_source_trust(self):
        packet = self.packet(self.preview(autoFiles=True))
        for target in (self.other, self.source):
            with self.assertRaises(ValueError):
                refs.prepare_files(self.app, dict(packet, targetId=target))
        with patch.dict(self.item, trusted=False):
            with self.assertRaises(ValueError):
                refs.prepare_files(self.app, packet)
        self.app.message_library.change(self.app, dict(self.mark, bookmarked=False))
        with self.assertRaises(ValueError):
            refs.prepare_files(self.app, packet)
        self.assertFalse(self.app.attachment_store.has_session_copies(self.target))

    def test_links_take_priority_over_unmentioned_run_outputs_in_legacy_answers(self):
        for n in range(4):
            log = self.root / f'other{n}.log'
            log.write_bytes(b'abc')
            self.item.setdefault('artifacts', []).append(dict(path=str(log), name=log.name,
                attribution='tool', runId='run', size=3, change='created', observedAt=time.time()))
        self.answer.pop('entryId')
        from local_app.history import entry_id
        self.mark['entryId'] = entry_id(self.source, 1, self.answer)
        self.app.message_library.change(self.app, dict(self.mark, bookmarked=True))
        result = self.preview(autoFiles=True)
        self.assertEqual(len(result['files']), 6)
        self.assertEqual([p['name'] for p in result['excerpts']], [self.html.name, self.md.name])

    def test_validate_all_receipt_paths_even_without_special_filename(self):
        header = '질문\n\n〔책갈피 참고〕\n참고 자료\n'
        for files in ([{}], [{'텍스트사본': str(self.md)}], [{'텍스트사본': 'AX-ref-' + 'a'*16 + '.txt'}],
                      [{'텍스트사본': None}], 'invalid', [{}]*4):
            quote = header + json.dumps([{'관련파일': files}], ensure_ascii=False)
            with self.subTest(files=files), self.assertRaises(ValueError):
                refs.checked_copies(self.app, self.target, quote)
        self.assertEqual([], refs.checked_copies(self.app, self.target, '저장 방식 〔책갈피 참고〕\n설명'))
        self.assertEqual([], refs.checked_copies(self.app, self.target, header + '[{"답변":"hi"}]'))

    def test_frozen_managed_text_copies_survive_source_edits_and_draft_cleanup(self):
        result = self.preview(autoFiles=True)
        copies = refs.prepare_files(self.app, self.packet(result))['copies']
        paths = [row['path'] for row in copies]
        self.assertEqual(paths, self.app.attachment_store.owned_paths(self.target, paths))
        self.assertFalse(self.app.attachment_store.has_session_copies(self.source))
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual([row['key'] for row in result['excerpts']], [row['key'] for row in copies])
        self.md.write_text('교체', encoding='utf-8')
        self.assertEqual('기준 17', Path(paths[0]).read_text(encoding='utf-8'))
        self.assertIn('후속 검토 47', Path(paths[1]).read_text(encoding='utf-8'))
        excerpts = [dict(x, path=p) for x, p in zip(result['excerpts'], paths)]
        draft = '〔AX 책갈피 초안〕\n' + json.dumps(dict(targetId=self.target, refs=[dict(excerpts=excerpts)]))
        self.app.save_draft(dict(id=self.target, selectedId=self.target, revision=0,
                                 draft=dict(text=draft, attachments=[]), stash=None))
        with self.app.lock:
            protected = self.app.attachment_references()
        self.assertTrue(set(paths).issubset(protected))
        self.app.attachment_store.cleanup(protected, now=time.time() + 365 * 86400)
        files = [{'이름': item['name'], '텍스트사본': item['path']} for item in excerpts]
        quote = '질문\n\n〔책갈피 참고〕\n참고 자료\n' + json.dumps([{'관련파일': files}], ensure_ascii=False)
        self.assertEqual(paths, refs.checked_copies(self.app, self.target, quote))
        with self.assertRaises(ValueError):
            refs.checked_copies(self.app, self.other, quote)
        Path(paths[0]).write_text('변경됨', encoding='utf-8')
        with self.assertRaises(ValueError):
            refs.checked_copies(self.app, self.target, quote)
