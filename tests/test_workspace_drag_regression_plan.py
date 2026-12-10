"""Regression repetition budgets must include post-Escape clicks and preserve fresh-key isolation."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('drag_regression_plan', ROOT / 'scripts/test-lab/product-short-click-native.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class DragRegressionPlanTests(unittest.TestCase):
    def options(self, **values):
        return SimpleNamespace(**dict({'keyboard_transition_key': None, 'regression_repeats': 1,
                                      'regression_checks': False, 'internal_drag_checks': False}, **values))

    def test_default_no_regression_does_not_add_clicks(self):
        self.assertEqual(probe.regression_plan(self.options(), 70), 70)

    def test_internal_suite_includes_twenty_followup_clicks_per_round(self):
        for repeats in (1, 2, 3):
            with self.subTest(repeats=repeats):
                options = self.options(internal_drag_checks=True, regression_repeats=repeats)
                self.assertEqual(probe.regression_plan(options, 15), 15 + 20 * repeats)

    def test_optional_custom_rechecks_are_repeated_too(self):
        options = self.options(internal_drag_checks=True, regression_repeats=3,
                               repeat_custom_after_cancel=True, reregister_drop_after_cancel_probe=True)
        self.assertEqual(probe.regression_plan(options, 15), 99)

    def test_base_regressions_repeat_without_inventing_button_clicks(self):
        self.assertEqual(probe.regression_plan(self.options(regression_checks=True, regression_repeats=3), 5), 5)

    def test_conversation_guard_counts_its_followup_clicks_separately(self):
        for repeats in (1, 2, 3):
            options = self.options(conversation_drag_checks=True, regression_repeats=repeats)
            self.assertEqual(probe.regression_plan(options, 10), 10 + 16 * repeats)

    def test_conversation_guard_cannot_precede_fresh_key_comparison(self):
        options = self.options(keyboard_transition_key='Shift', conversation_drag_checks=True,
                               hold_ms=[10, 20], per_interval=1)
        with self.assertRaises(ValueError):
            probe.configure_keyboard_transition(options)

    def test_invalid_repeat_values_and_unenabled_suite_are_rejected(self):
        for repeats in (0, 4, True, '2', 1.5):
            with self.subTest(repeats=repeats), self.assertRaises(ValueError):
                probe.regression_plan(self.options(regression_repeats=repeats, internal_drag_checks=True), 15)
        with self.assertRaises(ValueError):
            probe.regression_plan(self.options(regression_repeats=2), 15)

    def test_repeat_cannot_contaminate_fresh_keyboard_transition(self):
        with self.assertRaises(ValueError):
            probe.regression_plan(self.options(keyboard_transition_key='Escape', regression_repeats=2,
                                               regression_checks=True), 14)


if __name__ == '__main__':
    unittest.main()
