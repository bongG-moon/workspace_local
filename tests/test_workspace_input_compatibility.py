"""Saved input route admission, safe rollback and live-host evidence boundaries."""
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_app.input_compatibility import InputCompatibility, input_environment, main
from local_app.server import LocalApp, Server


ENVIRONMENT = {
    'productName': 'Windows 10 Enterprise LTSC 2021', 'editionId': 'EnterpriseS',
    'displayVersion': '21H2', 'buildNumber': '19044', 'ubr': 6332,
    'process64Bit': True, 'osArchitecture': 'x64', 'processArchitecture': 'x64',
    'sdkAssemblyVersion': '1.0.4258.31', 'sdkFileVersion': '1.0.4258.31',
    'runtimeVersion': '158.0.4370.45',
}
HOST = {'ready': True, 'applied': False, 'profileVerified': True, 'environment': ENVIRONMENT}


class InputCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.preference = InputCompatibility(self.root, environment={})

    def test_default_has_no_file_or_fake_applied_state(self):
        value = self.preference.snapshot()
        self.assertTrue(value['enabled'])
        self.assertTrue(value['requested'])
        self.assertIsNone(value['applied'])
        self.assertFalse(value['available'])
        self.assertFalse(value['canEnable'])
        self.assertFalse(value['restartRequired'])
        self.assertEqual('automatic', value['source'])
        self.assertTrue(value['automatic'])
        self.assertTrue(value['requestedKnown'])
        self.assertFalse(self.preference.path.exists())
        self.assertTrue(self.preference.startup_enabled)
        self.assertTrue(self.preference.startup_automatic)

    def test_default_choice_is_on_independent_of_environment_without_faking_applied_state(self):
        value = self.preference.snapshot({**HOST, 'applied': True})
        self.assertTrue(value['automatic'])
        self.assertTrue(value['requestedKnown'])
        self.assertTrue(value['enabled'])
        self.assertTrue(value['requested'])
        self.assertTrue(value['applied'])
        self.assertFalse(value['restartRequired'])
        self.assertFalse(self.preference.path.exists())
        changed = {**HOST, 'environment': {**ENVIRONMENT, 'runtimeVersion': '159.0.0.1'}}
        value = self.preference.snapshot(changed)
        self.assertTrue(value['automatic'])
        self.assertTrue(value['requestedKnown'])
        self.assertTrue(value['requested'])
        self.assertTrue(value['restartRequired'])
        for unknown in ({**HOST, 'applied': None}, {**HOST, 'profileVerified': None},
                        {**HOST, 'environment': {**ENVIRONMENT, 'ubr': None}}):
            with self.subTest(unknown=unknown):
                value = self.preference.snapshot(unknown)
                self.assertTrue(value['requestedKnown'])
                self.assertTrue(value['requested'])
                self.assertEqual(value['applied'] is False, value['restartRequired'])

    def test_explicit_off_overrides_automatic_including_unknown_environment(self):
        for host in (None, HOST, {**HOST, 'applied': True}):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as state:
                choice = InputCompatibility(state, environment={})
                value = choice.configure({'enabled': False}, host)
                self.assertFalse(value['automatic'])
                self.assertTrue(value['requestedKnown'])
                self.assertFalse(value['requested'])
                self.assertEqual('preference', value['source'])
                self.assertTrue(choice.startup_automatic)  # current startup remains fixed
                restarted = InputCompatibility(state, environment={})
                self.assertFalse(restarted.startup_automatic)
                self.assertFalse(restarted.startup_enabled)
                self.assertFalse(restarted.snapshot({**HOST, 'applied': True})['requested'])

    def test_explicit_environment_overrides_prevent_automatic_without_saved_choice(self):
        for raw, expected in [('1', True), ('0', False)]:
            with self.subTest(raw=raw):
                choice = InputCompatibility(self.root, environment={'AX_WORKSPACE_INPUT_COMPATIBILITY': raw})
                value = choice.snapshot()
                self.assertFalse(choice.startup_automatic)
                self.assertEqual(expected, choice.startup_enabled)
                self.assertFalse(value['automatic'])
                self.assertTrue(value['requestedKnown'])
                self.assertEqual(expected, value['requested'])
                self.assertFalse(choice.path.exists())

    def test_admitted_choice_is_atomic_next_launch_only_and_off_always_works(self):
        value = self.preference.configure({'enabled': True}, HOST)
        self.assertTrue(value['enabled'])
        self.assertFalse(value['applied'])
        self.assertTrue(value['requested'])
        self.assertTrue(value['restartRequired'])
        self.assertTrue(self.preference.startup_enabled)
        restarted = InputCompatibility(self.root, environment={})
        self.assertTrue(restarted.startup_enabled)
        active = restarted.snapshot({**HOST, 'applied': True})
        self.assertFalse(active['restartRequired'])
        self.assertEqual('preference', active['source'])
        disabled = restarted.configure({'enabled': False})
        self.assertFalse(disabled['enabled'])
        self.assertTrue(restarted.startup_enabled)  # never mutate the active launch
        self.assertFalse(InputCompatibility(self.root, environment={}).startup_enabled)
        self.assertEqual(['input-compatibility.json'], [x.name for x in self.root.iterdir()])

    def test_any_environment_can_reenable_but_live_route_and_profile_evidence_are_required(self):
        alternatives = {
            'productName': ('Windows 11 Enterprise', None),
            'editionId': ('IoTEnterpriseS', None), 'displayVersion': ('22H2', None),
            'buildNumber': ('19045', '019044', True, None), 'ubr': (6333, '6332', True, None),
            'process64Bit': (False, 1, 'true', None),
            'processArchitecture': ('arm64', 'x86', None), 'osArchitecture': ('arm64', 'x86', None),
            'sdkAssemblyVersion': ('1.0.4258.32', None), 'sdkFileVersion': ('1.0.4258.32', None),
            'runtimeVersion': ('158.0.4370.46', None),
        }
        self.assertTrue(self.preference.snapshot(HOST)['canEnable'])
        for key, variants in alternatives.items():
            for value in variants:
                with self.subTest(key=key, value=value):
                    host = {**HOST, 'environment': {**ENVIRONMENT, key: value}}
                    self.preference.configure({'enabled': False})
                    self.assertTrue(self.preference.snapshot(host)['canEnable'])
                    self.assertTrue(self.preference.configure({'enabled': True}, host)['requested'])
        self.preference.configure({'enabled': False})
        for key, variants in {'ready': (False, 1, 'true', None),
                              'applied': (1, 'false', None),
                              'profileVerified': (False, 1, 'true', None)}.items():
            for value in variants:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.preference.configure({'enabled': True}, {**HOST, key: value})
        self.assertFalse(json.loads(self.preference.path.read_text('utf-8'))['enabled'])

    def test_saved_choice_survives_environment_change_without_automatic_fallback(self):
        self.preference.configure({'enabled': True}, HOST)
        restarted = InputCompatibility(self.root, environment={})
        changed = {**HOST, 'applied': True, 'environment': {**ENVIRONMENT, 'runtimeVersion': '159.0.0.1'}}
        result = restarted.snapshot(changed)
        self.assertTrue(restarted.startup_enabled)
        self.assertTrue(result['enabled'])
        self.assertTrue(result['applied'])
        self.assertTrue(result['requested'])
        self.assertTrue(result['canEnable'])
        self.assertNotIn('environmentMatches', result)
        self.assertIsNone(result['reasonCode'])
        self.assertTrue(restarted.configure({'enabled': True}, changed)['enabled'])
        result = restarted.configure({'enabled': False}, changed)
        self.assertFalse(result['enabled'])
        self.assertTrue(result['applied'])
        self.assertTrue(result['restartRequired'])

    def test_environment_override_is_explicit_separate_and_never_persisted_or_mutated(self):
        self.preference.configure({'enabled': True}, HOST)
        for raw, expected in [('1', True), ('0', False), ('true', None), ('1 ', None), ('', None)]:
            with self.subTest(raw=raw):
                source = {'AX_WORKSPACE_INPUT_COMPATIBILITY': raw, 'OTHER': 'PRIVATE'}
                before = dict(source)
                choice = InputCompatibility(self.root, environment=source)
                result = choice.snapshot(HOST)
                self.assertEqual(expected, result['override'])
                self.assertEqual(expected if expected is not None else True, choice.startup_enabled)
                self.assertEqual(before, source)
                self.assertNotIn('PRIVATE', json.dumps(result))
                if expected is not None:
                    self.assertEqual('environment_override', result['reasonCode'])
                    self.assertFalse(result['canEnable'])
        choice = InputCompatibility(self.root, environment={'AX_WORKSPACE_INPUT_COMPATIBILITY': '1'})
        result = choice.configure({'enabled': False}, {**HOST, 'applied': True})
        self.assertFalse(result['enabled'])
        self.assertTrue(result['requested'])
        self.assertFalse(result['restartRequired'])
        with self.assertRaises(ValueError):
            choice.configure({'enabled': True}, HOST)
        self.assertEqual({'enabled': False, 'mode': 'off'}, json.loads(choice.path.read_text('utf-8')))

    def test_legacy_off_recovery_only_migrates_on_verified_application(self):
        path = self.preference.path
        path.write_text('{"enabled":false}', encoding='utf-8')
        current = InputCompatibility(self.root, environment={})
        self.assertEqual('legacy-off', current.snapshot(HOST)['mode'])
        self.assertFalse(current.startup_enabled)
        self.assertFalse(current.snapshot(HOST)['restartRequired'])
        self.assertTrue(current.recovery_enabled())
        for applied in (False, None, 1, 'true'):
            self.assertFalse(current.mark_recovered(applied))
            self.assertEqual('{"enabled":false}', path.read_text('utf-8'))
        self.assertTrue(current.mark_recovered(True))
        self.assertFalse(current.mark_recovered(True))
        self.assertFalse(path.exists())
        self.assertFalse(current.startup_enabled)  # immutable startup evidence
        self.assertEqual('auto', current.snapshot({**HOST, 'applied': True})['mode'])
        self.assertFalse(current.snapshot({**HOST, 'applied': True})['restartRequired'])
        restarted = InputCompatibility(self.root, environment={})
        self.assertTrue(restarted.startup_enabled and restarted.startup_automatic)

    def test_pinned_off_and_explicit_override_survive_all_recovery_attempts(self):
        for mode in ('on', 'off', 'auto'):
            with self.subTest(mode=mode):
                value = self.preference.configure({'mode': mode}, HOST)
                self.assertEqual(mode, value['mode'])
                self.assertEqual(mode=='auto', value['automatic'])
                self.assertEqual(mode!='off', value['enabled'])
                current = InputCompatibility(self.root, environment={})
                self.assertEqual(mode!='off', current.recovery_enabled())
                self.assertFalse(current.mark_recovered(True))
                self.assertEqual(mode, current.snapshot(HOST)['mode'])
        for raw in ('0', '1'):
            path = self.preference.path
            path.write_text('{"enabled":false}', encoding='utf-8')
            current = InputCompatibility(self.root, environment={'AX_WORKSPACE_INPUT_COMPATIBILITY': raw})
            self.assertEqual(raw=='1', current.recovery_enabled())
            self.assertFalse(current.mark_recovered(True))
            self.assertEqual('{"enabled":false}', path.read_text('utf-8'))

    def test_late_recovery_ack_must_not_replace_intervening_setting(self):
        for payload in ({'mode': 'off'}, {'mode': 'on'}, {'mode': 'auto'}, {'enabled': False}):
            with self.subTest(payload=payload):
                path = self.preference.path
                path.write_text('{"enabled":false}', encoding='utf-8')
                current = InputCompatibility(self.root, environment={})
                self.assertTrue(current.recovery_enabled())
                saved = current.configure(payload, HOST)
                self.assertFalse(current.mark_recovered(True))
                restarted = InputCompatibility(self.root, environment={})
                self.assertEqual(saved['mode'], restarted.snapshot(HOST)['mode'])
        path.write_text('{"enabled":false}', encoding='utf-8')
        current = InputCompatibility(self.root, environment={})
        InputCompatibility(self.root, environment={}).configure({'enabled': False}, HOST)
        self.assertFalse(current.mark_recovered(True))
        self.assertFalse(InputCompatibility(self.root, environment={}).recovery_enabled())

    def test_recovery_respects_damaged_settings_and_failed_write(self):
        path = self.preference.path
        path.write_text('{"enabled":false,"mode":"auto"}', encoding='utf-8')
        current = InputCompatibility(self.root, environment={})
        self.assertIsNone(current.snapshot(HOST)['mode'])
        self.assertFalse(current.recovery_enabled())
        self.assertFalse(current.mark_recovered(True))
        self.assertTrue(current.snapshot(HOST)['warning'])
        path.write_text('{"enabled":false}', encoding='utf-8')
        current = InputCompatibility(self.root, environment={})
        with patch.object(Path, 'unlink', side_effect=OSError('SECRET_PATH')):
            with self.assertRaises(OSError) as failure:
                current.mark_recovered(True)
        self.assertNotIn('SECRET_PATH', str(failure.exception))
        self.assertEqual('legacy-off', current.snapshot(HOST)['mode'])
        self.assertEqual('{"enabled":false}', path.read_text('utf-8'))
        with self.assertRaises(ValueError):
            current.configure({'mode': 'auto'}, {**HOST, 'profileVerified': False})

    def test_exact_boolean_and_fields_are_required(self):
        for payload in (None, [], {}, {'enabled': True, 'extra': 1}, {'enabled': 1},
                        {'mode': 'legacy-off'}, {'mode': 'off', 'enabled': False}, {'mode': 0},
                        {'mode': 'other'}, {'mode': []}, {'mode': None}, {'mode': 'auto', 'x': 1},
                        {'enabled': 0}, {'enabled': 'true'}, {'enabled': None}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.preference.configure(payload, HOST)
        self.assertFalse(self.preference.path.exists())

    def test_corrupt_bounded_file_is_preserved_and_reports_warning_until_explicit_off(self):
        for raw in ('{', 'null', '[]', '{"enabled":1}', '{"enabled":true,"unexpected":1}',
                    '{"enabled":true}' + ' ' * 1025):
            with self.subTest(raw=raw[:50]):
                self.preference.path.write_text(raw, encoding='utf-8')
                choice = InputCompatibility(self.root, environment={})
                self.assertFalse(choice.startup_enabled)
                self.assertFalse(choice.startup_automatic)
                self.assertFalse(choice.snapshot(HOST)['automatic'])
                self.assertFalse(choice.snapshot(HOST)['requested'])
                self.assertTrue(choice.snapshot()['warning'])
                self.assertEqual(raw, choice.path.read_text('utf-8'))
                self.assertIsNone(choice.configure({'enabled': False})['warning'])

    def test_atomic_failure_does_not_change_choice_or_expose_os_error_path(self):
        self.preference.configure({'enabled': True}, HOST)
        before = self.preference.path.read_bytes()
        with patch('local_app.input_compatibility.os.replace', side_effect=OSError('SECRET_PATH')):
            with self.assertRaises(OSError) as raised:
                self.preference.configure({'enabled': False})
        self.assertNotIn('SECRET_PATH', str(raised.exception))
        self.assertEqual(before, self.preference.path.read_bytes())
        self.assertTrue(self.preference.snapshot()['enabled'])
        self.assertEqual([], list(self.root.glob('.input-compatibility-*.tmp')))
        with patch('local_app.input_compatibility.os.replace') as replace:
            self.preference.configure({'enabled': True}, HOST)
            replace.assert_not_called()

    def test_symlink_destination_is_not_read_or_overwritten(self):
        target = self.root / 'original.json'
        target.write_text('{"enabled":true}', encoding='utf-8')
        try:
            self.preference.path.symlink_to(target)
        except OSError:
            self.skipTest('Symbolic links unavailable')
        choice = InputCompatibility(self.root, environment={})
        self.assertFalse(choice.startup_enabled)
        with self.assertRaises(ValueError):
            choice.configure({'enabled': False})
        self.assertTrue(self.preference.path.is_symlink())
        self.assertEqual('{"enabled":true}', target.read_text('utf-8'))

    def test_reparse_guard_rejects_reads_and_writes_without_link_creation_privilege(self):
        self.preference.path.write_text('{"enabled":true}', encoding='utf-8')
        original = Path.lstat
        def reparse_stat(path):
            value = original(path)
            if path == self.preference.path:
                value = Mock(wraps=value, st_mode=value.st_mode)
                value.st_file_attributes = 0x400
            return value
        with patch.object(Path, 'lstat', autospec=True, side_effect=reparse_stat):
            choice = InputCompatibility(self.root, environment={})
            self.assertFalse(choice.startup_enabled)
            self.assertTrue(choice.snapshot()['warning'])
            with self.assertRaises(ValueError):
                choice.configure({'enabled': False})
        self.assertEqual('{"enabled":true}', self.preference.path.read_text('utf-8'))

    def test_environment_snapshot_is_bounded_and_cannot_disclose_unknown_fields(self):
        value = input_environment({**ENVIRONMENT, 'profile': 'PRIVATE', 'url': '#token=PRIVATE',
                                   'runtimeVersion': 'PRIVATE/158.0.4370.45', 'ubr': True})
        self.assertNotIn('PRIVATE', json.dumps(value))
        self.assertIsNone(value['runtimeVersion'])
        self.assertIsNone(value['ubr'])
        value = self.preference.snapshot(HOST)
        value['environment']['runtimeVersion'] = 'modified'
        self.assertEqual(ENVIRONMENT, self.preference.snapshot(HOST)['environment'])

    def test_disable_cli_is_scoped_to_one_existing_state_and_parent_environment_unchanged(self):
        self.preference.configure({'enabled': True}, HOST)
        with patch.dict(os.environ, {'AX_WORKSPACE_INPUT_COMPATIBILITY': '1'}):
            before = dict(os.environ)
            with patch('sys.stdout', new_callable=io.StringIO) as output:
                self.assertEqual(0, main(['--state', str(self.root), '--disable']))
            self.assertIn('다음 시작', output.getvalue())
            self.assertEqual(before, dict(os.environ))
        self.assertFalse(InputCompatibility(self.root, environment={}).startup_enabled)
        with patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit) as raised:
            main(['--state', str(self.root / 'does-not-exist'), '--disable'])
        self.assertEqual(1, raised.exception.code)
        self.assertFalse((self.root / 'does-not-exist').exists())

    def test_authenticated_api_and_running_work_are_independent_of_saved_route(self):
        with patch.dict(os.environ):
            os.environ.pop('AX_WORKSPACE_INPUT_COMPATIBILITY', None)
            app = LocalApp(self.root, demo=True)
        server = Server(app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = Mock()
        host.input_compatibility_state.return_value = HOST
        app._desktop_window = host

        def request(route, data=None, auth=True):
            req = Request(server.origin + route,
                data=json.dumps(data).encode() if data is not None else None,
                headers={'Content-Type': 'application/json',
                         **({'Authorization': 'Bearer ' + app.token} if auth else {})})
            try:
                response = urlopen(req, timeout=5)
            except HTTPError as error:
                response = error
            with response:
                return response.status, json.loads(response.read())
        try:
            route = '/api/input-compatibility'
            self.assertEqual(403, request(route, auth=False)[0])
            self.assertEqual(403, request(route, {'enabled': True}, auth=False)[0])
            self.assertFalse(app.input_compatibility.path.exists())
            self.assertTrue(request(route)[1]['canEnable'])
            for payload in ({'enabled': 1}, {'enabled': True, 'id': 'extra'}):
                self.assertEqual(400, request(route, payload)[0])
            sid = app.create(kind='chat')['id']
            item = app.get(sid)
            item['state'] = 'running'
            before = copy.deepcopy(item)
            with patch.object(app, 'connect', side_effect=AssertionError('no connection')), \
                 patch.object(app, 'send', side_effect=AssertionError('no request')):
                status, result = request(route, {'enabled': True})
            self.assertEqual(200, status)
            self.assertTrue(result['restartRequired'])
            self.assertFalse(result['applied'])
            self.assertEqual(result, request('/api/bootstrap')[1]['inputCompatibility'])
            self.assertEqual(before, item)
            host.open.assert_not_called()
            host.close.assert_not_called()
            host._command.assert_not_called()
            self.assertTrue(app.input_compatibility.startup_enabled)
            with patch('local_app.input_compatibility.os.replace', side_effect=OSError('PRIVATE_PATH')):
                status, failure = request(route, {'enabled': False})
            self.assertEqual(400, status)
            self.assertNotIn('PRIVATE_PATH', json.dumps(failure))
            self.assertTrue(request(route)[1]['enabled'])
            self.assertEqual(200, request(route, {'mode': 'off'})[0])
            self.assertFalse(app.input_compatibility.recovery_enabled())
            self.assertEqual('auto', request(route, {'mode': 'auto'})[1]['mode'])
            self.assertTrue(app.input_compatibility.recovery_enabled())
            self.assertFalse(app.input_compatibility.path.exists())
            self.assertEqual(before, item)
            # No desktop/browser-only state must still permit explicit recovery.
            app._desktop_window = None
            self.assertFalse(request(route)[1]['available'])
            self.assertEqual(200, request(route, {'enabled': False})[0])
            self.assertEqual(400, request(route, {'enabled': True})[0])
            item['state'] = 'idle'
        finally:
            server.shutdown(); server.server_close(); thread.join(2)
            app._desktop_window = None
            app.close()


if __name__ == '__main__':
    unittest.main()
