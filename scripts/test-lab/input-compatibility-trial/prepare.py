"""Stage an explicitly selected input-routing trial without changing public r9."""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
R9 = HERE.parent / 'click-diagnostic-r9'
spec = importlib.util.spec_from_file_location('r9_prepare', R9 / 'prepare.py')
r9 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r9)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def instrument_trial(text):
    if 'private bool hostInputProcessingApplied;' not in text:
        raise ValueError('The reviewed compatibility option is missing from this source.')
    if text.count('        Text = "AX Workspace";') != 1:
        raise ValueError('The native window ownership title contract changed.')
    text = r9.replace_once(text,
        '        this.host = host; this.view = view; this.mode = mode; this.scriptId=scriptId;',
        '        this.host = host; this.view = view; this.mode = mode; this.scriptId=scriptId;\n'
        '        var appliedField = host.GetType().GetField("hostInputProcessingApplied", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);\n'
        '        if (appliedField == null || appliedField.FieldType != typeof(bool)) throw new System.InvalidOperationException("Trial routing evidence is unavailable");\n'
        '        bool routingApplied = (bool)appliedField.GetValue(host);\n'
        '        string trialMode = routingApplied ? "compatibility" : "baseline";')
    text = r9.replace_once(text, '        Emit(new {kind="start", schemaVersion=9, mode=mode,',
        '        Emit(new {kind="start", schemaVersion=9, edition="input-compatibility-trial-1", trialMode=trialMode,\n'
        '            hostInputProcessing=routingApplied, routingChanged=routingApplied,\n'
        '            osVersion=System.Environment.OSVersion.Version.ToString(),\n'
        '            sdkAssemblyVersion=typeof(Microsoft.Web.WebView2.Core.CoreWebView2).Assembly.GetName().Version.ToString(), mode=mode,')
    # r9 preserves the original caption throughout recording and cleanup.
    # Reject a future lifecycle mutation instead of silently rewriting it.
    if re.search(r'\bhost\s*\.\s*Text\s*(?:\+=|=)', text):
        raise ValueError('Every trace lifecycle must preserve the native ownership title.')
    text = r9.replace_once(text, '"click-r9-" + System.DateTime.UtcNow',
        '"input-trial-" + System.DateTime.UtcNow')
    text = r9.replace_once(text, '"CompanyAgent","click-r9",System.Guid.NewGuid()',
        '"CompanyAgent","input-compatibility-trial",System.Guid.NewGuid()')
    return text


def prepare(destination, repository=ROOT):
    repository, destination = Path(repository).resolve(), Path(destination).resolve()
    source_host = (repository / 'deploy/Workspace.Desktop.cs').read_text(encoding='utf-8-sig').replace('\r\n', '\n')
    # Check every integration anchor before r9 creates a stage.
    instrument_trial(r9.instrument_host(source_host))
    launcher = (repository / 'local_app/native_window.py').read_text(encoding='utf-8-sig')
    if 'AX_WORKSPACE_INPUT_COMPATIBILITY' not in launcher or 'hostInputProcessing' not in launcher:
        raise ValueError('The compatibility-aware Python host launcher is missing.')
    result = r9.prepare(destination, repository)
    host_path = destination / 'deploy/Workspace.Desktop.cs'
    host_path.write_text(instrument_trial(host_path.read_text(encoding='utf-8')), encoding='utf-8')
    server_path = destination / 'local_app/server.py'
    server_path.write_text(r9.replace_once(server_path.read_text(encoding='utf-8-sig'),
        '/ "CompanyAgent/click-r9/direct-state")',
        '/ "CompanyAgent/input-compatibility-trial/direct-state")'), encoding='utf-8')
    provenance = result['provenance']
    provenance.update(edition='input-compatibility-trial-1', experimental=True,
        traceImplementation='r9 instrumentation reused in this isolated stage',
        routingChanged=None, routingSelection='See actual start.hostInputProcessing for each run',
        routingModes={'baseline': False, 'compatibility': True}, windows10FixVerified=False,
        trialSha256={p.name: sha(p) for p in HERE.iterdir() if p.is_file()},
        stagedHostSha256=sha(host_path))
    provenance['sourceSha256']['local_app/native_window.py'] = sha(repository / 'local_app/native_window.py')
    (destination / 'build/desktop-host/trace-build.json').write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--repository', type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(prepare(args.destination, args.repository), ensure_ascii=False))
