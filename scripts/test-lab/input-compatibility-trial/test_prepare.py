"""Cross-module contract: recording start/stop must retain native ownership identity."""
import importlib.util
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('input_trial_prepare', HERE / 'prepare.py')
trial = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trial)


class TrialWindowIdentityTests(unittest.TestCase):
    def setUp(self):
        source = (trial.ROOT / 'deploy/Workspace.Desktop.cs').read_text(encoding='utf-8-sig').replace('\r\n', '\n')
        self.instrumented = trial.r9.instrument_host(source)

    def test_creation_recording_and_stop_preserve_owned_window_identity(self):
        staged = trial.instrument_trial(self.instrumented)
        self.assertEqual(staged.count('        Text = "AX Workspace";'), 1)
        self.assertNotRegex(staged, r'\bhost\s*\.\s*Text\s*(?:\+=|=)')
        self.assertIn('hostInputProcessing=routingApplied, routingChanged=routingApplied', staged)

    def test_future_diagnostic_title_change_fails_before_staging(self):
        for mutation in ('host.Text="Another trace title";', 'host.Text += " [recording]";',
                         'host . Text = "AX Workspace";'):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, 'Every trace lifecycle'):
                trial.instrument_trial(self.instrumented+'\n'+mutation+'\n')

    def test_changed_main_title_contract_fails_before_staging(self):
        with self.assertRaisesRegex(ValueError, 'ownership title contract'):
            trial.instrument_trial(self.instrumented.replace('        Text = "AX Workspace";', '        Text = "Other";'))


if __name__ == '__main__':
    unittest.main()
