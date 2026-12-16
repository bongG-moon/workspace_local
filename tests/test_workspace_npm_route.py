"""Automatic npm discovery. No real CLI, credential store, user settings or service."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from local_app.bridge import (CancelledError, LaunchDiagnosticError, _launched_user_settings, bind_config_dir,
                              probe_discovered_cli, resolve_cli, runtime_context)
from local_app.claude_shell import installed_shell
from local_app.owned_process import run_owned

TEMPLATES = Path(__file__).parent / 'fixtures' / 'npm_claude_shims'
HELP = '--input-format --output-format --permission-prompt-tool\n  auth [options]  Manage authentication'


@unittest.skipUnless(os.name == 'nt', 'Windows terminal wrappers')
class NpmRouteTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / '.claude'
        self.root.mkdir()
        self.ps = self.home / 'AppData/Roaming/npm/claude.ps1'
        self.cmd = self.ps.with_suffix('.cmd')
        self.ps.parent.mkdir(parents=True)
        self.install('native')
        self.enterContext(patch.dict(os.environ, {
            'USERPROFILE': str(self.home), 'COMPANY_WORKSPACE_CLAUDE_ENTRY': str(self.ps),
            'COMPANY_WORKSPACE_CLAUDE_NPM_PS1': str(self.ps), 'COMPANY_WORKSPACE_CLAUDE_PROFILE': '0',
            'COMPANY_WORKSPACE_CLAUDE_UNAVAILABLE': '', 'COMPANY_AGENT_CLAUDE': '',
            'COMPANY_WORKSPACE_CLAUDE_NATIVE_CANDIDATE': '', 'COMPANY_WORKSPACE_SHELL': installed_shell('windows'),
            'CLAUDE_CODE_USE_COWORK_PLUGINS': '',
        }))
        os.environ.pop('CLAUDE_CONFIG_DIR', None)
        self.calls, self.hint = [], {}
        self.status = {'configDirectory': str(self.root), 'loggedIn': True,
                       'authMethod': 'oauth_token', 'private': 'NO_PERSISTENCE'}
        self.version = '2.1.348 (Claude Code)'
        self.help = HELP

    def install(self, kind):
        for path in (self.ps, self.cmd):
            shutil.copyfile(TEMPLATES / (kind + path.suffix + '.txt'), path)

    def probe(self, args, **kw):
        entry = args[8] if '-Entry' in args else args[0]
        flag = args[-1]
        self.calls.append((Path(entry), flag))
        if flag == '--version':
            text = self.version
        elif flag == '--help':
            text = self.help
        else:
            self.assertEqual(['auth', 'status'], args[-2:])
            self.assertLessEqual(kw['timeout'], 4)
            self.assertLessEqual(kw['output_limit'], 16384)
            if isinstance(self.status, Exception):
                raise self.status
            text = self.status if isinstance(self.status, str) else json.dumps(self.status)
        return subprocess.CompletedProcess(args, 0, stdout=text)

    def select(self, command=None, **options):
        with patch('local_app.bridge.run_owned', side_effect=self.probe):
            return probe_discovered_cli(command or resolve_cli(), profile_hint=self.hint, **options)

    def test_known_pairs_use_cmd_and_only_bind_matching_user_profile_once(self):
        for kind in ('native', 'node'):
            self.install(kind)
            self.calls.clear()
            command, info = self.select()
            self.assertEqual(str(self.cmd), runtime_context(command)['entry'])
            self.assertEqual('-AxNpmCmd', command[9])
            self.assertEqual(['-AxConfigDir', str(self.root)], command[-2:])
            self.assertEqual(self.root / 'settings.json', _launched_user_settings(command, os.environ, self.home))
            self.assertEqual([(self.cmd, k) for k in ('--version', '--help', 'status')], self.calls)
            self.assertEqual((command, info), self.select())
            self.assertEqual(1, self.calls.count((self.cmd, 'status')))
            self.assertNotIn('NO_PERSISTENCE', str((self.hint, command, info)))
            self.assertNotIn('oauth_token', str(self.hint))
            self.assertNotIn('CLAUDE_CONFIG_DIR', os.environ)
            self.assertEqual([], list(self.root.iterdir()))
        self.version = '2.1.349 (Claude Code)'
        self.select()
        self.assertEqual(2, self.calls.count((self.cmd, 'status')))

    def test_custom_missing_mixed_and_unapproved_entries_keep_original(self):
        for condition in ('alias', 'custom', 'missing', 'modified', 'mixed', 'foreign', 'explicit'):
            with self.subTest(condition=condition), patch.dict(os.environ):
                self.install('native')
                self.calls.clear()
                if condition == 'alias':
                    os.environ.pop('COMPANY_WORKSPACE_CLAUDE_NPM_PS1')
                elif condition == 'custom':
                    self.ps.write_text('custom script')
                elif condition == 'missing':
                    self.cmd.unlink()
                elif condition == 'modified':
                    self.cmd.write_text('other wrapper')
                elif condition == 'mixed':
                    shutil.copyfile(TEMPLATES / 'node.cmd.txt', self.cmd)
                elif condition == 'foreign':
                    os.environ['USERPROFILE'] = str(self.home / 'different-user')
                else:
                    os.environ['COMPANY_AGENT_CLAUDE'] = str(self.ps)
                self.assertEqual(str(self.ps), self.select()[0][-1])
                self.assertEqual([(self.ps, k) for k in ('--version', '--help')], self.calls)

    def test_config_entry_precedence_and_native_candidate(self):
        configured = self.home / 'managed'
        configured.mkdir()
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(configured)):
            command, _ = self.select()
            self.assertEqual(str(configured), runtime_context(command)['configRoot'])
            self.assertEqual([str(self.cmd), '-AxNpmCmd'], command[-2:])
            self.assertEqual(configured / 'settings.json', _launched_user_settings(command, os.environ, self.home))
        command, _ = self.select(bind_config_dir(resolve_cli(), str(configured)))
        self.assertEqual([str(self.cmd), '-AxNpmCmd', '-AxConfigDir', str(configured)], command[-4:])
        self.assertNotIn((self.cmd, 'status'), self.calls)
        native = self.home / 'claude.exe'
        native.touch()
        with patch.dict(os.environ, COMPANY_WORKSPACE_CLAUDE_NATIVE_CANDIDATE=str(native)):
            command, _ = self.select()
            self.assertEqual([str(native)], command)

    def test_app_automatic_restart_reconnect_and_explicit_ps1_precedence(self):
        from local_app.server import LocalApp
        state = self.home / 'state'
        with patch('local_app.bridge.run_owned', side_effect=self.probe):
            for _ in range(2):
                app = LocalApp(state, managed_workspace_root=self.home / 'work')
                try:
                    self.assertEqual(str(self.cmd), app.shell_snapshot()['runtime']['entry'])
                    self.assertFalse((state / 'claude-shell.json').exists())
                    self.calls.clear()
                    verified = app.check_shell({'choice': 'default', 'checkOnly': True})
                    self.assertEqual(str(self.root), verified['checkedRuntime']['configRoot'])
                    self.assertNotIn((self.cmd, 'status'), self.calls)
                    app.reconnect()
                    self.assertEqual(1, self.calls.count((self.cmd, 'status')))
                finally:
                    app.close()
            app = LocalApp(state, managed_workspace_root=self.home / 'work')
            try:
                result = app.check_shell({'choice': 'default', 'executable': str(self.ps)})
                self.assertEqual(str(self.ps), result['runtime']['entry'])
                self.assertFalse(app._npm_profile_hint)
            finally:
                app.close()
            self.calls.clear()
            app = LocalApp(state, managed_workspace_root=self.home / 'work')
            try:
                self.assertEqual(str(self.ps), app.shell_snapshot()['runtime']['entry'])
                self.assertEqual([(self.ps, k) for k in ('--version', '--help')], self.calls)
            finally:
                app.close()

    def test_no_authentication_fallback_or_profile_discovery_from_untrusted_status(self):
        self.status['configDirectory'] = str(self.home / 'other-account')
        with self.assertRaises(LaunchDiagnosticError) as caught:
            self.select()
        self.assertEqual('config_root', caught.exception.diagnostic['category'])
        self.assertNotIn('other-account', str(caught.exception))
        for status in (subprocess.TimeoutExpired('private', 4), 'private malformed',
                       {'loggedIn': False, 'configDirectory': str(self.root)}, {'loggedIn': True}):
            self.status = status
            command, _ = self.select()
            self.assertEqual([str(self.cmd), '-AxNpmCmd'], command[-2:])
            self.assertFalse(self.hint)
        self.assertTrue(all(entry == self.cmd for entry, _ in self.calls))
        self.status = CancelledError()
        with self.assertRaises(CancelledError):
            self.select()

    def test_older_unsupported_cli_and_absent_profile_never_run_status(self):
        self.version = '2.1.250 (Claude Code)'
        self.select()
        self.version = '2.1.348 (Claude Code)'
        self.help = HELP.splitlines()[0]
        self.select()
        self.help = HELP
        self.root.rmdir()
        self.select()
        self.assertEqual([(self.cmd, k) for k in ('--version', '--help')] * 3, self.calls)
        self.assertFalse(self.root.exists())

    def test_changed_file_not_executed_after_candidate_failure_or_replacement(self):
        def changed(args, **kwargs):
            self.ps.write_text('other wrapper')
            raise OSError('failed')
        with patch('local_app.bridge.run_owned', side_effect=changed) as probe:
            with self.assertRaises(LaunchDiagnosticError):
                probe_discovered_cli(resolve_cli())
            self.assertEqual(1, probe.call_count)
        self.install('native')
        def changed_cmd(args, **kwargs):
            self.cmd.write_text('other wrapper')
            return self.probe(args, **kwargs)
        with patch('local_app.bridge.run_owned', side_effect=changed_cmd) as probe:
            with self.assertRaises(LaunchDiagnosticError):
                probe_discovered_cli(resolve_cli())
            self.assertEqual(1, probe.call_count)

    def test_failed_cmd_execution_can_still_use_original_stock_ps1(self):
        with patch('local_app.bridge.probe_cli', side_effect=[OSError('blocked'), {}]) as call:
            command, _ = probe_discovered_cli(resolve_cli())
            self.assertEqual([str(self.cmd), str(self.ps)], [runtime_context(c.args[0])['entry'] for c in call.call_args_list])
            self.assertNotIn('-AxNpmCmd', command)
            self.assertEqual(str(self.ps), command[-1])

    def test_actual_windows_shim_with_local_offline_cli(self):
        # Use python as node.exe and a tiny local script as cli.js. Neither a
        # real Node installation nor a real Claude CLI is invoked.
        if not Path(sys.base_prefix, 'python.exe').is_file():
            self.skipTest('a regular Windows Python installation is needed')
        self.install('node')
        shutil.copyfile(Path(sys.base_prefix, 'python.exe'), self.ps.parent / 'node.exe')
        cli = self.ps.parent / 'node_modules/@anthropic-ai/claude-code/cli.js'
        cli.parent.mkdir(parents=True)
        cli.write_text(
            'import json,os,sys\n'
            'guard=os.getenv("NoDefaultCurrentDirectoryInExePath")\n'
            'if sys.argv[1:] == ["--child-env"]: print(json.dumps([guard,os.getenv("CLAUDE_CONFIG_DIR")]))\n'
            'elif guard != "1": sys.exit(43)\n'
            'elif sys.argv[1:] == ["--version"]: print("2.1.348 (Claude Code)")\n'
            'elif sys.argv[1:] == ["--help"]: print(' + repr(HELP) + ')\n'
            'elif sys.argv[1:] == ["auth","status"]: print(json.dumps({"loggedIn":True,'
            '"configDirectory":os.path.join(os.environ["USERPROFILE"],".claude")}))\n'
            'else: sys.exit(42)\n', encoding='utf-8')
        with patch.dict(os.environ, PYTHONHOME=sys.base_prefix, PYTHONNOUSERSITE='1',
                        PATH=sys.base_prefix + os.pathsep + os.environ['PATH']):
            os.environ.pop('NoDefaultCurrentDirectoryInExePath', None)
            cmd, _ = probe_discovered_cli(resolve_cli())
            self.assertEqual([str(self.cmd), '-AxNpmCmd', '-AxConfigDir', str(self.root)], cmd[-4:])
            for command, expected in ((cmd, ['1', str(self.root)]), (resolve_cli(str(self.cmd)), [None, None])):
                output = run_owned([*command, '--child-env'], cwd=self.home, capture_output=True,
                                   encoding='utf-8', timeout=12, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(expected, json.loads(output.stdout))
                self.assertNotIn('NoDefaultCurrentDirectoryInExePath', os.environ)
