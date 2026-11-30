"""Exercise the exact native output path under parent-pipe backpressure."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt', 'Windows native host')
class DesktopOutputBackpressureTests(unittest.TestCase):
    def test_actual_native_program_keeps_ui_running_and_preserves_fifo(self):
        source = ROOT / 'deploy/Workspace.Desktop.cs'
        text = source.read_text(encoding='utf-8-sig')
        program = text[text.index('internal static class DesktopProgram'):text.index('// One FIFO writer owns stdout.')]
        helper_start = text.index('internal sealed class DesktopOutputQueue')
        # The helper is standalone and identical in the source checkout/release.
        brace = text.index('{', helper_start)
        depth = 1
        end = brace + 1
        while depth:
            depth += (text[end] == '{') - (text[end] == '}')
            end += 1
        helper = text[helper_start:end]
        prefix = '\n'.join('using ' + name + ';' for name in (
            'System', 'System.Collections.Generic', 'System.IO', 'System.Text',
            'System.Threading', 'System.Web.Script.Serialization', 'System.Windows.Forms'))
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        self.assertTrue(compiler.is_file(), 'The native build compiler must be available')
        with tempfile.TemporaryDirectory(prefix='desktop-output-') as temp:
            directory = Path(temp)
            actual = directory / 'ActualOutput.cs'
            actual.write_text(prefix + '\n' + program + helper, encoding='utf-8')
            exe = directory / 'OutputTest.exe'
            fixture = ROOT / 'tests/fixtures/desktop_output_backpressure.cs'
            command = [str(compiler), '/nologo', '/target:exe', '/platform:x64',
                       '/main:DesktopOutputTests', '/codepage:65001', '/out:' + str(exe)]
            command.extend('/reference:' + name + '.dll' for name in (
                'System', 'System.Core', 'System.Drawing', 'System.Windows.Forms', 'System.Web.Extensions'))
            built = subprocess.run(command + [str(actual), str(fixture)], capture_output=True, text=True, timeout=30)
            self.assertEqual(0, built.returncode, built.stdout + built.stderr)
            ran = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(0, ran.returncode, ran.stdout + ran.stderr)
            report = json.loads(ran.stdout)
            self.assertTrue(report['passed'], report)
            self.assertGreaterEqual(len(report['checks']), 35)
            report['mainDrainChecks'] = {}
            for mode in ('drain-timeout', 'drain-error', 'drain-success'):
                drained = subprocess.run([str(exe), mode], input='{}\n', capture_output=True,
                                         text=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(0, drained.returncode, drained.stdout + drained.stderr)
                outcome = json.loads(drained.stdout)
                self.assertTrue(outcome['passed'], outcome)
                self.assertEqual(0 if mode == 'drain-success' else 47, outcome['exitCode'])
                report['mainDrainChecks'][mode] = outcome
            if os.environ.get('WORKSPACE_OUTPUT_REPORT'):
                report['sourceSha256'] = hashlib.sha256(source.read_bytes()).hexdigest()
                report['harnessSha256'] = hashlib.sha256(fixture.read_bytes()).hexdigest()
                Path(os.environ['WORKSPACE_OUTPUT_REPORT']).write_text(json.dumps(report, indent=2), encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
