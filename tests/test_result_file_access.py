import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from local_app import result_file_access as access


class ResultFileAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ax-result-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.workspace = self.base / 'work'
        self.workspace.mkdir()
        self.other_workspace = self.base / 'other-work'
        self.other_workspace.mkdir()
        self.store = access.ResultFileAccessStore(self.base / 'state' / 'result-access')
        self.sid = str(uuid.uuid4())
        self.other_sid = str(uuid.uuid4())
        self.run = 'reply-' + 'a' * 32
        self.file = self.make_file('output/결과 문서.md')

    def make_file(self, relative, content='created output'):
        path = self.base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def grant(self, path=None, **kwargs):
        return self.store.record(self.sid, self.workspace, path or self.file, self.run, **kwargs)

    def proposal(self, path=None):
        return self.store.propose(self.sid, self.workspace, path or self.file, self.run)

    def record_file(self, sid=None):
        return self.store.root / ((sid or self.sid) + '.json')

    def test_exact_file_grant_is_scoped_to_session_and_workspace(self):
        sibling = self.make_file('output/sibling.md')
        self.assertTrue(self.grant())
        self.assertTrue(self.store.allows(self.sid, self.workspace, self.file))
        self.assertFalse(self.store.allows(self.other_sid, self.workspace, self.file))
        self.assertFalse(self.store.allows(self.sid, self.other_workspace, self.file))
        self.assertFalse(self.store.allows(self.sid, self.workspace, sibling))
        self.assertFalse(self.store.allows(self.sid, self.workspace, self.file.parent))

    def test_persistence_keeps_only_metadata_and_allows_skill_output_parents(self):
        path = self.make_file('.claude/skills/example/outputs/요약 표.csv', 'private document contents')
        self.assertTrue(self.grant(path))
        saved = self.record_file().read_text(encoding='utf-8')
        self.assertNotIn('private document contents', saved)
        row = json.loads(saved)['files'][0]
        self.assertEqual({'path', 'runId', 'source', 'fingerprint'}, set(row))
        self.assertEqual('tool', row['source'])
        self.assertEqual(self.run, row['runId'])
        reopened = access.ResultFileAccessStore(self.store.root)
        self.assertTrue(reopened.allows(self.sid, self.workspace, path))

    def test_registration_and_confirmation_never_read_result_contents(self):
        original = Path.open

        def guarded_open(path, *args, **kwargs):
            if path == self.file:
                raise AssertionError('Result contents must not be read')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'open', guarded_open):
            proposal = self.proposal()
            self.assertEqual(self.file, self.store.confirm(self.sid, self.workspace, proposal['token']))
            self.assertTrue(self.store.allows(self.sid, self.workspace, self.file))

    def test_changed_deleted_and_replaced_files_revoke_access(self):
        self.assertTrue(self.grant())
        before = self.file.stat()
        self.file.write_text('different content', encoding='utf-8')
        self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))
        self.assertTrue(self.grant())
        self.file.unlink()
        self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))
        self.file.write_text('created output', encoding='utf-8')
        self.assertTrue(self.grant())
        before = self.file.stat()
        replacement = self.make_file('output/replacement.md', 'created output')
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(self.file)
        self.assertNotEqual(before.st_ino, self.file.stat().st_ino)
        self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))

    def test_mtime_change_revokes_access_even_when_size_is_unchanged(self):
        self.assertTrue(self.grant())
        before = self.file.stat()
        os.utime(self.file, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))

    def test_confirmation_is_single_use_and_never_claims_tool_creation(self):
        proposal = self.proposal()
        self.assertEqual({'token', 'name', 'path'}, set(proposal))
        self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))
        self.assertFalse(self.record_file().exists())
        self.assertEqual(proposal, self.proposal())
        self.assertEqual(self.file, self.store.confirm(self.sid, self.workspace, proposal['token']))
        self.assertTrue(self.store.allows(self.sid, self.workspace, self.file))
        self.assertEqual('selected', json.loads(self.record_file().read_text(encoding='utf-8'))['files'][0]['source'])
        with self.assertRaises(ValueError):
            self.store.confirm(self.sid, self.workspace, proposal['token'])

    def test_confirmation_cannot_cross_session_or_workspace(self):
        proposal = self.proposal()
        for sid, workspace in ((self.other_sid, self.workspace), (self.sid, self.other_workspace)):
            with self.subTest(sid=sid, workspace=workspace), self.assertRaises(ValueError):
                self.store.confirm(sid, workspace, proposal['token'])
        self.assertEqual(self.file, self.store.confirm(self.sid, self.workspace, proposal['token']))

    def test_confirmation_expires_without_extending_on_retries(self):
        with patch.object(access.time, 'monotonic', return_value=100):
            proposal = self.proposal()
        with patch.object(access.time, 'monotonic', return_value=219):
            self.assertEqual(proposal, self.proposal())
        with patch.object(access.time, 'monotonic', return_value=220):
            with self.assertRaises(ValueError):
                self.store.confirm(self.sid, self.workspace, proposal['token'])
        self.assertFalse(self.store.pending)
        self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))

    def test_pending_confirmation_is_bounded_and_oldest_is_evicted(self):
        proposals = [self.proposal(self.make_file(f'output/candidate-{index}.md'))
                     for index in range(access.MAX_PENDING + 1)]
        self.assertEqual(access.MAX_PENDING, len(self.store.pending))
        with self.assertRaises(ValueError):
            self.store.confirm(self.sid, self.workspace, proposals[0]['token'])
        last = proposals[-1]
        self.assertEqual(Path(last['path']), self.store.confirm(self.sid, self.workspace, last['token']))

    def test_changed_or_missing_candidate_cannot_be_confirmed_or_replayed(self):
        for deleted in (False, True):
            path = self.make_file(f'output/stale-{deleted}.md')
            proposal = self.proposal(path)
            if deleted:
                path.unlink()
            else:
                path.write_text('modified', encoding='utf-8')
            with self.subTest(deleted=deleted), self.assertRaises(ValueError):
                self.store.confirm(self.sid, self.workspace, proposal['token'])
            self.assertNotIn(proposal['token'], self.store.pending)
            self.assertFalse(self.store.allows(self.sid, self.workspace, path))

    def test_replaced_candidate_cannot_be_confirmed_with_same_size_and_mtime(self):
        proposal = self.proposal()
        original = self.file.stat()
        replacement = self.make_file('replacement.md', 'created output')
        os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement.replace(self.file)
        with self.assertRaises(ValueError):
            self.store.confirm(self.sid, self.workspace, proposal['token'])

    def test_grant_count_is_bounded_and_latest_record_refreshes_order(self):
        paths = [self.make_file(f'output/grant-{index}.md') for index in range(access.MAX_GRANTS + 1)]
        for path in paths[:-1]:
            self.assertTrue(self.grant(path))
        self.assertTrue(self.grant(paths[0]))
        self.assertTrue(self.grant(paths[-1]))
        saved = json.loads(self.record_file().read_text(encoding='utf-8'))
        self.assertEqual(access.MAX_GRANTS, len(saved['files']))
        self.assertTrue(self.store.allows(self.sid, self.workspace, paths[0]))
        self.assertFalse(self.store.allows(self.sid, self.workspace, paths[1]))
        self.assertTrue(self.store.allows(self.sid, self.workspace, paths[-1]))
        self.assertFalse(list(self.store.root.glob('*.tmp')))

    def test_sensitive_unsupported_and_nonlocal_candidates_are_denied(self):
        paths = [self.make_file(name) for name in (
            'output/.hidden.md', 'output/credentials.json', 'output/id_rsa.txt',
            '.ssh/notes.md', '.aws/notes.md', '.gnupg/notes.md', '.git/notes.md',
            'state/internal.md', 'output/program.exe', 'output/tool.cmd', 'output/tool.bat')]
        paths += [self.file.parent, self.base / 'missing.md', 'relative.md',
                  self.file.parent / '..' / 'output' / self.file.name,
                  r'\\server\share\result.md', r'\\?\C:\result.md',
                  r'\\.\C:\result.md', str(self.file) + ':hidden.md']
        for path in paths:
            with self.subTest(path=path):
                self.assertFalse(self.grant(path))
                with self.assertRaises(ValueError):
                    self.proposal(path)

    def test_redirected_ancestor_is_rejected_before_any_child_lookup(self):
        original = Path.lstat
        ancestor = self.file.parent
        child_reads = []

        def redirected(path, *args, **kwargs):
            if path == ancestor:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400,
                                       st_reparse_tag=0xA0000003)
            if path == self.file:
                child_reads.append(path)
                raise AssertionError('must reject ancestor before inspecting file')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'lstat', redirected):
            self.assertFalse(self.grant())
            with self.assertRaises(ValueError):
                self.proposal()
        self.assertEqual([], child_reads)

    def test_symlink_file_and_redirected_registry_are_rejected(self):
        original = Path.lstat

        def linked(path, *args, **kwargs):
            if path == self.file:
                return SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)
            return original(path, *args, **kwargs)

        with patch.object(Path, 'lstat', linked):
            self.assertFalse(self.grant())
        self.assertTrue(self.grant())

        def linked_registry(path, *args, **kwargs):
            if path == self.store.root:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400,
                                       st_reparse_tag=0xA0000003)
            return original(path, *args, **kwargs)

        with patch.object(Path, 'lstat', linked_registry):
            self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))
            self.assertFalse(self.grant())

    @unittest.skipUnless(os.name == 'nt', 'Windows mapped drive check')
    def test_mapped_network_drive_is_denied(self):
        lookup = Mock(return_value=4)
        with patch.object(access.ctypes, 'WinDLL', return_value=SimpleNamespace(GetDriveTypeW=lookup)):
            self.assertFalse(self.grant())
            with self.assertRaises(ValueError):
                self.proposal()

    def test_malformed_and_oversized_store_fails_closed_without_overwrite(self):
        self.assertTrue(self.grant())
        valid = self.record_file().read_bytes()
        records = [b'{not json', b' ' * (access.MAX_BYTES + 1),
                   b'[' * 2000 + b'0' + b']' * 2000]
        data = json.loads(valid)
        data['files'] *= access.MAX_GRANTS + 1
        records.append(json.dumps(data).encode())
        data = json.loads(valid)
        data['files'][0]['fingerprint'][0] = True
        records.append(json.dumps(data).encode())
        for raw in records:
            with self.subTest(length=len(raw)):
                self.record_file().write_bytes(raw)
                self.assertFalse(self.store.allows(self.sid, self.workspace, self.file))
                self.assertFalse(self.grant())
                self.assertEqual(raw, self.record_file().read_bytes())

    def test_atomic_write_failure_preserves_previous_grants_and_cleans_temp(self):
        self.assertTrue(self.grant())
        before = self.record_file().read_bytes()
        sibling = self.make_file('output/second.md')
        with patch.object(access.os, 'replace', side_effect=OSError('write blocked')):
            self.assertFalse(self.grant(sibling))
        self.assertEqual(before, self.record_file().read_bytes())
        self.assertFalse(list(self.store.root.glob('*.tmp')))
        self.assertTrue(self.store.allows(self.sid, self.workspace, self.file))
        self.assertFalse(self.store.allows(self.sid, self.workspace, sibling))

    def test_discard_removes_only_its_session_access_and_pending_tokens(self):
        self.assertTrue(self.grant())
        self.assertTrue(self.store.record(self.other_sid, self.workspace, self.file, self.run))
        first = self.proposal()
        second = self.store.propose(self.other_sid, self.workspace, self.file, self.run)
        self.store.discard(self.sid)
        self.assertFalse(self.record_file().exists())
        self.assertNotIn(first['token'], self.store.pending)
        self.assertIn(second['token'], self.store.pending)
        self.assertTrue(self.store.allows(self.other_sid, self.workspace, self.file))
        self.assertTrue(self.file.exists())

    def test_invalid_ids_do_not_choose_storage_paths(self):
        for sid in ('../other', uuid.uuid4().hex, self.sid.upper(), '', None):
            with self.subTest(sid=sid):
                self.assertFalse(self.store.record(sid, self.workspace, self.file, self.run))
                self.assertFalse(self.store.allows(sid, self.workspace, self.file))
                with self.assertRaises(ValueError):
                    self.store.propose(sid, self.workspace, self.file, self.run)
        self.assertFalse(self.store.record(self.sid, self.workspace, self.file, '../invalid'))
        self.assertFalse(self.grant(source='assistant'))


if __name__ == '__main__':
    unittest.main()
