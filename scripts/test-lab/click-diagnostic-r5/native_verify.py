"""Compile exact r5 native class and run isolated hidden-window test fixtures."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[3]
STAGE = ROOT / 'build/click-diagnostic-0.23.49-r5'
OUT = ROOT / 'outputs/ax-click-diagnostic-r5/native'
OUT.mkdir(parents=True, exist_ok=True)
SOURCE = STAGE / 'deploy/Workspace.Desktop.cs'
source = SOURCE.read_text(encoding='utf-8-sig')
panel = OUT / 'ClickDiagnosticPanel.cs'
panel.write_text('using System;\n' + source[source.index('internal sealed class ClickDiagnosticPanel :'):], encoding='utf-8')
sdk = STAGE / 'build/desktop-host'
for name in ['Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll']:
    shutil.copyfile(sdk / name, OUT / name)
compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
refs = ['/reference:' + value for value in ['System.dll', 'System.Core.dll', 'System.Drawing.dll', 'System.Windows.Forms.dll', 'System.Web.Extensions.dll']]
refs += ['/reference:' + str(OUT / name) for name in ['Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll']]
fixture = Path(__file__).with_name('native_input_test.cs')
legacy = Path(__file__).with_name('native-lifecycle-test.cs').read_text(encoding='utf-8-sig')
# Only the test protocol revision and its OS adapter change. All 13 original
# startup/cancellation/late-completion assertions run unchanged.
legacy = legacy.replace('diagnosticVersion = "click-2"', 'diagnosticVersion = "click-5"')
legacy = legacy.replace('}, Web.Execute);', '}, Web.Execute, new FakeRawApi());')
old_fixture = OUT / 'InheritedNativeLifecycleTest.cs'
old_fixture.write_text(legacy, encoding='utf-8')
report = {'sourceSha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest(), 'fixtures': [], 'passed': False}
for main, files, expected in [('NativeInputTest', [fixture], 34), ('NativeLifecycleTest', [old_fixture, fixture], 13)]:
    exe = OUT / (main + '.exe')
    build = subprocess.run([str(compiler), '/nologo', '/target:exe', '/platform:x64', '/codepage:65001', '/main:' + main, '/out:' + str(exe), *refs, str(panel), *map(str, files)], capture_output=True, timeout=45)
    (OUT / (main + '-compile.txt')).write_bytes(build.stdout + build.stderr)
    if build.returncode:
        raise RuntimeError((build.stdout + build.stderr).decode('utf-8', 'replace'))
    run = subprocess.run([str(exe)], capture_output=True, timeout=55)
    text = (run.stdout + run.stderr).decode('utf-8', 'replace')
    (OUT / (main + '.txt')).write_text(text, encoding='utf-8')
    count = len(re.findall(r'^PASS ', text, re.M))
    row = {'name': main, 'exitCode': run.returncode, 'scenarios': count, 'expectedScenarios': expected, 'passed': run.returncode == 0 and count == expected}
    stress = re.search(r'^EXPORT_STRESS_CHARS (\d+)', text, re.M)
    if stress:
        row['twoSnapshotAnd512NativeExportCharacters'] = int(stress.group(1))
    report['fixtures'].append(row)
    print(json.dumps(row))
    if not row['passed']:
        print(text)
report['passed'] = all(row['passed'] for row in report['fixtures'])
(OUT / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
raise SystemExit(0 if report['passed'] else 1)
