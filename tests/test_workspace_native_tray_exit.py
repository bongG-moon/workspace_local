"""Native consent and bounded draft-safe handoff; no real desktop or CLI."""
import ctypes
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from local_app.bridge import BridgeError
from local_app.server import LocalApp, quit_from_native_tray
from local_app.tray import confirm_native_exit, notify_native_exit_failure


class NativeTrayExitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = LocalApp(Path(self.temp.name), demo=True)
        self.app._desktop_window = object()
        self.window, self.server, self.notice = Mock(), Mock(), Mock()
        self.serving = threading.Event()
        self.serving.set()
        self.confirm = Mock(return_value=True)
        self.quit = patch.object(self.app, 'request_quit', return_value={'ok': True, 'closed': True})
        self.request_quit = self.quit.start()

    def tearDown(self):
        self.quit.stop()
        self.app._desktop_window = None
        self.app.close()
        self.temp.cleanup()

    def run_exit(self, **kwargs):
        return quit_from_native_tray(self.app, self.window, self.server, self.serving,
            confirm=self.confirm, notice=self.notice, prepare_timeout=.03, cleanup_timeout=.03, **kwargs)

    def resolve(self, identifier, confirmed=True):
        self.app.resolve_quit_confirmation(identifier, confirmed)
        return True

    def test_cancel_does_not_stop_work_or_consume_existing_confirmation(self):
        old = self.app.begin_quit_confirmation()
        self.confirm.return_value = False
        self.assertIsNone(self.run_exit())
        self.assertEqual(old, self.app._quit_confirmation['id'])
        self.request_quit.assert_not_called()
        self.window.shutdown_after_confirmation.assert_not_called()
        self.notice.assert_not_called()

    def test_fresh_native_nonce_retires_old_web_choice_and_follows_real_result(self):
        old = self.app.begin_quit_confirmation()
        def delivery(identifier):
            self.assertNotEqual(old, identifier)
            with self.assertRaises(BridgeError):
                self.app.resolve_quit_confirmation(old, True)
            self.assertEqual(identifier, self.app._quit_confirmation['id'])
            return self.resolve(identifier)
        self.window.shutdown_after_confirmation.side_effect = delivery
        self.assertTrue(self.run_exit())
        self.request_quit.assert_called_once_with(confirmed=True)
        self.server.shutdown.assert_called_once_with()
        self.notice.assert_not_called()

    def test_consent_is_requested_without_holding_the_app_lock(self):
        def confirm():
            acquired = []
            def read():
                ready = self.app.lock.acquire(blocking=False)
                acquired.append(ready)
                if ready:
                    self.app.lock.release()
            thread = threading.Thread(target=read)
            thread.start(); thread.join(1)
            self.assertEqual([True], acquired)
            return False
        self.confirm.side_effect = confirm
        self.assertIsNone(self.run_exit())

    def test_delivery_failure_and_missing_preparation_revoke_nonce_without_exit(self):
        for delivered in (False, True):
            with self.subTest(delivered=delivered):
                seen = []
                self.window.shutdown_after_confirmation.side_effect = lambda identifier: seen.append(identifier) or delivered
                self.assertFalse(self.run_exit())
                with self.assertRaises(BridgeError):
                    self.app.resolve_quit_confirmation(seen[0], True)
                self.assertIsNone(self.app._quit_confirmation)
        self.assertEqual(2, self.notice.call_count)
        self.request_quit.assert_not_called()
        self.server.shutdown.assert_not_called()

    def test_save_failure_reports_native_notice_and_does_not_stop_work(self):
        self.window.shutdown_after_confirmation.side_effect = lambda identifier: self.resolve(identifier, False)
        self.assertFalse(self.run_exit())
        self.assertIn('초안 저장', self.notice.call_args.args[0])
        self.request_quit.assert_not_called()
        self.server.shutdown.assert_not_called()

    def test_lost_pipe_ack_does_not_override_an_already_accepted_quit(self):
        def delivery(identifier):
            self.resolve(identifier)
            return False
        self.window.shutdown_after_confirmation.side_effect = delivery
        self.assertTrue(self.run_exit())
        self.server.shutdown.assert_called_once_with()
        self.notice.assert_not_called()

    def test_cleanup_failure_is_not_success_and_keeps_native_recovery_available(self):
        self.request_quit.return_value = {'ok': False, 'closed': False, 'shutdownState': 'failed'}
        self.window.shutdown_after_confirmation.side_effect = self.resolve
        self.assertFalse(self.run_exit())
        self.notice.assert_called_once()
        self.server.shutdown.assert_not_called()

    def test_duplicate_native_request_cannot_ask_again_or_replace_nonce(self):
        with self.app._native_quit_lock:
            self.assertIsNone(self.run_exit())
        self.confirm.assert_not_called()
        self.assertIsNone(self.app._quit_confirmation)


class NativeExitDialogTests(unittest.TestCase):
    def test_cancel_is_default_and_dialog_has_no_webview_owner(self):
        dialog = Mock(return_value=2)
        with patch('local_app.tray.os.name', 'nt'), patch.object(ctypes, 'WinDLL', create=True) as load, \
                patch('local_app.native_window.desktop_executable') as executable:
            executable.return_value.is_file.return_value = False
            load.return_value.MessageBoxW = dialog
            self.assertFalse(confirm_native_exit())
            owner, message, title, flags = dialog.call_args.args
            self.assertIsNone(owner)
            self.assertEqual('AX Workspace', title)
            self.assertIn('초안', message)
            self.assertEqual(1, flags & 0xF)  # MB_OKCANCEL
            self.assertEqual(0x100, flags & 0x300)  # MB_DEFBUTTON2
            dialog.return_value = 1
            self.assertTrue(confirm_native_exit())
            notify_native_exit_failure('safe technical notice')
            self.assertEqual(0, dialog.call_args.args[3] & 0xF)


if __name__ == '__main__':
    unittest.main()
