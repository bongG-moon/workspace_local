"""Compile the distributed diagnostic and exercise private loopback fixtures only."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from local_app.build_identity import build_identity


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'scripts/test-lab/field-freeze'
CSC = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
REFERENCE_FILES = ('deploy/Workspace.Desktop.cs', 'local_app/web/app.js', 'local_app/web/app.css',
                   'local_app/web/index.html', 'local_app/web/rendering.js', 'local_app/web/layout.js',
                   'local_app/native_window.py', 'local_app/input_compatibility.py', 'local_app/server.py')


def run(*args, ok=True):
    result = subprocess.run(args, capture_output=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
    if (result.returncode == 0) != ok:
        raise AssertionError((result.returncode, result.stdout, result.stderr))
    return result.stdout


# Replace only the HWND lookup in the loopback test. Both process identities,
# timestamps, listener ownership and the executable path are still checked.
HARNESS = r'''
using System;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Collections.Generic;
using Row = System.Collections.Generic.Dictionary<string,object>;
static class Reference {
    internal static readonly string Build = "stub";
    internal static readonly Dictionary<string,string> Files = new Dictionary<string,string>();
}
static class WindowCheck {
    internal static IntPtr FindMain(int pid) { return new IntPtr(212); }
}
class Harness {
    static void Require(bool value) {if (!value) throw new Exception("Unexpected result");}
    static void Main(string[] args) {
        if (args[0]=="verify") {
            var asm=Assembly.LoadFile(args[1]);
            var type=asm.GetType("Reference",true);
            const BindingFlags fields=BindingFlags.NonPublic|BindingFlags.Static;
            Require(asm.GetName().Version.ToString()=="1.2.0.0");
            Require((string)type.GetField("Build",fields).GetValue(null)==args[2]);
            Require((string)type.GetField("Digest",fields).GetValue(null)==args[3]);
            var files=(Dictionary<string,string>)type.GetField("Files",fields).GetValue(null);
            Require(files.Count==9 && files[@"local_app\server.py"]==args[4]);
            using(var zip=asm.GetManifestResourceStream("AX-Workspace-0.23.53.exe"))
            using(var sha=SHA256.Create())Require(BitConverter.ToString(sha.ComputeHash(zip)).Replace("-","")==args[3]);
            return;
        }
        if (args[0]=="history") {
            Require(HistoryCheck.Inspect(args[1],null).Contains(args[2]));
            return;
        }
        if (args[0]=="invalid") {
            foreach(var bad in new[]{new Row(), new Row{{"ok",true}}, new Row{{"ok",true},{"applied","false"}},
                    new Row{{"ok",false},{"applied",true}}}) {
                try{Recovery.Applied(bad);throw new Exception();}catch(InvalidDataException){}
            }
            return;
        }
        using (var app=new LocalApp(args[1],null)) {
            var target=Recovery.Observe(app,app.Ready());
            if(args[0]=="read") {Require(target!=null);return;}
            if(args[0]=="demo" || args[0]=="old" || args[0]=="foreign") {Require(target==null);return;}
            Require(target!=null);
            if(args[0]=="changed") {
                try{target.Run();throw new Exception();}catch(InvalidOperationException){}
                return;
            }
            Require(target.Run()==(args[0]!="off"));
            Require(target.SaveFailed==(args[0]=="transient"));
            try{target.Run();throw new Exception();}catch(InvalidOperationException){}
        }
    }
}
'''


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'Windows .NET Framework desktop compiler')
class FreezeDiagnostic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='ax freeze test ')
        cls.addClassCleanup(temp.cleanup)
        cls.path = Path(temp.name)
        cs = cls.path / 'Harness.cs'
        cs.write_text(HARNESS, encoding='utf-8')
        cls.harness = cls.path / 'Harness.exe'
        run(CSC, '/nologo', '/codepage:65001', '/r:System.Web.Extensions.dll',
            '/out:' + str(cls.harness), cs, SOURCE / 'LocalApp.cs', SOURCE / 'HistoryCheck.cs', SOURCE / 'Recovery.cs')
        # A private, non-GUI test executable, unrelated to the installed desktop.
        cls.host = cls.path / 'desktop/Workspace.Desktop.exe'
        cls.host.parent.mkdir()
        rows = []
        for name in REFERENCE_FILES:
            dest = cls.path / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(name.encode())
            rows.append(f'{hashlib.sha256(dest.read_bytes()).hexdigest()}\tCompany-Workspace/{name}\n')
        manifest = cls.path / 'fixture.tsv'
        manifest.write_bytes(''.join(rows).encode())
        cs = cls.path / 'Wait.cs'
        cs.write_text('[assembly:System.Reflection.AssemblyFileVersion("0.23.53.0")]'
                      'class Wait {static void Main(){System.Console.ReadLine();}}', encoding='ascii')
        run(CSC, '/nologo', '/out:' + str(cls.host), '/resource:' + str(manifest) + ',WorkspacePayload.manifest.tsv', cs)

    def test_standalone_embeds_verified_payload_and_matches_identity(self):
        exe = self.path / 'Check.exe'
        command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-File', SOURCE / 'Build.ps1',
                   '-AppFile', self.host, '-OutputFile', exe, '-ExpectedSha256']
        digest = hashlib.sha256(self.host.read_bytes()).hexdigest().upper()
        run(*command, '0' * 64, ok=False)
        self.assertFalse(exe.exists())
        run(*command, digest)
        server_sha = hashlib.sha256((self.path / 'local_app/server.py').read_bytes()).hexdigest()
        run(self.harness, 'verify', exe, build_identity(self.path)[:12], digest, server_sha[:12].upper())

    def test_input_modes_and_strict_recovery_response(self):
        pref = self.path / 'input-compatibility.json'
        for value, label in [({'enabled': False}, 'OFF (이전 설정)'),
                             ({'enabled': False, 'mode': 'off'}, 'OFF (사용 안 함)'),
                             ({'enabled': True, 'mode': 'off'}, '미확인')]:
            pref.write_text(json.dumps(value), encoding='utf-8')
            run(self.harness, 'history', self.path, '클릭 호환성 저장값 ' + label)
        run(self.harness, 'invalid')

    def test_recovery_explicit_single_post_for_same_live_identity_only(self):
        launch, token = secrets.token_hex(16), secrets.token_hex(32)
        requests = []
        with subprocess.Popen([self.host], stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as host:
            try:
                class Handler(BaseHTTPRequestHandler):
                    def log_message(self, *args):
                        pass

                    def do_GET(self):
                        requests.append((self.command, self.path, self.headers.get('Authorization') == 'Bearer ' + token))
                        if self.path == '/api/input-compatibility':
                            body = {'available': True}
                        elif self.command == 'POST':
                            body = {'ok': self.rfile.read(2) == b'{}', 'applied': case != 'off'}
                            if case == 'transient':
                                body['saved'] = False
                        else:
                            same = case != 'changed' or len(requests) <= 2
                            body = {'application': 'company-workspace',
                                    'workspaceVersion': '0.23.52' if case == 'old' else '0.23.53',
                                    'demo': case == 'demo', 'launchId': launch if same else '0'*32,
                                    'hostPid': host.pid + (case == 'foreign')}
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.write(json.dumps(body).encode('ascii'))

                    do_POST = do_GET

                with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as listener:
                    worker = threading.Thread(target=listener.serve_forever, daemon=True)
                    worker.start()
                    try:
                        port = listener.server_port
                        record = {'port': port, 'pid': os.getpid(), 'url': f'http://127.0.0.1:{port}/#token={token}'}
                        ready = {'version': '0.23.53', 'serverPid': os.getpid(), 'hostPid': host.pid, 'hwnd': 212,
                                 'event': 'ready', 'module': 'native', 'launchId': launch, 'at': time.time()}
                        (self.path / 'runtime.json').write_text(json.dumps(record))
                        (self.path / 'ui-diagnostics.json').write_text(json.dumps({'events': [ready]}))
                        for case in ['read', 'demo', 'old', 'foreign', 'changed', 'on', 'off', 'transient']:
                            with self.subTest(case=case):
                                requests.clear()
                                run(self.harness, case, self.path)
                                self.assertTrue(all(auth for _, _, auth in requests))
                                self.assertTrue(all(route in ('/api/input-compatibility', '/api/recover-input')
                                                    for _, route, _ in requests))
                                self.assertEqual([path for verb, path, _ in requests if verb == 'POST'],
                                                 ['/api/recover-input'] if case in ('on', 'off', 'transient') else [])
                    finally:
                        listener.shutdown()
                        worker.join(timeout=2)
            finally:
                host.stdin.close()
                host.wait(timeout=6)
