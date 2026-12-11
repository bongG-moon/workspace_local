import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from local_app.tray import confirm_native_exit, notify_native_exit_failure


class StyledNativeExitDialogTests(unittest.TestCase):
    def setUp(self):
        self.patchers = [patch('local_app.tray.os.name', 'nt'),
                         patch('local_app.native_window.desktop_executable'),
                         patch('local_app.tray.subprocess.Popen'),
                         patch('local_app.tray._fallback_exit_message', return_value=False)]
        self.platform, self.executable, self.popen, self.fallback = [p.start() for p in self.patchers]
        self.executable.return_value.is_file.return_value = True
        self.executable.return_value.__str__ = Mock(return_value='C:/owned/Workspace.Desktop.exe')
        self.child = self.popen.return_value
        self.child.returncode = 0

    def tearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()

    def test_cancel_never_falls_back_or_approves_and_has_no_owner_or_credentials(self):
        self.assertFalse(confirm_native_exit(appearance='dark'))
        args, options = self.popen.call_args
        self.assertEqual(['C:/owned/Workspace.Desktop.exe', '--exit-dialog', 'confirm', 'dark'], args[0])
        self.assertEqual(subprocess.PIPE, options['stdin'])
        self.assertEqual(subprocess.DEVNULL, options['stdout'])
        payload = json.loads(self.child.communicate.call_args.args[0])
        self.assertEqual({'parentPid', 'message'}, set(payload))
        self.assertGreater(payload['parentPid'], 0)
        self.assertEqual(330, self.child.communicate.call_args.kwargs['timeout'])
        self.fallback.assert_not_called()

    def test_only_explicit_approval_exit_code_is_consent(self):
        self.child.returncode = 10
        self.assertTrue(confirm_native_exit())
        for code in (-1, 1, 2, 46, 255, None):
            with self.subTest(code=code):
                self.child.returncode = code
                self.assertFalse(confirm_native_exit())
        self.fallback.assert_not_called()

    def test_notice_uses_same_styled_surface_without_approving_exit(self):
        notify_native_exit_failure('저장하지 못했어요.', appearance='system')
        self.assertEqual(['--exit-dialog', 'notice', 'system'], self.popen.call_args.args[0][1:])
        self.assertEqual('저장하지 못했어요.', json.loads(self.child.communicate.call_args.args[0])['message'])

    def test_message_is_bounded_and_theme_is_allowlisted(self):
        notify_native_exit_failure('가' * 3000, appearance='dark; exit')
        self.assertEqual('light', self.popen.call_args.args[0][-1])
        self.assertEqual(2048, len(json.loads(self.child.communicate.call_args.args[0])['message']))

    def test_initialization_error_uses_safe_windows_fallback(self):
        self.child.returncode = 47
        self.assertFalse(confirm_native_exit())
        self.fallback.assert_called_once()

    def test_launch_failure_uses_safe_windows_fallback(self):
        self.popen.side_effect = OSError('cannot start helper')
        self.assertFalse(confirm_native_exit())
        self.fallback.assert_called_once()

    def test_timeout_only_disposes_its_confirmation_child_and_never_approves(self):
        self.child.communicate.side_effect = subprocess.TimeoutExpired('owned helper', 330)
        self.assertFalse(confirm_native_exit())
        self.child.kill.assert_called_once_with()
        self.child.wait.assert_called_once_with(timeout=5)
        self.fallback.assert_not_called()


if __name__ == '__main__':
    unittest.main()
