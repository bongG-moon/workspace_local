"""Select matching result versions, not another request's reused file name."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from local_app import bookmark_files, bookmark_references
from local_app.server import LocalApp


class BookmarkArtifactVersionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.app = LocalApp(root / 'state', demo=True)
        self.addCleanup(self.app.close)
        self.sid, target = [self.app.create(str(root), trusted=True)['id'] for _ in range(2)]
        self.path = root / '보고서.md'
        self.path.write_bytes(b'first')
        self.stamp = self.path.stat().st_mtime
        self.artifact = dict(name=self.path.name, path=self.path.as_posix(), runId='run',
                             change='created', attribution='tool', size=5, observedAt=self.stamp)
        self.source = self.app.sessions[self.sid]
        self.source['artifacts'] = [self.artifact]
        self.request = dict(id=self.sid, targetId=target, entryId=uuid.uuid4().hex)
        self.source['messages'] = [
            dict(role='user', runId='run', entryId=uuid.uuid4().hex, createdAt=self.stamp - 4, text='보고서'),
            dict(role='assistant', runId='run', entryId=self.request['entryId'], createdAt=self.stamp,
                 text='[보고서](보고서.md)'),
        ]
        self.app.message_library.change(self.app, dict(id=self.sid, entryId=self.request['entryId'], bookmarked=True))

    def preview(self, **options):
        return bookmark_references.preview(self.app, self.request | (options or dict(autoFiles=True)))

    def test_precise_matching_result_preselected_and_private_metadata_hidden(self):
        for attribution in ('tool', 'confirmed'):
            self.artifact['attribution'] = attribution
            result = self.preview()
            row, = result['files']
            self.assertTrue(row['auto'])
            self.assertEqual('artifact', row['origin'])
            self.assertNotIn('fingerprint', row)
            self.assertEqual(['first'], [p['text'] for p in result['excerpts']])

    def test_newer_observation_blocks_old_result_and_link_even_if_confirmed_out_of_order(self):
        for change in (dict(runId='next'), dict(change='deleted'), dict(conflict=True),
                       dict(attribution='observed'), dict(runId='next', observedAt=self.stamp)):
            with self.subTest(change=change), patch.object(bookmark_files.reader, '_open_checked', side_effect=AssertionError):
                blocker = dict(self.artifact, observedAt=self.stamp + 1) | change
                self.source['artifacts'] = [blocker, self.artifact]
                self.assertEqual([], self.preview()['files'])
                self.source['artifacts'].reverse()
                self.assertEqual([], self.preview()['files'])
        older = dict(self.artifact, runId='prior', attribution='confirmed', observedAt=self.stamp - 1)
        self.source['artifacts'] = [self.artifact, older]
        self.assertTrue(self.preview()['files'][0]['auto'])

    def test_pending_observation_does_not_grant_access_or_override_a_conflict(self):
        self.source['observedChanges'] = [dict(self.artifact, createdAt=self.stamp + 1, conflict=True)]
        self.assertEqual([], self.preview()['files'])
        self.source['artifacts'] = []
        self.assertEqual([], self.preview()['files'])
        self.source['observedChanges'][0].update(attribution='observed', conflict=False)
        self.assertEqual('link', self.preview()['files'][0]['origin'])

    def test_changed_content_and_incomplete_evidence_require_manual_choice(self):
        for metadata in (dict(size=4), dict(size=None), dict(observedAt=self.stamp - 0.1),
                         dict(observedAt=float('nan')), dict(observedAt=None)):
            with self.subTest(metadata=metadata), patch.dict(self.artifact, metadata):
                with patch.object(bookmark_files.reader, '_open_checked', side_effect=AssertionError):
                    result = self.preview()
                row, = result['files']
                self.assertFalse(row['auto'])
                self.assertEqual([], result['excerpts'])
                chosen = self.preview(files=[row['key']], revision=result['revision'])
                self.assertEqual('first', chosen['excerpts'][0]['text'])

    def test_file_replaced_between_validating_and_opening_does_not_get_read(self):
        original = bookmark_files.reader._open_checked

        def replace(path, limit):
            path.write_bytes(b'other')
            os.utime(path, (self.stamp + 10, self.stamp + 10))
            return original(path, limit)

        with patch.object(bookmark_files.reader, '_open_checked', side_effect=replace) as opened, \
                patch.object(bookmark_files.reader, '_text', side_effect=AssertionError):
            self.assertEqual([], self.preview()['excerpts'])
            opened.assert_called_once()

    def test_later_request_still_blocks_on_cold_history(self):
        self.source['artifacts'].append(dict(self.artifact, runId='new', observedAt=self.stamp + 1))
        self.app.save(self.sid)
        self.app.history.compact(self.source)
        self.assertEqual([], self.preview()['files'])
        self.assertTrue(self.source['_historyUnloaded'])
