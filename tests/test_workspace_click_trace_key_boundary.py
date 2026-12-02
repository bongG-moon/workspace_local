"""Diagnostic key boundaries are explicitly enabled and discard all other keys."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'scripts/test-lab/click-diagnostic-r9'


class KeyBoundaryTests(unittest.TestCase):
    def test_dom_privacy_capacity_and_default_off(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is required for observer behavior checks')
        result = subprocess.run([node, str(HERE / 'verify-key-boundary.cjs')],
                                capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr.decode('utf-8', errors='replace'))
        report = json.loads(result.stdout)
        self.assertTrue(report['passed'])
        self.assertTrue(report['defaultOff'])
        self.assertEqual(80000, report['nonAllowlistedEventsRejected'])
        self.assertFalse(report['physicalInputTest'])

    def test_native_legacy_export_stays_off_without_global_keyboard_hook(self):
        source = (HERE / 'native-trace.cpp').read_text(encoding='utf-8')
        self.assertIn('return StartTrace(root, durationMs, lowLevel, 0);', source)
        self.assertIn('AxTraceStartKeys', source)
        self.assertIn('sizeof(TraceRow) == 88', source)
        self.assertNotIn('WH_KEYBOARD', source)
        self.assertNotIn('KBDLLHOOKSTRUCT', source)
        self.assertNotIn('GetKeyboardState', source)
        self.assertNotIn('ToUnicode', source)
        self.assertIn('Observe(layer, hwnd, msg, messageTime, safe, 0, 0);', source)
        self.assertIn('InterlockedExchange(&keyBoundaryEnabled, 0);', source)

    def test_host_uses_fixed_document_setting_and_records_coverage(self):
        source = (HERE / 'ClickTraceSession.cs').read_text(encoding='utf-8')
        self.assertIn('ReadKeyBoundaryOption(System.Environment.GetEnvironmentVariable("AX_CLICK_TRACE_KEYS"))', source)
        self.assertIn('if (value == null || value == "0") return false;', source)
        self.assertIn('if (value == "1") return true;', source)
        self.assertIn('BuildAuditScript(System.IO.File.ReadAllText(module),keyBoundaryEnabled)', source)
        self.assertIn('AddScriptToExecuteOnDocumentCreatedAsync(audit)', source)
        self.assertIn('keyBoundaryApplied=keyBoundaryEnabled&&nativeStarted', source)
        self.assertIn('keyBoundaryRequested=keyBoundaryEnabled', source)
        self.assertIn('RemoveScriptToExecuteOnDocumentCreated(scriptId)', source)


if __name__ == '__main__':
    unittest.main()
