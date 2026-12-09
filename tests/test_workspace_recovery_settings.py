"""Reconnecting folders must not migrate or rewrite Claude-owned project files."""
import json
import threading
import unittest
from urllib.request import Request, urlopen

from local_app.server import Server
import test_workspace_folder_recovery as recovery_tests


class RecoverySettingsTests(unittest.TestCase):
    def setUp(self):
        self.case = recovery_tests.FolderRecoveryTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.server = Server(self.case.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def post(self, route, data):
        request = Request(self.server.origin + route, data=json.dumps(data).encode(),
            headers={'Authorization': 'Bearer ' + self.case.app.token, 'Content-Type': 'application/json'})
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def recover(self, action):
        body = {'id': self.case.sid, 'expectedWorkspace': str(self.case.old), 'action': action}
        if action == 'connect':
            body['workspace'] = str(self.case.target)
        check = self.post('/api/session/workspace-recovery-check', body)
        self.assertTrue(check['canRecover'], check)
        if check.get('confirmationToken'):
            body['confirmationToken'] = check['confirmationToken']
        result = self.post('/api/session/workspace-recover', body)
        self.assertTrue(result['ok'])
        return check

    def write_files(self, folder, files):
        for name, contents in files.items():
            file = folder / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(contents)

    def snapshot(self, folder):
        return {file.relative_to(folder).as_posix(): file.read_bytes()
                for file in folder.rglob('*') if file.is_file()}

    def test_used_destination_claude_files_stay_byte_identical_before_and_after_trust(self):
        old = {'CLAUDE.md': b'old project\r\n', '.claude/rules/old-only.md': b'old rule'}
        selected = {'CLAUDE.md': b'destination project\r\n', '.claude/CLAUDE.md': b'destination instructions',
                    '.claude/rules/testing.md': b'new project rules\n',
                    '.claude/settings.json': b'{"permissions":{"allow":["Read"]}}\n',
                    '.claude/settings.local.json': b'{"env":{"RECOVERY_FIXTURE":"true"}}',
                    '.claude/notes.md': b'ordinary markdown, not an app setting'}
        self.write_files(self.case.old, old)
        self.write_files(self.case.target, selected)
        self.case.app.create(str(self.case.target), True, title='Ended destination owner')
        self.case.missing()
        check = self.recover('connect')
        self.assertTrue(check['hasExistingFiles'])
        self.assertTrue(check['requiresConfirmation'])
        self.assertEqual(selected, self.snapshot(self.case.target))
        self.assertEqual(old, self.snapshot(self.case.root / 'moved-original'))
        self.assertFalse(self.case.item['trusted'])
        self.case.app.trust_workspace(self.case.sid)
        self.assertEqual(selected, self.snapshot(self.case.target))
        self.assertEqual(old, self.snapshot(self.case.root / 'moved-original'))
        self.assertEqual(self.case.native, self.case.item['sessionId'])

    def test_recreate_does_not_rebuild_claude_files_from_previous_conversation(self):
        old = {'.claude/CLAUDE.md': b'previous instructions', '.claude/rules/work.md': b'previous rules'}
        self.write_files(self.case.old, old)
        self.case.missing()
        self.recover('recreate')
        self.assertEqual([], list(self.case.old.iterdir()))
        self.case.app.trust_workspace(self.case.sid)
        self.assertEqual([], list(self.case.old.iterdir()))
        self.assertEqual(old, self.snapshot(self.case.root / 'moved-original'))


if __name__ == '__main__':
    unittest.main()
