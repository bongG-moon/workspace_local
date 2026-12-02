"""The runtime comparison helper must not change the parent or shared profile."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/test-lab/product-short-click-native.py'
spec = importlib.util.spec_from_file_location('product_runtime_probe', SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class ProductRuntimeProbeTests(unittest.TestCase):
    def test_unset_preserves_runtime_but_isolates_profile_without_aliasing_parent(self):
        original = {'Path': 'path', 'WEBVIEW2_BROWSER_EXECUTABLE_FOLDER': 'inherited',
                    'webview2_user_data_folder': 'shared-profile'}
        child = probe.child_environment(original, None, Path('owned-profile'))
        self.assertEqual(child['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'], 'inherited')
        self.assertEqual(child['WEBVIEW2_USER_DATA_FOLDER'], str(Path('owned-profile')))
        self.assertEqual(sum(key.upper() == 'WEBVIEW2_USER_DATA_FOLDER' for key in child), 1)
        self.assertEqual(original['webview2_user_data_folder'], 'shared-profile')
        child['Path'] = 'changed'
        self.assertEqual(original['Path'], 'path')
        self.assertIsNone(probe.runtime_folder(None))

    def test_explicit_runtime_and_profile_are_only_overridden_in_child(self):
        original = {'Path': 'unchanged', 'webview2_browser_executable_folder': 'old',
                    'WebView2_User_Data_Folder': 'shared-user-profile',
                    'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS': '--existing-setting'}
        before = dict(original)
        folder, profile = Path('runtime-test'), Path('owned-test/profile')
        child = probe.child_environment(original, folder, profile)
        self.assertEqual(original, before)
        self.assertEqual(child['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'], str(folder))
        self.assertEqual(child['WEBVIEW2_USER_DATA_FOLDER'], str(profile))
        self.assertEqual(child['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'], '--existing-setting')
        self.assertEqual(sum(key.upper() == 'WEBVIEW2_USER_DATA_FOLDER' for key in child), 1)
        self.assertEqual(sum(key.upper() == 'WEBVIEW2_BROWSER_EXECUTABLE_FOLDER' for key in child), 1)

    def test_only_explicit_existing_directory_is_resolved(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            root = Path(directory)
            runtime = root / '고정 런타임'
            runtime.mkdir()
            self.assertEqual(probe.runtime_folder(runtime), runtime.resolve())
            with self.assertRaises(FileNotFoundError):
                probe.runtime_folder(root / 'not-created')
            self.assertFalse((root / 'not-created').exists())
            executable = root / 'file.exe'
            executable.write_bytes(b'not a directory')
            with self.assertRaises(ValueError):
                probe.runtime_folder(executable)

    def test_invalid_requested_runtime_fails_before_creating_state_or_launching(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            root = Path(directory)
            output = root / 'fresh-output'
            result = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(SCRIPT),
                                     '--output', str(output), '--browser-executable-folder',
                                     str(root / 'missing-runtime')], capture_output=True,
                                    timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output.exists())
            self.assertIn(b'FileNotFoundError', result.stderr)

    def test_parent_environment_is_unchanged(self):
        before = dict(os.environ)
        probe.child_environment(os.environ, Path('runtime-test'), Path('owned-profile'))
        self.assertEqual(dict(os.environ), before)

    def test_nonzero_child_exit_cannot_be_hidden_by_success_json(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            root = Path(directory)
            (root / 'product-click-result.json').write_text(json.dumps({'complete': True, 'passed': True}), encoding='utf-8')
            for exit_code in [1, 2, -1, None]:
                with self.subTest(exit_code=exit_code), self.assertRaises(RuntimeError):
                    probe.require_completed_result(root, exit_code)

    def test_zero_exit_requires_complete_natural_input_pass(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            root = Path(directory)
            for report in [
                {'complete': True, 'passed': False, 'probeSatisfied': True},
                {'complete': False, 'passed': True},
                {'complete': True},
                {'complete': 1, 'passed': 1},
                [],
            ]:
                with self.subTest(report=report):
                    (root / 'product-click-result.json').write_text(json.dumps(report), encoding='utf-8')
                    with self.assertRaises(RuntimeError):
                        probe.require_completed_result(root, 0)

    def test_zero_exit_with_missing_or_malformed_result_fails(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            root = Path(directory)
            with self.assertRaises(RuntimeError):
                probe.require_completed_result(root, 0)
            (root / 'product-click-result.json').write_text('{partial', encoding='utf-8')
            with self.assertRaises(RuntimeError):
                probe.require_completed_result(root, 0)

    def test_complete_success_result_returns_for_successful_child(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            root = Path(directory)
            report = {'complete': True, 'passed': True, 'probeSatisfied': True}
            (root / 'product-click-result.json').write_text(json.dumps(report), encoding='utf-8-sig')
            self.assertEqual(probe.require_completed_result(root, 0), report)


if __name__ == '__main__':
    unittest.main()
