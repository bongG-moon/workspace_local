"""Summarize bounded native product trials without inferring a physical click threshold."""
import argparse
import collections
import json
import math
from pathlib import Path


def distribution(values):
    values = sorted(float(v) for v in values if isinstance(v, (int, float))
                    and not isinstance(v, bool) and math.isfinite(v))
    if not values:
        return {"count": 0}
    # Nearest rank: retains outliers rather than interpolating away rare stalls.
    return {"count": len(values), "min": values[0], "max": values[-1],
            **{f"p{p}": values[max(0, math.ceil(len(values)*p/100)-1)]
               for p in (50, 95, 99)}}


def classify(row):
    if not row.get("downCallQpc") or not row.get("upReturnedQpc"):
        return "input_not_completed"
    kinds = collections.Counter(e.get("kind") for e in row.get("events", []))
    if kinds["pointerdown"] == 1 and not kinds["pointerup"] and not kinds["click"]:
        return "dom_release_not_observed"
    if row.get("success") is True:
        return "passed"
    if kinds["pointerup"] and kinds["click"]:
        return "dom_release_and_click_present_other_assertion_failed"
    return "other_or_ambiguous"


def summarize(report):
    rows = report.get("trials", [])
    groups = collections.defaultdict(list)
    for row in rows:
        # Do not mix post-gesture recovery checks into the hold-time matrix.
        groups[(row.get("phase"), row.get("requestedHoldMs"), row.get("kind"))].append(row)
    output = []
    frequency = report.get("qpcFrequency", 0)
    for (phase, hold, kind), selected in sorted(groups.items(), key=lambda pair: str(pair[0])):
        after_up = []
        for row in selected:
            delay, uncertainty = row.get("domDownDelayEstimateMs"), row.get("clockUncertaintyMs")
            if (frequency > 0 and delay is not None and uncertainty is not None
                    and row.get("upReturnedQpc") and row.get("downCallQpc")):
                up_return = (row["upReturnedQpc"]-row["downCallQpc"])*1000/frequency
                if delay-uncertainty > up_return:
                    after_up.append(row.get("index"))
        output.append({"phase": phase, "requestedHoldMs": hold, "kind": kind,
                       "attempted": len(selected),
                       "classifications": dict(collections.Counter(map(classify, selected))),
                       "actualCallHoldMs": distribution(r.get("actualCallHoldMs") for r in selected),
                       "domEventHoldMs": distribution(r.get("domHoldMs") for r in selected),
                       "domDownDelayEstimateMs": distribution(r.get("domDownDelayEstimateMs") for r in selected),
                       "clockUncertaintyMs": distribution(r.get("clockUncertaintyMs") for r in selected),
                       "domDownDefinitelyAfterUpCallReturnedTrialIds": after_up})
    return {"format": 1, "complete": report.get("complete") is True,
            "passed": report.get("passed") is True,
            "planned": report.get("planned"), "attempted": len(rows),
            "unattempted": max(0, report.get("planned", len(rows))-len(rows)),
            "sourceScope": report.get("scope"), "osVersion": report.get("osVersion"),
            "runtime": report.get("runtime"),
            "hostInputProcessingApplied": report.get("hostInputProcessingApplied"),
            "nativeTraceComplete": report.get("nativeTraceComplete"),
            "groups": output,
            "interpretation": [
                "Call QPC, DOM event duration and requested hold are separate observations; none is physical device hold time.",
                "After-up classification uses the SendInput up-call return and clock uncertainty, not an OS hook release timestamp.",
                "Missing DOM release is an observation category, not proof of which native boundary lost input.",
                "First failure aborts later trials. Unattempted trials are never successes; finite zero-failure runs are not a universal guarantee.",
                "Percentiles use nearest rank. Inspect per-trial uncertainty and actual loaded environment before comparing PCs."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(summarize(json.loads(args.input.read_text(encoding="utf-8-sig"))),
                                     ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
