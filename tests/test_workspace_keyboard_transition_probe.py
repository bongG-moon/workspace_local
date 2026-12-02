"""Fresh-key comparison configuration and fixture boundaries; no UI input."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/test-lab/product-short-click-native.py'
spec = importlib.util.spec_from_file_location('keyboard_transition_probe', SCRIPT)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class FakeFixtureApp:
    def __init__(self):
        self.lock = threading.RLock()
        self.sessions = {}
        self.emissions = []

    def create(self, **kwargs):
        sid = 's' + str(len(self.sessions) + 1)
        self.sessions[sid] = {'id': sid, 'messages': [], 'requests': {}, 'state': 'idle'}
        return self.sessions[sid]

    def emit(self, sid, event, value):
        self.emissions.append((sid, event, value))
        self.sessions[sid].update(value)


class KeyboardTransitionTests(unittest.TestCase):
    def options(self, **overrides):
        return SimpleNamespace(**dict({'keyboard_transition_key': None, 'hold_ms': None,
                                      'per_interval': 2}, **overrides))

    def test_default_schedule_is_unchanged(self):
        options = self.options()
        self.assertEqual(probe.configure_keyboard_transition(options), 70)
        self.assertEqual(options.hold_ms, [20, 30, 40, 50, 60, 70, 80])

    def test_one_key_before_after_schedule_preserves_explicit_holds(self):
        for key in ('Escape', 'Shift', 'Enter'):
            options = self.options(keyboard_transition_key=key)
            self.assertEqual(probe.configure_keyboard_transition(options), 28)
            self.assertEqual(options.hold_ms, [10, 20, 30, 50, 100, 150, 300])
        options = self.options(keyboard_transition_key='Escape', hold_ms=[20, 50], per_interval=1)
        self.assertEqual(probe.configure_keyboard_transition(options), 4)
        self.assertEqual(options.hold_ms, [20, 50])

    def test_arbitrary_key_and_prior_keyboard_drag_paths_are_rejected(self):
        for key in ('a', 'Tab', 'IME', '', 'Escape Shift'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                probe.configure_keyboard_transition(self.options(keyboard_transition_key=key))
        for flag in ('regression_checks', 'internal_drag_checks', 'native_drop_bridge_probe',
                     'cancel_drag_probe', 'custom_drag_first', 'repeat_custom_after_cancel',
                     'accept_internal_noop_drop', 'external_drop_disabled_only',
                     'reregister_drop_after_cancel_probe'):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                probe.configure_keyboard_transition(self.options(keyboard_transition_key='Shift', **{flag: True}))

    def test_transition_fixture_has_no_history_request_or_status_emission(self):
        app = FakeFixtureApp()
        ids = probe.seed_fixture(app, 'Escape')
        self.assertEqual(len(ids), 3)
        self.assertEqual(app.emissions, [])
        for row in probe.fixture_summary(app, ids):
            self.assertEqual(row['messageCount'], 0)
            self.assertEqual(row['requestCount'], 0)
            self.assertFalse(row['lastRunIdPresent'])
            self.assertEqual(row['state'], 'idle')

    def test_existing_fixture_still_has_synthetic_history_and_running_state(self):
        app = FakeFixtureApp()
        ids = probe.seed_fixture(app, None)
        self.assertEqual(len(app.emissions), 3)
        for row in probe.fixture_summary(app, ids):
            self.assertEqual(row['messageCount'], 1)
            self.assertTrue(row['lastRunIdPresent'])
            self.assertEqual(row['state'], 'running')

    def test_conflicting_cli_fails_before_creating_state(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as directory:
            output = Path(directory) / 'new'
            child = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(SCRIPT), '--output', str(output),
                                    '--keyboard-transition-key', 'Escape', '--regression-checks'],
                                   capture_output=True, timeout=30)
            self.assertNotEqual(child.returncode, 0)
            self.assertFalse(output.exists())
            self.assertIn(b'fresh run', child.stderr)


if __name__ == '__main__':
    unittest.main()
