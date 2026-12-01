import importlib.util
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "scripts/test-lab/summarize-product-clicks.py"
spec = importlib.util.spec_from_file_location("product_click_summary", SOURCE)
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


class ProductClickSummaryTests(unittest.TestCase):
    def trial(self, **changes):
        row = dict(index=1, phase="short_click_matrix", kind="selection", requestedHoldMs=20,
                   downCallQpc=1000, upReturnedQpc=1025, actualCallHoldMs=24,
                   domDownDelayEstimateMs=200, clockUncertaintyMs=1,
                   events=[{"kind": "pointerdown"}], success=False)
        row.update(changes)
        return row

    def test_missing_release_and_clock_boundary_not_physical_time(self):
        result = summary.summarize(dict(planned=5, complete=False, qpcFrequency=1000,
                                       trials=[self.trial(), self.trial(index=2, domDownDelayEstimateMs=26)]))
        self.assertEqual(result["unattempted"], 3)
        self.assertFalse(result["passed"])
        self.assertEqual(result["groups"][0]["domDownDefinitelyAfterUpCallReturnedTrialIds"], [1])
        self.assertEqual(result["groups"][0]["classifications"], {"dom_release_not_observed": 2})

    def test_completed_dom_failure_is_separate_from_missing_release(self):
        row = self.trial(events=[{"kind": k} for k in ("pointerdown", "pointerup", "click")])
        self.assertEqual(summary.classify(row), "dom_release_and_click_present_other_assertion_failed")
        row["upReturnedQpc"] = 0
        self.assertEqual(summary.classify(row), "input_not_completed")

    def test_post_gesture_checks_and_absent_clock_are_not_merged(self):
        result = summary.summarize(dict(trials=[self.trial(), self.trial(phase="after_drop")]))
        self.assertEqual(len(result["groups"]), 2)
        self.assertTrue(all(not g["domDownDefinitelyAfterUpCallReturnedTrialIds"] for g in result["groups"]))

    def test_nearest_rank_keeps_tail_and_ignores_missing_nonfinite_values(self):
        values = summary.distribution([None, float("nan"), float("inf"), True, 1, 2, 3, 99])
        self.assertEqual(values, dict(count=4, min=1., max=99., p50=2., p95=99., p99=99.))


if __name__ == "__main__":
    unittest.main()
