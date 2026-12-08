"""Exercise short build scratch paths with Windows PowerShell 5.1.

All input, output and TEMP overrides belong to each test. No registry, user
profile, installed application or global environment setting is changed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'deploy/Workspace.BuildPaths.ps1'
POWERSHELL = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


@unittest.skipUnless(os.name == 'nt' and POWERSHELL.is_file(), 'Windows PowerShell 5.1 required')
class BuildPathTests(unittest.TestCase):
    def setUp(self):
        # A short name also permits testing the preferred repository location.
        self.root = Path(tempfile.mkdtemp(prefix='')).absolute()
        self.addCleanup(self.clean_fixture)
        self.temp = self.root / 't'
        self.temp.mkdir()
        self.probe = self.root / 'probe.ps1'
        self.probe.write_text(r'''
param([string]$Helper, [string]$RepoRoot, [string]$Kind,
      [int]$Count=1, [string]$CopySource)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
try {
    . $Helper
    $stages = @()
    for ($i=0; $i -lt $Count; $i++) {
        $stages += New-WorkspaceBuildStage -RepoRoot $RepoRoot -Kind $Kind
    }
    $copyHash = $null
    if ($CopySource) {
        $target = Join-Path $stages[0] 'Company-Workspace\local_app\native_fonts\AXWorkspaceUpdate-SemiBold.ttf'
        New-Item -ItemType Directory -Path (Split-Path $target -Parent) -Force | Out-Null
        Copy-Item -LiteralPath $CopySource -Destination $target -ErrorAction Stop
        $copyHash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    [ordered]@{ok=$true;stages=$stages;copyHash=$copyHash} | ConvertTo-Json -Compress
} catch {
    [ordered]@{ok=$false;type=$_.Exception.GetType().FullName;message=$_.Exception.Message} | ConvertTo-Json -Compress
}
''', encoding='utf-8-sig')

    def clean_fixture(self):
        # Only the freshly allocated fixture is removable; junctions used below
        # are removed explicitly before this cleanup can inspect their targets.
        self.assertTrue(self.root.is_absolute())
        self.assertEqual(self.root.parent.resolve(), Path(tempfile.gettempdir()).resolve())
        if self.root.exists():
            shutil.rmtree(self.root)

    def run_probe(self, repo, *, kind='bundle', count=1, copy_source=None, temp=None):
        environment = os.environ.copy()
        environment['TEMP'] = environment['TMP'] = str(temp or self.temp)
        # Match the publisher's Windows PowerShell child-module isolation.
        for key in list(environment):
            if key.casefold() == 'psmodulepath':
                del environment[key]
        args = [str(POWERSHELL), '-NoProfile', '-NoLogo', '-ExecutionPolicy', 'Bypass',
                '-File', str(self.probe), '-Helper', str(HELPER), '-RepoRoot', str(repo),
                '-Kind', kind, '-Count', str(count)]
        if copy_source:
            args.extend(['-CopySource', str(copy_source)])
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=environment, timeout=20,
                                creationflags=HIDDEN)
        output = result.stdout.decode('utf-8-sig', errors='replace').strip()
        self.assertEqual(0, result.returncode, result.stderr.decode('utf-8', errors='replace'))
        self.assertTrue(output, result.stderr.decode('utf-8', errors='replace'))
        # A concise diagnostic message may precede the structured probe result.
        return json.loads(output.splitlines()[-1])

    def deep_repo(self):
        repo = self.root / 'workspace_local-main (6)' / ('긴 소스 경로 ' * 8).rstrip() / 'source'
        repo.mkdir(parents=True)
        return repo

    def short_temp_or_skip(self):
        if len(str(self.temp / ('axw-' + '0' * 32))) > 90:
            self.skipTest('This test process has a long TEMP; run in the normal Windows build environment')

    def test_short_repository_keeps_local_stage(self):
        if len(str(self.root / 'build' / ('bundle-' + '0' * 32))) > 90:
            self.skipTest('Temporary fixture root is too long to exercise the preferred local stage')
        result = self.run_probe(self.root)
        self.assertTrue(result['ok'], result)
        stage = Path(result['stages'][0])
        self.assertEqual(stage.parent, self.root / 'build')
        self.assertTrue(stage.is_dir())
        self.assertLessEqual(len(str(stage)), 90)

    def test_deep_unicode_source_uses_short_scratch_and_copies_font(self):
        self.short_temp_or_skip()
        repo = self.deep_repo()
        sentinel = repo / 'original-source.txt'
        sentinel.write_bytes(b'original source is not moved or rewritten')
        font = ROOT / 'local_app/native_fonts/AXWorkspaceUpdate-SemiBold.ttf'
        result = self.run_probe(repo, copy_source=font)
        self.assertTrue(result['ok'], result)
        stage = Path(result['stages'][0])
        self.assertEqual(stage.parent, self.temp)
        self.assertLessEqual(len(str(stage)), 90)
        self.assertEqual(result['copyHash'], hashlib.sha256(font.read_bytes()).hexdigest())
        self.assertEqual(sentinel.read_bytes(), b'original source is not moved or rewritten')
        self.assertTrue((repo / 'build').is_dir())
        self.assertEqual(list((repo / 'build').iterdir()), [])

    def test_all_builder_kinds_get_distinct_empty_directories(self):
        self.short_temp_or_skip()
        repo = self.deep_repo()
        observed = set()
        for kind in ['bundle', 'standalone', 'release', 'installer', 'online-installer', 'verify']:
            with self.subTest(kind=kind):
                result = self.run_probe(repo, kind=kind, count=2)
                self.assertTrue(result['ok'], result)
                self.assertEqual(len(result['stages']), 2)
                for value in result['stages']:
                    stage = Path(value)
                    self.assertNotIn(stage, observed)
                    observed.add(stage)
                    self.assertEqual(stage.parent, self.temp)
                    self.assertTrue(stage.is_dir())
                    self.assertEqual(list(stage.iterdir()), [])
                    self.assertLessEqual(len(str(stage)), 90)
        self.assertEqual(len(observed), 12)

    def test_no_short_location_fails_before_partial_build(self):
        repo = self.deep_repo()
        deep_temp = self.root / ('long-temp-' * 10)
        deep_temp.mkdir()
        result = self.run_probe(repo, temp=deep_temp)
        self.assertFalse(result['ok'], result)
        self.assertTrue(result['message'])
        self.assertEqual(list(deep_temp.iterdir()), [])
        self.assertEqual(list((repo / 'build').iterdir()), [])

    def test_invalid_kind_cannot_escape_selected_root(self):
        self.short_temp_or_skip()
        repo = self.deep_repo()
        result = self.run_probe(repo, kind='../outside')
        self.assertFalse(result['ok'], result)
        self.assertEqual(list(self.temp.iterdir()), [])

    def make_junction(self, link, target):
        script = self.root / 'junction.ps1'
        script.write_text("param([string]$Link,[string]$Target)\n"
                          "$ErrorActionPreference='Stop'\n"
                          "New-Item -ItemType Junction -Path $Link -Target $Target | Out-Null\n",
                          encoding='utf-8-sig')
        result = subprocess.run([str(POWERSHELL), '-NoProfile', '-ExecutionPolicy', 'Bypass',
                                 '-File', str(script), '-Link', str(link), '-Target', str(target)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=HIDDEN, timeout=15)
        if result.returncode:
            self.skipTest('Directory junction creation is unavailable in this test environment')
        self.addCleanup(lambda: os.rmdir(link) if link.exists() else None)

    def test_repository_reparse_root_is_rejected(self):
        self.short_temp_or_skip()
        target = self.root / 'real-source'
        target.mkdir()
        sentinel = target / 'keep.txt'
        sentinel.write_bytes(b'preserve source')
        link = self.root / 'linked-source'
        self.make_junction(link, target)
        result = self.run_probe(link)
        self.assertFalse(result['ok'], result)
        self.assertEqual(list(target.iterdir()), [sentinel])
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_temporary_reparse_root_is_rejected(self):
        self.short_temp_or_skip()
        repo = self.deep_repo()
        target = self.root / 'real-temp'
        target.mkdir()
        # Keep this candidate short so rejection exercises reparse validation,
        # rather than the independent maximum-length guard.
        link = self.root / 'l'
        self.assertLessEqual(len(str(link / ('axw-' + '0' * 32))), 90)
        self.make_junction(link, target)
        result = self.run_probe(repo, temp=link)
        self.assertFalse(result['ok'], result)
        self.assertEqual(list(target.iterdir()), [])

    def test_report_directory_junction_is_rejected_even_with_short_scratch(self):
        self.short_temp_or_skip()
        repo = self.deep_repo()
        target = self.root / 'reports'
        target.mkdir()
        self.make_junction(repo / 'build', target)
        result = self.run_probe(repo)
        self.assertFalse(result['ok'], result)
        self.assertEqual(list(target.iterdir()), [])
        self.assertEqual(list(self.temp.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
