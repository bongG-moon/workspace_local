"""Create an isolated diagnostic from current tracked source, including reviewed edits."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]

def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Diagnostic integration anchor changed: ' + old[:100])
    return text.replace(old, new, 1)

def instrument_host(text):
    text = replace_once(text, '    private WebView2 view;', '    private WebView2 view;\n    private ClickTraceSession clickTrace;')
    text = replace_once(text, '        FormClosed += delegate\n        {\n            CancelEventPoll();',
                        '        FormClosed += delegate\n        {\n            if (clickTrace != null) clickTrace.Dispose();\n            CancelEventPoll();')
    text = replace_once(text, '            if (view != null) { Controls.Remove(view); view.Dispose(); }',
                        '            if (clickTrace != null) { clickTrace.Dispose(); clickTrace = null; }\n            if (view != null) { Controls.Remove(view); view.Dispose(); }')
    text = replace_once(text, '            var core = view.CoreWebView2;\n            view.ZoomFactorChanged',
                        '            var core = view.CoreWebView2;\n            clickTrace = await ClickTraceSession.Attach(this, view);\n            view.ZoomFactorChanged')
    return text + '\n' + (HERE / 'ClickTraceSession.cs').read_text(encoding='utf-8')

def safe_name(name):
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name:
        raise ValueError('Unsafe source path')
    return name

def prepare(destination, repository=ROOT):
    repository, destination = Path(repository).resolve(), Path(destination).resolve()
    if destination.exists():
        raise ValueError('Destination already exists; choose a fresh directory')
    files = subprocess.check_output(['git','ls-files','-z'], cwd=repository).decode('utf-8').split('\0')
    data = {}
    for name in filter(None, files):
        name = safe_name(name)
        path = repository / name
        if path.is_symlink(): raise ValueError('Source links are unsupported: ' + name)
        if path.is_file(): data[name] = path.read_bytes()
    source = 'deploy/Workspace.Desktop.cs'
    # Fail all integration checks before creating the destination.
    host = instrument_host(data[source].decode('utf-8-sig').replace('\r\n','\n'))
    bundle = data['deploy/New-WorkspaceBundle.ps1'].decode('utf-8-sig')
    bundle = replace_once(bundle, "'desktop-build.json'))", "'desktop-build.json','AxClickTrace.dll','dom-audit.js','trace-build.json'))")
    names = [source,'local_app/web/app.js','deploy/WebView2.lock.json']
    version=re.search(r'^WORKSPACE_VERSION = "([0-9.]+)"',data['local_app/server.py'].decode('utf-8-sig'),re.M)
    if not version:raise ValueError('App version is missing')
    sdk_lock=json.loads(data['deploy/WebView2.lock.json'].decode('utf-8-sig'))
    provenance = dict(edition='click-diagnostic-9', diagnosticRevision='keyboard-boundary-20261202', appVersion=version[1],baseCommit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=repository,text=True).strip(),
                      sourceSha256={n:hashlib.sha256(data[n]).hexdigest() for n in names},
                      diagnosticSha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in HERE.iterdir() if p.is_file()},
                      sourceMeaning='Current tracked working-tree bytes, not necessarily identical to HEAD',
                      sdkPackage={key:sdk_lock[key] for key in ('package','version','sha256')},
                      routingChanged=False)
    data[source] = host.encode('utf-8')
    data['deploy/New-WorkspaceBundle.ps1'] = bundle.encode('utf-8')
    server=data['local_app/server.py'].decode('utf-8-sig')
    server=replace_once(server,'/ "CompanyAgent/local-ui")','/ "CompanyAgent/click-r9/direct-state")')
    data['local_app/server.py']=server.encode('utf-8')
    destination.mkdir(parents=True, exist_ok=False)
    for name, value in data.items():
        path=destination/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(value)
    helper=destination/'build/desktop-host';helper.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(HERE/'dom-audit.js',helper/'dom-audit.js')
    (helper/'trace-build.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
    return dict(destination=str(destination), trackedFiles=len(data), provenance=provenance)

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--destination',type=Path,required=True)
    p.add_argument('--repository',type=Path,default=ROOT)
    a=p.parse_args()
    print(json.dumps(prepare(a.destination,a.repository),ensure_ascii=False))
