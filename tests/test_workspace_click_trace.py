"""Current-source diagnostic staging must preserve current edits and app boundaries."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
HERE=ROOT/'scripts/test-lab/click-diagnostic-r9'
spec=importlib.util.spec_from_file_location('click_trace_prepare',HERE/'prepare.py')
prepare=importlib.util.module_from_spec(spec);spec.loader.exec_module(prepare)

class ClickTracePreparationTests(unittest.TestCase):
    def test_current_host_integration_and_source_guard(self):
        source=(ROOT/'deploy/Workspace.Desktop.cs').read_text(encoding='utf-8-sig')
        result=prepare.instrument_host(source)
        self.assertIn('await ClickTraceSession.Attach(this, view)',result)
        self.assertIn('clickTrace.Dispose(); clickTrace = null',result)
        self.assertEqual(result.count('        Text = "AX Workspace";'),1)
        self.assertNotRegex(result,r'\bhost\s*\.\s*Text\s*(?:\+=|=)')
        with self.assertRaises(ValueError):prepare.instrument_host(source.replace('private WebView2 view;','private WebView2 renamed;'))

    def test_recording_and_cleanup_preserve_title_and_keep_stop_controls(self):
        trace=(HERE/'ClickTraceSession.cs').read_text(encoding='utf-8')
        self.assertNotRegex(trace,r'\bhost\s*\.\s*Text\s*(?:\+=|=)')
        self.assertIn('message.WParam.ToInt32() == MarkKey',trace)
        self.assertIn('message.WParam.ToInt32() == StopKey',trace)
        self.assertIn('await StopAsync()',trace)
        self.assertIn('kind="start", schemaVersion=9',trace)
        self.assertIn('kind="stop",rawReleased=rawReleased',trace)
        self.assertIn('UnregisterHotKey(Handle,MarkKey); UnregisterHotKey(Handle,StopKey);',trace)

    def test_existing_destination_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            marker=Path(folder)/'keep';marker.write_text('data')
            with self.assertRaises(ValueError):prepare.prepare(folder)
            self.assertEqual(marker.read_text(),'data')

    def test_paths_cannot_escape_source(self):
        for value in ('../other','/absolute','a\\b','C:/outside'):
            with self.subTest(value=value),self.assertRaises(ValueError):prepare.safe_name(value)

    def test_stage_uses_current_worktree_bytes_and_separate_default_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'repo';root.mkdir();destination=Path(folder)/'stage'
            files={name:(ROOT/name).read_bytes() for name in ('deploy/Workspace.Desktop.cs','local_app/web/app.js','deploy/WebView2.lock.json','deploy/New-WorkspaceBundle.ps1','local_app/server.py')}
            files['local_app/web/app.js']+=b'\n// local reviewed edit\n'
            for name,data in files.items():target=root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            def git(args,**kwargs):return ('\0'.join(files)+'\0').encode() if args[1]=='ls-files' else 'a'*40+'\n'
            with patch.object(prepare.subprocess,'check_output',side_effect=git):report=prepare.prepare(destination,root)
            self.assertEqual((destination/'local_app/web/app.js').read_bytes(),files['local_app/web/app.js'])
            staged_host=(destination/'deploy/Workspace.Desktop.cs').read_text()
            self.assertEqual(staged_host.count('        Text = "AX Workspace";'),1)
            self.assertNotRegex(staged_host,r'\bhost\s*\.\s*Text\s*(?:\+=|=)')
            self.assertIn('CompanyAgent/click-r9/direct-state',(destination/'local_app/server.py').read_text())
            self.assertFalse(report['provenance']['routingChanged'])
            self.assertEqual(report['provenance']['edition'],'click-diagnostic-9')
            self.assertEqual(report['provenance']['sdkPackage']['version'],json.loads(files['deploy/WebView2.lock.json'])['version'])
            self.assertTrue((destination/'build/desktop-host/trace-build.json').is_file())

if __name__=='__main__':unittest.main()
