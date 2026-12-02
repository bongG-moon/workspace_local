"""Exercise the shipped PowerShell launcher with a console-only child, never UI input."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / 'scripts/test-lab/click-diagnostic-r9/Start-ClickTrace.ps1'

FAKE_CHILD = r'''
using System;
using System.IO;
using System.Collections.Generic;
using System.Web.Script.Serialization;
class Probe {
    static int Main(string[] args) {
        string path=Environment.GetEnvironmentVariable("AX_CLICK_TRACE_STARTUP_FILE");
        string scenario=Environment.GetEnvironmentVariable("AX_FAKE_TRACE_SCENARIO");
        if(scenario=="bootstrap_exits"&&(args.Length==0||args[0]!="--host")) {
            var start=new System.Diagnostics.ProcessStartInfo(System.Diagnostics.Process.GetCurrentProcess().MainModule.FileName,"--host");
            start.UseShellExecute=false;start.CreateNoWindow=true;start.WindowStyle=System.Diagnostics.ProcessWindowStyle.Hidden;
            System.Diagnostics.Process.Start(start);return 0;
        }
        if(args.Length>0&&args[0]=="--host")System.Threading.Thread.Sleep(200);
        if(scenario=="no_handshake")return 0;
        if(scenario=="exit_failure")return 7;
        var json=new JavaScriptSerializer();
        string requested=Environment.GetEnvironmentVariable("AX_CLICK_TRACE_BROWSER_EXECUTABLE_FOLDER");
        var row=new Dictionary<string,object> {
            {"format",1},{"status",scenario=="mismatch"?"failed":"runtime_verified"},
            {"runtime","test-runtime"},{"hostPid",System.Diagnostics.Process.GetCurrentProcess().Id},
            {"requested",scenario=="string_boolean"?(object)"true":!String.IsNullOrEmpty(requested)},
            {"loadedFromRequestedFolder",!String.IsNullOrEmpty(requested)?(object)(scenario!="mismatch"):null}
        };
        File.WriteAllText(path+".tmp",json.Serialize(row));File.Move(path+".tmp",path);
        File.WriteAllText(Path.Combine(Path.GetDirectoryName(path),"child-environment.json"),json.Serialize(new {
            profile=Environment.GetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER"),
            runtime=Environment.GetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER"),
            keyboardBoundary=Environment.GetEnvironmentVariable("AX_CLICK_TRACE_KEYS")
        }));
        string dir=Environment.GetEnvironmentVariable("AX_CLICK_TRACE_DIR");
        if(scenario!="missing_summary") {
            Directory.CreateDirectory(dir);
            File.WriteAllText(Path.Combine(dir,"fake.jsonl.summary.json"),json.Serialize(new {
                schemaVersion=9,kind="stop",finalWebCaptured=scenario!="incomplete",writerFailed=0,writerDropped=0
            }));
        }
        System.Threading.Thread.Sleep(300);
        return scenario=="exit_failure"?7:0;
    }
}
'''


@unittest.skipUnless(os.name == 'nt', 'PowerShell and .NET Framework launcher tests')
class TraceLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='ax-trace-launcher-')
        cls.base = Path(cls.temporary.name)
        shutil.copy2(LAUNCHER, cls.base / LAUNCHER.name)
        source = cls.base / 'Fake.cs'
        source.write_text(FAKE_CHILD, encoding='utf-8')
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        subprocess.run([str(compiler), '/nologo', '/target:exe', '/r:System.Web.Extensions.dll',
                        '/out:' + str(cls.base / 'AX-Workspace-Fake.exe'), str(source)], check=True,
                       capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def invoke(self, scenario='ok', mode='light', runtime=False, keyboard=False):
        run = self.base / ('run-' + os.urandom(6).hex())
        env = os.environ.copy()
        env.update(AX_FAKE_TRACE_SCENARIO=scenario, WEBVIEW2_USER_DATA_FOLDER='inherited-shared-profile',
                   WEBVIEW2_BROWSER_EXECUTABLE_FOLDER='inherited-runtime', AX_CLICK_TRACE_KEYS='1')
        command = ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                   str(self.base / LAUNCHER.name), '-RunDirectory', str(run), '-Mode', mode,
                   '-StartupTimeoutSeconds', '2']
        if runtime:
            command.extend(['-BrowserExecutableFolder', str(self.base)])
        if keyboard:
            command.append('-KeyboardBoundaryTrace')
        child = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        result = json.loads((run / 'launch-result.json').read_text(encoding='utf-8-sig'))
        return child, result, run

    def test_default_reports_started_not_completion_and_isolates_profile(self):
        child, result, run = self.invoke()
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['recordingStatus'], 'not_confirmed')
        self.assertFalse(result['clickSuccessVerified'])
        inherited = json.loads((run / 'child-environment.json').read_text())
        self.assertEqual(Path(inherited['profile']), run / 'state/webview2')
        self.assertEqual(inherited['runtime'], 'inherited-runtime')
        self.assertEqual(inherited['keyboardBoundary'], '0')
        self.assertFalse(result['keyboardBoundaryRequested'])

    def test_keyboard_observation_is_explicit_and_child_scoped(self):
        child, result, run = self.invoke(mode='detail', keyboard=True)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertTrue(result['keyboardBoundaryRequested'])
        env = json.loads((run / 'child-environment.json').read_text())
        self.assertEqual(env['keyboardBoundary'], '1')

    def test_keyboard_observation_rejects_off_before_creating_run(self):
        run = self.base / 'keyboard-off-not-created'
        child = subprocess.run(['powershell', '-NoProfile', '-File', str(self.base / LAUNCHER.name),
                                '-RunDirectory', str(run), '-Mode', 'off', '-KeyboardBoundaryTrace'],
                               capture_output=True, text=True, timeout=10)
        self.assertNotEqual(child.returncode, 0)
        self.assertFalse(run.exists())

    def test_explicit_runtime_is_checked_without_claiming_completion(self):
        child, result, run = self.invoke(runtime=True)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['recordingStatus'], 'not_confirmed')
        self.assertTrue(result['loadedFromRequestedFolder'])
        self.assertFalse(result['clickSuccessVerified'])
        env = json.loads((run / 'child-environment.json').read_text())
        self.assertEqual(env['runtime'], str(self.base))

    def test_off_still_requires_runtime_handshake(self):
        child, result, _ = self.invoke(mode='off')
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['recordingStatus'], 'disabled')
        self.assertEqual(result['runtime'], 'test-runtime')

    def test_failed_bootstrap_or_missing_mismatched_evidence_never_succeeds(self):
        for scenario in ('exit_failure', 'no_handshake', 'mismatch', 'string_boolean'):
            with self.subTest(scenario=scenario):
                child, result, _ = self.invoke(scenario, runtime=True)
                self.assertNotEqual(child.returncode, 0)
                self.assertEqual(result['status'], 'failed')
                self.assertFalse(result['clickSuccessVerified'])

    def test_bootstrap_exit_zero_does_not_mean_application_exited(self):
        child, result, _ = self.invoke('bootstrap_exits')
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(result['status'], 'started')
        self.assertNotEqual(result['bootstrapPid'], result['hostPid'])

    def test_startup_does_not_claim_final_recording_health(self):
        for scenario in ('missing_summary', 'incomplete'):
            with self.subTest(scenario=scenario):
                child, result, _ = self.invoke(scenario)
                self.assertEqual(child.returncode, 0, child.stderr)
                self.assertEqual(result['status'], 'started')
                self.assertEqual(result['recordingStatus'], 'not_confirmed')
                self.assertFalse(result['clickSuccessVerified'])

    def test_missing_runtime_fails_before_creating_run(self):
        run = self.base / 'not-created'
        child = subprocess.run(['powershell', '-NoProfile', '-File', str(self.base / LAUNCHER.name),
                                '-RunDirectory', str(run), '-BrowserExecutableFolder', str(self.base / 'absent')],
                               capture_output=True, text=True, timeout=10)
        self.assertNotEqual(child.returncode, 0)
        self.assertFalse(run.exists())


if __name__ == '__main__':
    unittest.main()
