"""Verify the scheduler-independent media lower bound on the fixed recorded traces."""

import argparse
from collections import Counter
from itertools import accumulate
from pathlib import Path

from media_boundary import atomic_csv, csv_rows
from media_feedback_cap import RATES, REQUESTS_PER_LINE, SLICES, capacity_cap, label
from media_phase_generalization import CAP_BATCH
from scale_metrics import check

BUFFER_LINES = 3
STEP_US = 100
SCOPES = SLICES * (SLICES + 1) // 2


def audit(batch):
    by_case = {row["case"]: row for row in csv_rows(CAP_BATCH / "results.csv")}
    losses = Counter((r["case"], int(r["interval"]), r["source"]) for r in csv_rows(CAP_BATCH / "loss_events.csv"))
    summary, detail, visited = [], [], set()
    for fps in RATES:
        exported = csv_rows(CAP_BATCH / f"raster_slots_f{fps}.csv")
        check(len(exported) == 6, f"Incomplete input export: {fps} Hz")
        for row in exported:
            cap, policy = int(row["cap"]), row["policy"]
            case = label(fps, policy, cap)
            check(case in by_case and case not in visited and int(row["fps"]) == fps and cap in (96, capacity_cap(fps)),
                  f"Unexpected case in compact export: {case}")
            visited.add(case)
            intervals = csv_rows(CAP_BATCH / "intervals" / f"{case}_increments.csv")
            slots = tuple(map(int, row["slot_counts"].split("|")))
            isp = tuple(int(x, 16) for x in row["isp_raster_deltas"])
            display = tuple(int(x, 16) for x in row["display_raster_deltas"])
            check(len(slots) == len(isp) == len(display) == len(intervals) == SLICES, f"Wrong interval count: {case}")
            actual = []
            for i, entry in enumerate(intervals, 1):
                check(int(entry["slice"]) == i and
                      (slots[i-1], isp[i-1], display[i-1]) == tuple(int(entry[k]) for k in
                        ("slots", "stream0.rasterLines", "stream1.rasterLines")), f"Invalid compact export: {case} slice {i}")
                observed = int(entry["stream0.overflowLines"]), int(entry["stream1.underflowLines"])
                check(observed == tuple(losses[case, i, source] for source in ("isp", "display")),
                      f"Loss trace differs from statistics: {case} slice {i}")
                actual.append(sum(observed))
            check(sum(slots) == int(by_case[case]["slots"]) and sum(actual) ==
                  int(by_case[case]["isp_loss"]) + int(by_case[case]["display_loss"]), f"Whole-window totals differ: {case}")
            accum_slots, accum_isp, accum_display, accum_loss = (list(accumulate(x, initial=0)) for x in (slots, isp, display, actual))
            best = None
            violations, checked = 0, 0
            # This order implements shortest interval, then earliest beginning, for ties after clamping to zero.
            for length in range(1, SLICES + 1):
                for start in range(SLICES - length + 1):
                    end = start + length
                    in_isp = accum_isp[end] - accum_isp[start]
                    in_display = accum_display[end] - accum_display[start]
                    in_slots = accum_slots[end] - accum_slots[start]
                    in_loss = accum_loss[end] - accum_loss[start]
                    bound = max(0, in_isp - BUFFER_LINES) + max(0, in_display - BUFFER_LINES) - in_slots // REQUESTS_PER_LINE
                    checked += 1
                    if bound > in_loss:
                        violations += 1
                        if len(detail) < 500:
                            detail.append(dict(case=case, begin_us=start*STEP_US, end_us=end*STEP_US, isp_events=in_isp,
                                               display_events=in_display, slots=in_slots, lower_bound=bound, actual_loss=in_loss))
                    bound = max(0, bound)
                    if best is None or bound > best[0]:
                        best = bound, start, end, in_loss
            check(checked == SCOPES and best is not None, f"Interval enumeration is incomplete: {case}")
            value, start, end, observed = best
            summary.append(dict(fps=fps, policy=policy, cap=cap, intervals_checked=checked, violations=violations,
                                best_lower_bound=value, begin_us=start*STEP_US, end_us=end*STEP_US, actual_loss_in_interval=observed))
    check(len(summary) == 30 and visited == by_case.keys() and sum(r["intervals_checked"] for r in summary) == 30 * SCOPES,
          "Incomplete bound matrix")
    atomic_csv(batch / "capacity_lower_bound.csv", summary)
    if detail:
        atomic_csv(batch / "capacity_lower_bound_violations.csv", detail)
    check(not detail, f"Interval lower bound violations recorded in {batch}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    audit(args.batch.resolve())
