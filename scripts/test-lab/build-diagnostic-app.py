from pathlib import Path
import io, subprocess, zipfile
ROOT=Path(__file__).resolve().parents[2]
DEST=ROOT/'build/ax-workspace-test-4ced4e9'
if DEST.exists(): raise SystemExit('Test source already exists')
DEST.mkdir()
raw=subprocess.check_output(['git','archive','HEAD'],cwd=ROOT)
import tarfile
with tarfile.open(fileobj=io.BytesIO(raw)) as archive: archive.extractall(DEST,filter='data')
def patch(name, old, new):
 p=DEST/name;s=p.read_text(encoding='utf-8-sig')
 if old not in s: raise ValueError(name+': missing patch target')
 p.write_text(s.replace(old,new),encoding='utf-8-sig' if name.endswith(('.ps1','.cs')) else 'utf-8')
extra=(ROOT/'scripts/test-lab/diagnostic-app/bridge-extra.py').read_text(encoding='utf-8-sig')
p=DEST/'local_app/bridge.py';p.write_text(p.read_text(encoding='utf-8')+'\n'+extra,encoding='utf-8')
patch('local_app/server.py','        sid = data.get("id")\n        if route ==', '''        sid = data.get("id")
        if route == '/api/test-diagnostics':
            from .bridge import diagnostic_action
            return self.reply(diagnostic_action(data, app.state))
        if route ==''')
patch('local_app/server.py','        app.app_updates.start()','        # Test edition: automatic update polling is disabled.')
patch('local_app/server.py',"        if route == '/api/app-update':", "        if route == '/api/app-update':\n            raise ValueError('테스트 앱은 자동 업데이트하지 않습니다.')\n        if route == '/api/app-update-disabled':")
patch('deploy/CompanyWorkspace.Standalone.cs','Options options = ParseOptions(args);', '''Options options = ParseOptions(args);
                options.StateRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CompanyAgent", "ax-workspace-test", "state");
                options.CacheRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CompanyAgent", "ax-workspace-test", "runtime");''')
patch('deploy/CompanyWorkspace.Standalone.cs','AX.Workspace.Desktop','AX.Workspace.Test')
p=DEST/'deploy/Start-CompanyWorkspace.ps1';s=p.read_text(encoding='utf-8-sig');s='\n'.join(line for line in s.split('\n') if 'if (Invoke-WorkspaceManagedUpdate -State' not in line);p.write_text(s,encoding='utf-8-sig')
for name in ('local_app/web/index.html','deploy/Workspace.Desktop.cs','local_app/attention.py'):
 p=DEST/name;s=p.read_text(encoding='utf-8-sig').replace('AX Workspace','AX Workspace Test').replace('AX.Workspace.Desktop','AX.Workspace.Test');p.write_text(s,encoding='utf-8-sig' if name.endswith('.cs') else 'utf-8')
p=DEST/'local_app/web/app.js';p.write_text(p.read_text(encoding='utf-8')+'\n'+(ROOT/'scripts/test-lab/diagnostic-app/browser-extra.js').read_text(encoding='utf-8-sig'),encoding='utf-8')
print(DEST)
