"""Private desktop protocol and window identity; no real UI or Claude."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from local_app.native_window import DesktopHost, DesktopError, desktop_environment
from local_app.attention import DEFAULT_REQUEST_SUMMARY, AttentionNotifier, WindowBinding, WindowsAttention
from local_app.ui_health import UiHealthLog


class DesktopEnvironmentTests(unittest.TestCase):
    def test_profile_override_removes_case_aliases_without_mutating_source(self):
        source = {'Path': 'unchanged', 'WEBVIEW2_USER_DATA_FOLDER': 'first',
                  'WebView2_User_Data_Folder': 'second',
                  'WEBVIEW2_BROWSER_EXECUTABLE_FOLDER': 'runtime',
                  'AX_WORKSPACE_INPUT_COMPATIBILITY': '0'}
        before = dict(source)
        child = desktop_environment('app-owned-profile', source)
        self.assertEqual(source, before)
        self.assertEqual(child, {'Path': 'unchanged',
                                'WEBVIEW2_USER_DATA_FOLDER': 'app-owned-profile',
                                'WEBVIEW2_BROWSER_EXECUTABLE_FOLDER': 'runtime',
                                'AX_WORKSPACE_INPUT_COMPATIBILITY': '0'})
        child['Path'] = 'child-only'
        self.assertEqual(source['Path'], 'unchanged')

FAKE = r'''
import json, os, sys
config = json.loads(sys.stdin.readline())
with open(sys.argv[2] + '.config', 'w', encoding='utf-8') as record:
 record.write(json.dumps(config))
mode = sys.argv[1]
if mode == 'missing':
 print(json.dumps({'type':'error','code':46}), flush=True); sys.exit(46)
if mode == 'controller_failed':
 print(json.dumps({'type':'error','code':47,'hresult':-2147019873,'stage':'controller_creation',
                   'runtime':'156.0.4314.58','message':'PRIVATE PATH','url':config['url']}), flush=True); sys.exit(47)
ready={'type':'ready','pid':os.getpid() + (1 if mode=='wrong' else 0),'hwnd':123,'runtime':'fixture',
       'notificationCards':mode!='unsupported'}
if mode != 'legacy_input':
 ready['hostInputProcessing']=('true' if mode=='string_input' else config.get('hostInputProcessing',False))
 ready['inputRoutingFallback']=None
if mode != 'legacy_profile':
 ready['userDataFolderVerified']=True
if mode == 'input_override':
 ready.update(json.loads(sys.argv[3]))
print(json.dumps(ready), flush=True)
if mode == 'failure_after_ready':
 print(json.dumps({'type':'process_failed'}), flush=True)
for line in sys.stdin:
 request=json.loads(line)
 with open(sys.argv[2], 'a', encoding='utf-8') as record:
  record.write(json.dumps(request)+'\n')
 if request['command']=='close': break
 if request['command']=='fixture_event':
  print(json.dumps({'type':request['eventType'],'notificationId':request['notificationId']}), flush=True)
 reply={'type':'ack','id':request['id'],'ok':True}
 if request['command']=='theme':
  if mode=='theme_reject': reply['ok']=False
  if mode!='theme_missing': reply['theme']=request['theme']
 if request['command']=='confirm_shutdown':
  if mode=='exit_on_confirm': sys.exit(0)
  if mode!='confirm_missing':
   reply['confirmationShown']='true' if mode=='confirm_string' else mode!='confirm_reject'
 if request['command']=='shutdown_after_confirmation':
  if mode!='confirm_missing':
   reply['shutdownRequested']='true' if mode=='confirm_string' else mode!='confirm_reject'
 if request['command']=='notify':
  if mode=='exit_on_notify': sys.exit(0)
  if mode in ('open_first', 'dismiss_first'):
   print(json.dumps({'type':'notification_opened' if mode=='open_first' else 'notification_dismissed',
                     'notificationId':request['notificationId']}), flush=True)
  if mode=='reject': reply['ok']=False
  reply['notificationAccepted']=mode not in ('suppressed','busy','reject','unavailable')
  reply['notificationReason']=mode
 print(json.dumps(reply), flush=True)
'''


@unittest.skipUnless(os.name == 'nt', 'Windows desktop process controller')
class NativeWindowTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {'AX_WORKSPACE_INPUT_COMPATIBILITY': '0'})
        environment.start(); self.addCleanup(environment.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.binary = self.root / 'Workspace.Desktop.exe'
        self.binary.write_bytes(b'fixture')
        self.mode, self.processes, self.launches = 'ok', [], []
        self.input_reply = None
        self.requests = self.root / 'requests.jsonl'
        self.url = 'http://127.0.0.1:54321/#token=' + 'x'*43
        def popen(command, **kwargs):
            self.launches.append((command, kwargs))
            process = subprocess.Popen([sys.executable, '-u', '-c', FAKE, self.mode, str(self.requests),
                                        json.dumps(self.input_reply)], **kwargs)
            self.processes.append(process)
            return process
        self.notifier = Mock()
        self.notifier.bind_owned.return_value = True
        self.host = DesktopHost(self.notifier, self.url, self.root, popen=popen)
        self.addCleanup(self.host.close)
        patcher = patch('local_app.native_window.desktop_executable', return_value=self.binary)
        patcher.start(); self.addCleanup(patcher.stop)

    def input_route_host(self, value, *, mode='ok', reply=None, choice=None):
        self.mode, self.input_reply = mode, reply
        with patch.dict(os.environ):
            if value is None:
                os.environ.pop('AX_WORKSPACE_INPUT_COMPATIBILITY', None)
            else:
                os.environ['AX_WORKSPACE_INPUT_COMPATIBILITY'] = value
            host = DesktopHost(self.notifier, self.url, self.root, popen=self.host.popen,
                               host_input_processing=choice)
        self.addCleanup(host.close)
        return host

    def test_default_input_route_and_legacy_host_remain_usable(self):
        self.mode = 'legacy_input'
        self.assertEqual('default', self.host.open()['inputRouting'])
        config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
        self.assertIs(config['hostInputProcessing'], False)
        self.assertNotIn('allowInputRoutingFallback', config)

    def test_app_default_route_is_explicit_and_not_gated_by_environment_metadata(self):
        from local_app.input_compatibility import InputCompatibility
        from tests.test_workspace_input_compatibility import ENVIRONMENT
        choice = InputCompatibility(self.root, environment={})
        self.assertTrue(choice.startup_enabled)
        for environment in (ENVIRONMENT, {}, {**ENVIRONMENT, 'ubr': 6333},
                            {**ENVIRONMENT, 'productName': 'Windows 11 Enterprise',
                             'runtimeVersion': '159.0.0.1'},
                            {**ENVIRONMENT, 'processArchitecture': 'arm64'}):
            with self.subTest(environment=environment):
                host = self.input_route_host(None, choice=choice.startup_enabled, mode='input_override', reply={
                    'runtime': environment.get('runtimeVersion'), 'inputEnvironment': environment})
                try:
                    self.assertEqual('host', host.open()['inputRouting'])
                    config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
                    self.assertIs(config['hostInputProcessing'], True)
                    self.assertNotIn('autoInputCompatibility', config)
                    self.assertIs(host.input_compatibility_state()['applied'], True)
                finally:
                    host.close()

    def test_owned_profile_is_sent_only_to_child_without_changing_parent(self):
        with patch.dict(os.environ, {'WEBVIEW2_USER_DATA_FOLDER': str(self.root / 'other-profile'),
                                    'WEBVIEW2_BROWSER_EXECUTABLE_FOLDER': 'unchanged-runtime',
                                    'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS': '--existing-test-setting'}):
            before = dict(os.environ)
            result = self.host.open()
            self.assertEqual(before, dict(os.environ))
        environment = self.launches[0][1]['env']
        self.assertEqual(self.host.profile, environment['WEBVIEW2_USER_DATA_FOLDER'])
        self.assertEqual('unchanged-runtime', environment['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'])
        self.assertEqual('--existing-test-setting', environment['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'])
        config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
        self.assertEqual(config['profile'], environment['WEBVIEW2_USER_DATA_FOLDER'])
        self.assertIs(result['userDataFolderVerified'], True)
        self.assertNotIn(self.host.profile, json.dumps(result))
        self.assertNotIn(self.url, json.dumps(result))

    def test_legacy_profile_evidence_is_unknown_and_not_claimed_as_verified(self):
        self.mode = 'legacy_profile'
        result = self.host.open()
        self.assertIsNone(result['userDataFolderVerified'])
        self.assertEqual('opened', result['action'])

    def test_unverified_or_malformed_profile_reply_is_rejected_before_binding(self):
        for value in (False, None, 0, 1, 'true', 'false', {}, []):
            with self.subTest(value=value):
                host = self.input_route_host(None, mode='input_override',
                                             reply={'userDataFolderVerified': value})
                try:
                    with self.assertRaises(DesktopError):
                        host.open()
                    self.assertIsNone(host.process)
                    self.assertIsNotNone(self.processes[-1].poll())
                finally:
                    host.close()
        self.notifier.bind_owned.assert_not_called()

    def test_unset_input_mode_retains_default_route_without_fallback(self):
        host = self.input_route_host(None)
        self.assertEqual('default', host.open()['inputRouting'])
        config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
        self.assertIs(config['hostInputProcessing'], False)
        self.assertNotIn('allowInputRoutingFallback', config)
        self.assertEqual('0', os.environ['AX_WORKSPACE_INPUT_COMPATIBILITY'])

    def test_input_trial_opt_in_is_forwarded_and_confirmed_by_host(self):
        with patch.dict(os.environ, {'AX_WORKSPACE_INPUT_COMPATIBILITY': '1'}):
            trial = DesktopHost(self.notifier, self.url, self.root, popen=self.host.popen)
        self.addCleanup(trial.close)
        self.assertEqual('host', trial.open()['inputRouting'])
        config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
        self.assertIs(config['hostInputProcessing'], True)
        self.assertNotIn('allowInputRoutingFallback', config)

    def test_default_mode_accepts_confirmed_false_and_reuses_owned_host(self):
        host = self.input_route_host(None, mode='input_override', reply={
            'hostInputProcessing': False})
        self.assertEqual('default', host.open()['inputRouting'])
        self.assertEqual(1, len(self.launches))
        self.assertEqual('default', host.open()['inputRouting'])
        self.assertEqual(1, len(self.launches))

    def test_default_mode_rejects_malformed_or_unrequested_routing(self):
        invalid = [
            {'hostInputProcessing': True},
            {'hostInputProcessing': False, 'inputRoutingFallback': 'unknown'},
            {'hostInputProcessing': False, 'inputRoutingFallback': False},
            {'hostInputProcessing': True, 'inputRoutingFallback': 'runtime_api_unavailable'},
            {'hostInputProcessing': 'true'}, {'hostInputProcessing': 'false'},
            {'hostInputProcessing': 1}, {'hostInputProcessing': 0},
            {'hostInputProcessing': None},
        ]
        for reply in invalid:
            with self.subTest(reply=reply):
                host = self.input_route_host(None, mode='input_override', reply=reply)
                try:
                    with self.assertRaises(DesktopError):
                        host.open()
                    self.assertIsNone(host.process)
                    self.assertIsNotNone(self.processes[-1].poll())
                finally:
                    host.close()
        self.notifier.bind_owned.assert_not_called()

    def test_default_and_non_opt_in_modes_accept_old_hosts(self):
        for value in (None, '0', '', 'true', '1 '):
            with self.subTest(value=value):
                host = self.input_route_host(value, mode='legacy_input')
                try:
                    self.assertEqual('default', host.open()['inputRouting'])
                    config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
                    self.assertIs(config['hostInputProcessing'], False)
                    self.assertNotIn('allowInputRoutingFallback', config)
                finally:
                    host.close()

    def test_explicit_modes_reject_fallback_and_wrong_applied_routes(self):
        for value, reply in (
            ('1', {'hostInputProcessing': False, 'inputRoutingFallback': 'runtime_api_unavailable'}),
            ('0', {'hostInputProcessing': False, 'inputRoutingFallback': 'runtime_api_unavailable'}),
            ('0', {'hostInputProcessing': True}),
            ('1', {'hostInputProcessing': True, 'inputRoutingFallback': 'unknown'}),
        ):
            with self.subTest(value=value, reply=reply):
                host = self.input_route_host(value, mode='input_override', reply=reply)
                try:
                    with self.assertRaises(DesktopError):
                        host.open()
                    self.assertIsNone(host.process)
                    self.assertIsNotNone(self.processes[-1].poll())
                finally:
                    host.close()

    def test_default_mode_does_not_retry_or_hide_controller_creation_failure(self):
        host = self.input_route_host(None, mode='controller_failed')
        with self.assertRaises(DesktopError) as raised:
            host.open()
        self.assertEqual('controller_creation', raised.exception.diagnostic['stage'])
        self.assertEqual(1, len(self.launches))
        self.assertIsNone(host.process)
        self.assertIsNotNone(self.processes[-1].poll())

    def test_unconfirmed_input_trial_is_not_reported_as_applied(self):
        for mode in ('legacy_input', 'string_input'):
            with self.subTest(mode=mode):
                self.mode = mode
                with patch.dict(os.environ, {'AX_WORKSPACE_INPUT_COMPATIBILITY': '1'}):
                    trial = DesktopHost(self.notifier, self.url, self.root, popen=self.host.popen)
                try:
                    with self.assertRaises(DesktopError):
                        trial.open()
                    self.assertIsNone(trial.process)
                    self.assertIsNotNone(self.processes[-1].poll())
                finally:
                    trial.close()

    def test_input_trial_requires_exact_explicit_opt_in(self):
        for value in ('0', '', 'true', 'TRUE', '1 ', 'yes'):
            with self.subTest(value=value), patch.dict(os.environ, {'AX_WORKSPACE_INPUT_COMPATIBILITY': value}):
                trial = DesktopHost(self.notifier, self.url, self.root)
                self.assertFalse(trial.host_input_processing)
                trial.close()

    def test_default_mode_also_rejects_malformed_applied_mode(self):
        self.mode = 'string_input'
        with self.assertRaises(DesktopError):
            self.host.open()
        self.assertIsNone(self.host.process)
        self.assertIsNotNone(self.processes[-1].poll())

    def test_one_owned_process_private_url_repeated_activation_and_clean_exit(self):
        self.assertEqual('opened', self.host.open()['action'])
        for _ in range(4):
            self.assertEqual('activated', self.host.open()['action'])
        self.assertEqual(1, len(self.launches))
        self.assertEqual([str(self.binary)], self.launches[0][0])
        self.assertNotIn(self.url, repr(self.launches))
        self.notifier.bind_owned.assert_called_once_with(123, self.processes[0].pid, apply_theme=False)
        self.host.close()
        self.assertEqual(0, self.processes[0].poll())
        with self.assertRaises(DesktopError): self.host.open()

    def test_diagnostics_correlate_existing_host_without_breaking_pipe(self):
        events = []
        self.host.on_event = events.append
        self.host.open()
        self.host.open()
        self.wait_for(lambda: any(row['type'] == 'activated' for row in events))
        ready = next(row for row in events if row['type'] == 'ready')
        activated = next(row for row in events if row['type'] == 'activated')
        self.assertEqual(ready['pid'], activated['pid'])
        self.assertEqual(123, activated['hwnd'])
        self.assertNotIn(self.url, json.dumps(events))
        self.host.on_event = failed_callback = Mock(side_effect=OSError('diagnostics unavailable'))
        self.assertEqual('activated', self.host.open()['action'])
        self.wait_for(lambda: failed_callback.called)
        self.assertEqual(1, len(self.launches))

    def test_appearance_is_sent_in_initial_config_and_never_starts_a_missing_host(self):
        self.assertFalse(self.host.set_appearance('dark'))
        self.assertEqual([], self.launches)
        self.host.open()
        config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
        self.assertEqual('dark', config['theme'])
        self.assertFalse(self.requests.exists())
        self.host.close()
        self.assertFalse(self.host.set_appearance('system'))
        self.assertEqual(1, len(self.launches))

    def test_appearance_change_uses_fixed_private_command_without_activation(self):
        self.host.open()
        for theme in ('dark', 'system', 'light'):
            self.assertTrue(self.host.set_appearance(theme))
        self.assertEqual(['theme'] * 3, [row['command'] for row in self.request_log()])
        self.assertEqual(['dark', 'system', 'light'], [row['theme'] for row in self.request_log()])
        self.assertTrue(all(set(row) == {'command', 'theme', 'id'} for row in self.request_log()))
        self.assertEqual(1, len(self.launches))

    def test_invalid_appearance_is_rejected_before_ipc_or_launch(self):
        for theme in (None, {}, [], True, 'Dark', 'dark;close', 'system\n'):
            with self.subTest(theme=theme), self.assertRaises(ValueError):
                self.host.set_appearance(theme)
            with self.subTest(constructor=theme), self.assertRaises(ValueError):
                DesktopHost(self.notifier, self.url, self.root, appearance=theme)
        self.assertEqual('light', self.host.appearance)
        self.assertEqual([], self.launches)

    def test_appearance_failure_retains_preference_for_next_host_without_duplicate(self):
        for mode in ('theme_reject', 'theme_missing'):
            with self.subTest(mode=mode):
                self.mode = mode
                self.host.open()
                self.assertFalse(self.host.set_appearance('dark'))
                self.assertEqual('dark', self.host.appearance)
                self.assertIsNone(self.host.process.poll())
                with self.host.lock:
                    self.host._dispose()
        self.assertEqual(2, len(self.launches))

    def test_blocked_diagnostic_storage_does_not_delay_ack_notifications_or_close(self):
        entered, release = threading.Event(), threading.Event()
        replace = os.replace
        def blocked_replace(*args):
            entered.set()
            release.wait(10)
            return replace(*args)
        self.host.on_event = UiHealthLog(self.root, '0.21.1').native
        try:
            with patch('local_app.ui_health.os.replace', side_effect=blocked_replace):
                self.assertEqual('opened', self.host.open()['action'])
                self.assertTrue(entered.wait(2))
                self.assertEqual('activated', self.host.open()['action'])
                clicked = threading.Event()
                self.assertTrue(self.notify(on_click=clicked.set))
                self.emit('notification_opened')
                self.assertTrue(clicked.wait(2))
                before_close = time.monotonic()
                self.host.close()
                self.assertLess(time.monotonic() - before_close, 2)
                self.assertFalse(release.is_set())
                self.assertIsNotNone(self.processes[0].poll())
                self.assertFalse(self.host.notification_available)
        finally:
            release.set()
            if self.host._diagnostic_worker is not None:
                self.host._diagnostic_worker.join(2)
        self.assertFalse(self.host._diagnostic_worker.is_alive())

    def test_persistent_startup_choice_requires_boolean_and_process_override_wins(self):
        for value in (1, 0, 'true', 'false', [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                DesktopHost(self.notifier, self.url, self.root, host_input_processing=value)
        for override, preferred, expected in ((None, True, True), (None, False, False),
                                               ('1', False, True), ('0', True, False)):
            with self.subTest(override=override, preferred=preferred), patch.dict(os.environ):
                if override is None:
                    os.environ.pop('AX_WORKSPACE_INPUT_COMPATIBILITY', None)
                else:
                    os.environ['AX_WORKSPACE_INPUT_COMPATIBILITY'] = override
                host = DesktopHost(self.notifier, self.url, self.root,
                                   host_input_processing=preferred, popen=self.host.popen)
            try:
                self.assertIs(expected, host.host_input_processing)
                self.assertIsNone(host.input_compatibility_state()['applied'])
                host.open()
                self.assertIs(expected, host.input_compatibility_state()['applied'])
                config = json.loads(Path(str(self.requests) + '.config').read_text('utf-8'))
                self.assertIs(expected, config['hostInputProcessing'])
            finally:
                host.close()

    def test_new_input_environment_uses_loaded_runtime_and_never_raw_unknown_fields(self):
        environment = {'productName': 'Windows 10 Enterprise LTSC 2021', 'editionId': 'EnterpriseS',
                       'displayVersion': '21H2', 'buildNumber': '19044', 'ubr': 6332,
                       'process64Bit': True, 'processArchitecture': 'x64', 'osArchitecture': 'x64',
                       'sdkAssemblyVersion': '1.0.4258.31', 'sdkFileVersion': '1.0.4258.31',
                       'runtimeVersion': '158.0.4370.45', 'privatePath': 'PRIVATE'}
        host = self.input_route_host(None, mode='input_override', reply={
            'runtime': '158.0.4370.45', 'inputEnvironment': environment})
        host.open()
        state = host.input_compatibility_state()
        self.assertIs(state['ready'], True)
        self.assertIs(state['applied'], False)
        self.assertIs(state['profileVerified'], True)
        self.assertEqual('158.0.4370.45', state['environment']['runtimeVersion'])
        self.assertNotIn('PRIVATE', json.dumps(state))
        self.assertNotIn(host.profile, json.dumps(state))
        self.assertNotIn(self.url, json.dumps(state))
        state['environment']['runtimeVersion'] = 'modified'
        self.assertEqual('158.0.4370.45', host.input_compatibility_state()['environment']['runtimeVersion'])
        host.close()
        self.assertIs(host.input_compatibility_state()['ready'], False)
        self.assertIsNone(host.input_compatibility_state()['applied'])
        mismatched = self.input_route_host(None, mode='input_override', reply={
            'runtime': '159.0.0.1', 'inputEnvironment': environment})
        mismatched.open()
        self.assertIsNone(mismatched.input_compatibility_state()['environment']['runtimeVersion'])

    def test_legacy_or_exited_host_cannot_claim_current_applied_evidence(self):
        host = self.input_route_host(None, mode='legacy_input')
        host.open()
        self.assertTrue(host.input_compatibility_state()['ready'])
        self.assertIsNone(host.input_compatibility_state()['applied'])
        process = host.process
        process.terminate(); process.wait(timeout=5)
        state = host.input_compatibility_state()
        self.assertFalse(state['ready'])
        self.assertIsNone(state['applied'])
        self.assertEqual({}, state['environment'])

    def test_window_failures_retire_input_evidence_until_full_app_restart(self):
        from local_app.input_compatibility import InputCompatibility
        for failure in ('process_failed', 'navigation_failed', 'error'):
            with self.subTest(failure=failure):
                host = self.input_route_host(None)
                host.open()
                self.assertIs(host.input_compatibility_state()['applied'], False)
                with host.lock:
                    host._command('fixture_event', eventType=failure, notificationId='fixture')
                state = host.input_compatibility_state()
                self.assertFalse(state['ready'])
                self.assertIsNone(state['applied'])
                self.assertIsNone(state['profileVerified'])
                self.assertEqual({}, state['environment'])
                saved = self.root / 'input-compatibility.json'
                saved.write_text('{"enabled":true}', encoding='utf-8')
                preference = InputCompatibility(self.root, environment={})
                self.assertFalse(preference.snapshot(state)['canEnable'])
                self.assertIsNone(preference.snapshot(state)['applied'])
                self.assertFalse(preference.configure({'enabled': False}, state)['enabled'])
                # Successful page recovery/activation is not a new controller
                # applied/profile acknowledgement and cannot restore admission.
                with host.lock:
                    host._command('fixture_event', eventType='loaded', notificationId='fixture')
                self.assertEqual('activated', host.open()['action'])
                self.assertFalse(host.input_compatibility_state()['ready'])
                # Even reopening an owned child keeps the app-launch latch.
                with host.lock:
                    host._dispose()
                self.assertEqual('opened', host.open()['action'])
                self.assertFalse(host.input_compatibility_state()['ready'])
                host.close()
                restarted = self.input_route_host(None)
                restarted.open()
                self.assertIs(restarted.input_compatibility_state()['applied'], False)
                restarted.close()

    def test_failure_immediately_after_ready_cannot_publish_late_input_evidence(self):
        host = self.input_route_host(None, mode='failure_after_ready')
        host.open()
        self.wait_for(lambda: host._input_evidence_invalidated)
        self.assertFalse(host.input_compatibility_state()['ready'])
        self.assertIsNone(host.input_compatibility_state()['applied'])

    def test_retired_process_failure_cannot_invalidate_current_host_input_evidence(self):
        self.host.open()
        old = Mock()
        old.stdout.readline.side_effect = [json.dumps({'type': 'process_failed'}) + '\n', '']
        self.host._read(old, queue.Queue(maxsize=4))
        self.assertFalse(self.host._input_evidence_invalidated)
        self.assertTrue(self.host.input_compatibility_state()['ready'])
        self.assertIs(self.host.input_compatibility_state()['applied'], False)

    def test_slow_diagnostics_use_one_bounded_worker_and_drop_pending_on_close(self):
        entered, release = threading.Event(), threading.Event()
        delivered = []
        def blocked_callback(row):
            delivered.append(row)
            entered.set()
            release.wait(10)
        self.host.on_event = blocked_callback
        try:
            self.host.open()
            self.assertTrue(entered.wait(2))
            worker = self.host._diagnostic_worker
            for _ in range(1000):
                self.host._diagnostic(self.host.process, {'type': 'loaded'})
            self.assertIs(worker, self.host._diagnostic_worker)
            self.assertEqual(64, len(self.host._diagnostic_rows))
            self.assertEqual(1, len(delivered))
            self.assertEqual('activated', self.host.open()['action'])
            self.host.close()
            self.assertEqual(0, len(self.host._diagnostic_rows))
        finally:
            release.set()
            if self.host._diagnostic_worker is not None:
                self.host._diagnostic_worker.join(2)
        self.assertFalse(self.host._diagnostic_worker.is_alive())
        self.assertEqual(1, len(delivered))

    def test_missing_runtime_reports_ws46_and_does_not_open_a_browser(self):
        self.mode = 'missing'
        with self.assertRaises(DesktopError) as caught: self.host.open()
        self.assertEqual(46, caught.exception.code)
        self.assertIsNone(self.host.process)
        self.notifier.bind_owned.assert_not_called()
        self.assertEqual(1, len(self.launches))

    def test_controller_failure_keeps_diagnostics_without_exposing_exception_or_launching_browser(self):
        self.mode = 'controller_failed'
        log = UiHealthLog(self.root, '0.23.40')
        self.host.on_event = log.native
        with self.assertRaises(DesktopError) as caught:
            self.host.open()
        self.assertEqual(47, caught.exception.code)
        self.assertEqual('0x8007139F', caught.exception.diagnostic['hresultHex'])
        self.assertIn('DPI', str(caught.exception))
        self.assertNotIn('PRIVATE', str(caught.exception))
        self.wait_for(lambda: any(row.get('hresult') == -2147019873 for row in log.rows))
        # Memory is appended before the asynchronous atomic disk write.
        with log.lock:
            restarted = UiHealthLog(self.root, '0.23.40')
        failure = next(row for row in restarted.rows if row.get('hresult') == -2147019873)
        self.assertEqual('controller_creation', failure['stage'])
        self.assertNotIn(self.url, log.path.read_text())
        self.assertNotIn('PRIVATE', log.path.read_text())
        self.assertIsNone(self.host.process)
        self.assertEqual(1, len(self.launches))
        self.notifier.bind_owned.assert_not_called()

    def test_wrong_pid_or_unverified_hwnd_is_rejected_and_child_cleaned_up(self):
        self.mode = 'wrong'
        with self.assertRaises(DesktopError): self.host.open()
        self.assertIsNotNone(self.processes[-1].poll())
        self.notifier.bind_owned.assert_not_called()
        self.mode = 'ok'; self.notifier.bind_owned.return_value = False
        with self.assertRaises(DesktopError): self.host.open()
        self.assertIsNotNone(self.processes[-1].poll())

    def test_unresponsive_live_host_does_not_create_another_window(self):
        self.host.open()
        with patch.object(self.host, '_command', side_effect=OSError('fixture')):
            with self.assertRaises(DesktopError): self.host.open()
        self.assertEqual(1, len(self.launches))

    def test_crashed_host_can_be_reopened_without_a_new_ai_request(self):
        self.host.open()
        self.processes[0].terminate(); self.processes[0].wait(5)
        self.assertEqual('opened', self.host.open()['action'])
        self.assertEqual(2, len(self.launches))
        self.assertNotEqual(self.processes[0].pid, self.processes[1].pid)

    def test_missing_payload_never_launches_an_alternative_app(self):
        self.binary.unlink()
        with self.assertRaises(DesktopError): self.host.open()
        self.assertEqual([], self.launches)

    def test_shutdown_confirmation_ack_only_means_displayed_and_keeps_host_usable(self):
        close_requested = Mock()
        self.host.on_close = close_requested
        self.host.open()
        with self.host.lock:
            self.host._command('hide')
        self.assertTrue(self.host.confirm_shutdown('a' * 32))
        self.assertEqual({'command': 'confirm_shutdown', 'confirmationId': 'a' * 32, 'id': 2},
                         self.request_log()[-1])
        self.assertIsNone(self.processes[0].poll())
        close_requested.assert_not_called()
        self.assertEqual('activated', self.host.open()['action'])
        self.assertEqual(1, len(self.launches))
        self.assertNotIn('close', [row['command'] for row in self.request_log()])

    def test_shutdown_confirmation_rejects_invalid_ids_before_ipc(self):
        self.host.open()
        for invalid in (None, False, 1, 'a' * 31, 'a' * 33, 'A' * 32, 'a' * 32 + '\n',
                        "');globalThis.close();//"):
            with self.subTest(invalid=invalid):
                self.assertFalse(self.host.confirm_shutdown(invalid))
        self.assertFalse(self.requests.exists())
        self.assertIsNone(self.processes[0].poll())

    def test_shutdown_confirmation_unavailable_never_launches_or_reopens_host(self):
        self.assertFalse(self.host.confirm_shutdown('b' * 32))
        self.assertEqual([], self.launches)
        self.host.open()
        self.host.close()
        self.assertFalse(self.host.confirm_shutdown('b' * 32))
        self.assertEqual(1, len(self.launches))

    def test_shutdown_confirmation_requires_explicit_boolean_display_ack(self):
        for mode in ('confirm_reject', 'confirm_missing', 'confirm_string'):
            with self.subTest(mode=mode):
                self.mode = mode
                self.host.open()
                self.assertFalse(self.host.confirm_shutdown('c' * 32))
                self.assertIsNone(self.processes[-1].poll())
                self.assertEqual('activated', self.host.open()['action'])
                with self.host.lock:
                    self.host._dispose()

    def test_shutdown_confirmation_lost_ack_does_not_approve_close_or_duplicate_host(self):
        self.host.open()
        for error in (queue.Empty(), OSError('fixture')):
            with self.subTest(error=type(error).__name__):
                with patch.object(self.host, '_command', side_effect=error):
                    self.assertFalse(self.host.confirm_shutdown('d' * 32))
        self.assertIsNone(self.processes[0].poll())
        self.assertEqual(1, len(self.launches))
        self.assertEqual('activated', self.host.open()['action'])

    def test_shutdown_confirmation_pipe_exit_is_failure_without_relaunch(self):
        self.mode = 'exit_on_confirm'
        self.host.open()
        self.assertFalse(self.host.confirm_shutdown('e' * 32))
        self.processes[0].wait(2)
        self.assertFalse(self.host.confirm_shutdown('e' * 32))
        self.assertEqual(1, len(self.launches))

    def test_native_consent_delivery_is_only_an_explicit_ack_not_process_exit(self):
        self.host.open()
        self.assertTrue(self.host.shutdown_after_confirmation('a' * 32))
        self.assertEqual('shutdown_after_confirmation', self.request_log()[-1]['command'])
        self.assertIsNone(self.processes[0].poll())
        self.assertNotIn('close', [row['command'] for row in self.request_log()])

    def test_native_consent_rejects_bad_ack_and_invalid_nonce(self):
        self.host.open()
        for invalid in ('', 'A' * 32, 'a' * 33, None):
            self.assertFalse(self.host.shutdown_after_confirmation(invalid))
        self.assertFalse(self.requests.exists())
        for reply in ({}, {'shutdownRequested': 'true'}, {'shutdownRequested': False}):
            with patch.object(self.host, '_command', return_value=reply):
                self.assertFalse(self.host.shutdown_after_confirmation('b' * 32))

    def test_native_consent_times_out_before_blocked_command_lock_and_does_not_queue_retries(self):
        self.host.open()
        with self.host.lock:
            started = time.monotonic()
            self.assertFalse(self.host.shutdown_after_confirmation('c' * 32, timeout=.03))
            self.assertLess(time.monotonic() - started, .5)
            worker = self.host._shutdown_delivery
            self.assertTrue(worker.is_alive())
            self.assertFalse(self.host.shutdown_after_confirmation('d' * 32, timeout=.03))
            self.assertIs(worker, self.host._shutdown_delivery)
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.requests.exists(), 'cancelled delivery must not later send a stale request')

    def notify(self, **kwargs):
        values = {'title': '검증 업무', 'message': '작업이 완료됐어요.', 'kind': 'completed',
                  'notification_id': 'a' * 64, 'on_click': Mock()}
        values.update(kwargs)
        return self.host.notify(**values)

    def request_log(self):
        return [json.loads(line) for line in self.requests.read_text(encoding='utf-8').splitlines()]

    def emit(self, kind, key='a' * 64):
        with self.host.lock:
            return self.host._command('fixture_event', eventType=kind, notificationId=key)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 2
        while not predicate() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(predicate())

    def test_card_unavailable_never_starts_a_host_or_opens_a_window(self):
        self.assertFalse(self.host.notification_available)
        self.assertIsNone(self.notify())
        self.assertEqual([], self.launches)
        self.mode = 'unsupported'
        self.host.open()
        self.assertFalse(self.host.notification_available)
        self.assertIsNone(self.notify())
        self.assertEqual([], self.request_log() if self.requests.exists() else [])
        self.host.close()
        self.assertIsNone(self.notify())
        self.assertEqual(1, len(self.launches))

    def test_card_payload_is_bounded_sanitized_and_contains_no_launch_credentials(self):
        self.host.open()
        self.assertTrue(self.host.notification_available)
        self.assertTrue(self.notify(title='검증\n\x00\u202e' + '업' * 130,
                                    message='완료\r\t' + '가' * 300, kind='attention',
                                    summary='형식 확인\n token=glpat-abcdefghijk ' + '가' * 150))
        request = self.request_log()[-1]
        self.assertEqual({'command', 'id', 'notificationId', 'kind', 'title', 'message', 'summary'}, set(request))
        self.assertEqual('notify', request['command'])
        self.assertEqual('attention', request['kind'])
        self.assertEqual('a' * 64, request['notificationId'])
        self.assertEqual(100, len(request['title']))
        self.assertEqual(255, len(request['message']))
        self.assertLessEqual(len(request['summary']), 100)
        self.assertTrue(request['summary'].endswith('…'))
        self.assertNotIn('glpat-', request['summary'])
        self.assertNotRegex(request['title'] + request['message'], r'[\x00-\x1f\u202e]')
        self.assertNotIn(self.url, json.dumps(request))
        self.assertNotIn(self.host.profile, json.dumps(request))
        self.assertEqual(1, len(self.launches))
        self.assertEqual(['notify'], [row['command'] for row in self.request_log()])

    def test_legacy_attention_receipt_without_summary_keeps_an_action_line(self):
        self.host.open()
        self.assertTrue(self.notify(kind='attention'))
        self.assertEqual(DEFAULT_REQUEST_SUMMARY, self.request_log()[-1]['summary'])

    def test_background_card_transmits_state_and_bounded_description(self):
        self.host.open()
        self.assertTrue(self.notify(background_state='completed',
            summary='문서 파싱 token=glpat-abcdefghijk ' + '가' * 120))
        request = self.request_log()[-1]
        self.assertEqual('completed', request['backgroundState'])
        self.assertEqual('completed', request['kind'])
        self.assertIn('문서 파싱', request['summary'])
        self.assertNotIn('glpat-', request['summary'])
        self.assertLessEqual(len(request['summary']), 100)

    def test_card_invalid_inputs_are_rejected_before_any_ipc(self):
        self.host.open()
        for changes in ({'notification_id': 'a' * 63}, {'notification_id': 'A' * 64},
                        {'notification_id': '../' + 'a' * 64}, {'notification_id': []},
                        {'kind': 'other'}, {'kind': []}, {'title': None},
                        {'message': {}}, {'on_click': None}, {'background_state': []},
                        {'background_state': 'unknown'}, {'background_state': 'error'},
                        {'background_state': 'completed', 'kind': 'attention'}):
            with self.subTest(changes=changes):
                self.assertFalse(self.notify(**changes))
        self.assertFalse(self.requests.exists())

    def test_one_card_refuses_replacement_and_only_exact_click_routes_once(self):
        self.host.open()
        clicked = threading.Event()
        callback = Mock(side_effect=clicked.set)
        self.assertTrue(self.notify(on_click=callback))
        self.assertEqual('busy', self.notify(notification_id='b' * 64))
        self.assertEqual(1, sum(row['command'] == 'notify' for row in self.request_log()))
        self.emit('notification_opened', 'b' * 64)
        callback.assert_not_called()
        self.emit('notification_opened')
        self.assertTrue(clicked.wait(2))
        self.emit('notification_opened')
        callback.assert_called_once_with()
        self.assertTrue(self.notify(notification_id='b' * 64))

    def test_dismissal_releases_card_without_marking_it_open(self):
        self.host.open()
        callback = Mock()
        self.assertTrue(self.notify(on_click=callback))
        self.emit('notification_dismissed')
        callback.assert_not_called()
        self.emit('notification_opened')
        callback.assert_not_called()
        self.assertTrue(self.notify(notification_id='b' * 64))

    def test_suppressed_or_rejected_card_returns_false_and_releases_callback(self):
        for mode in ('suppressed', 'reject'):
            with self.subTest(mode=mode):
                self.mode = mode
                self.host.open()
                callback = Mock()
                self.assertIs(self.notify(on_click=callback), False)
                self.emit('notification_opened')
                callback.assert_not_called()
                self.assertIsNone(self.host._notification)
                with self.host.lock:
                    self.host._dispose()

    def test_explicit_native_busy_defers_and_unavailable_allows_tray_fallback(self):
        for mode, expected in (('busy', 'busy'), ('unavailable', None)):
            with self.subTest(mode=mode):
                self.mode = mode
                self.host.open()
                self.assertEqual(expected, self.notify())
                self.assertIsNone(self.host._notification)
                with self.host.lock:
                    self.host._dispose()

    def test_hidden_main_window_keeps_host_and_private_command_delivery_alive(self):
        self.host.background = True
        self.host.on_close = Mock()
        self.host.open()
        process = self.host.process
        self.emit('hidden')
        self.host.on_close.assert_not_called()
        self.assertIsNone(process.poll())
        self.assertTrue(self.notify(kind='attention'))
        self.assertEqual('activated', self.host.open()['action'])
        self.assertIs(process, self.host.process)
        self.host.close()
        self.assertIsNotNone(process.poll())

    def test_explicit_close_request_reaches_shutdown_callback_without_hidden_event(self):
        closed = threading.Event()
        self.host.on_close = closed.set
        self.host.open()
        self.emit('close_requested')
        self.assertTrue(closed.wait(2))

    def test_lost_ack_is_not_reported_as_safe_for_balloon_fallback(self):
        self.host.open()
        with patch.object(self.host, '_command', side_effect=OSError('lost acknowledgement')):
            self.assertIs(self.notify(), False)
        self.assertIsNone(self.host._notification)
        self.assertEqual(1, len(self.launches))

    def test_pipe_exit_during_delivery_does_not_fall_back_or_keep_callback(self):
        self.mode = 'exit_on_notify'
        self.host.open()
        callback = Mock()
        self.assertIs(self.notify(on_click=callback), False)
        self.assertIsNone(self.host._notification)
        self.assertFalse(self.host.notification_available)
        callback.assert_not_called()
        self.assertEqual(1, len(self.launches))

    def test_click_before_ack_does_not_block_reader_or_callback_navigation(self):
        self.mode = 'open_first'
        self.host.open()
        activated = threading.Event()
        def callback():
            self.assertEqual('activated', self.host.open()['action'])
            activated.set()
        self.assertTrue(self.notify(on_click=callback))
        self.assertTrue(activated.wait(2))
        self.assertIsNone(self.host._notification)
        self.assertEqual(1, len(self.launches))

    def test_early_dismissal_and_callback_exception_leave_ipc_usable(self):
        self.mode = 'dismiss_first'
        self.host.open()
        callback = Mock()
        self.assertTrue(self.notify(on_click=callback))
        callback.assert_not_called()
        self.assertIsNone(self.host._notification)
        with self.host.lock:
            self.host._dispose()
        self.mode = 'open_first'
        self.host.open()
        raised = threading.Event()
        def broken_callback():
            raised.set()
            raise RuntimeError('navigation fixture')
        self.assertTrue(self.notify(on_click=broken_callback))
        self.assertTrue(raised.wait(2))
        self.assertEqual('activated', self.host.open()['action'])

    def test_retired_process_events_cannot_consume_a_new_card_callback(self):
        self.host.open()
        old_process = self.host.process
        old_callback = Mock()
        self.assertTrue(self.notify(on_click=old_callback))
        with self.host.lock:
            self.host._dispose()
        self.assertFalse(self.host.notification_available)
        self.assertIsNone(self.host._notification)
        self.host.open()
        clicked = threading.Event()
        callback = Mock(side_effect=clicked.set)
        self.assertTrue(self.notify(on_click=callback))
        self.host._notification_event(old_process, {'type': 'notification_opened', 'notificationId': 'a' * 64})
        old_callback.assert_not_called()
        callback.assert_not_called()
        self.emit('notification_opened')
        self.assertTrue(clicked.wait(2))
        callback.assert_called_once_with()

    def test_process_exit_and_close_release_pending_callback_and_capability(self):
        self.host.open()
        callback = Mock()
        self.assertTrue(self.notify(on_click=callback))
        self.host.process.terminate()
        self.host.process.wait(5)
        self.wait_for(lambda: self.host._notification is None)
        self.assertFalse(self.host.notification_available)
        self.assertIsNone(self.notify())
        self.host.open()
        self.assertTrue(self.notify(on_click=callback))
        self.host.close()
        self.assertIsNone(self.host._notification)
        self.assertFalse(self.host.notification_available)
        callback.assert_not_called()


class NativeOwnershipTests(unittest.TestCase):
    def test_owned_desktop_theme_does_not_receive_legacy_light_palette(self):
        native = Mock()
        native.owned.return_value = 'owned'
        notifier = AttentionNotifier(native=native)
        self.assertTrue(notifier.bind_owned(101, 20, apply_theme=False))
        native.theme.assert_not_called()
        self.assertEqual('owned_host_theme', notifier.theme_state['reason'])
        self.assertTrue(notifier.bind_owned(101, 20))
        native.theme.assert_called_once_with('owned', 'AX Workspace')

    def test_friendly_caption_alone_is_not_an_identity(self):
        native = object.__new__(WindowsAttention)
        binding = WindowBinding(101, 20, 300, 1, b'own', os.path.normcase(str(Path('owned.exe').resolve())))
        native._window = Mock(return_value=binding)
        with patch('local_app.native_window.desktop_executable', return_value=Path('owned.exe').resolve()):
            self.assertEqual(binding, native.owned(101, 20))
            self.assertIsNone(native.owned(101, 21))
        with patch('local_app.native_window.desktop_executable', return_value=Path('other.exe').resolve()):
            self.assertIsNone(native.owned(101, 20))

    def test_owned_binding_does_not_find_another_window_with_the_same_caption(self):
        native = Mock()
        native.owned.return_value = 'owned'
        native.visibility.return_value = False
        notifier = AttentionNotifier(native=native)
        self.assertTrue(notifier.bind_owned(101, 20))
        notifier.bind()
        self.assertFalse(notifier.set_visible(True))
        native.find.assert_not_called(); native.bind.assert_not_called()
        native.visibility.assert_called_once_with('owned', 'AX Workspace', show=True)


if __name__ == '__main__': unittest.main()
