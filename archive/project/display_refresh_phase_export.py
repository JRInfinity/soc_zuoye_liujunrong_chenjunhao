"""Export two read-only summaries of the existing phase study."""

import argparse
from pathlib import Path

from media_boundary import PROJECT, atomic_csv, csv_rows
from media_crossover import info
from scale_metrics import check

PHASE = PROJECT / "runs/media-phase-generalization.public"


def export(batch):
    endpoints = {r["case"]: r for r in csv_rows(PHASE / "endpoints.csv")}
    streams = {(r["case"], r["stream"]): r for r in csv_rows(PHASE / "media_state.csv")}
    halves = {(r["case"], r["half"]): r for r in csv_rows(PHASE / "halves.csv")}
    spacings = {r["case"]: r for r in csv_rows(PHASE / "raster_spacing.csv")}
    check(len(endpoints) == len(spacings) == 24 and len(streams) == len(halves) == 48, "Incomplete phase matrix")
    compact = []
    for case, endpoints_row in endpoints.items():
        row = {k: endpoints_row[k] for k in ("case", "cpu0_ratio", "cpu1_ratio", "cpu2_ratio", "cpu3_ratio", "isp_raster_lines", "display_raster_lines")}
        for field in ("start_buffered", "start_queued"):
            for source in ("isp", "display"):
                event = streams[case, source]
                check(event["roi_raster_lines"] == row[f"{source}_raster_lines"], f"Phase raster totals differ: {case}")
                row[f"{source}_{field}"] = event[field]
        before, after = (halves[case, name] for name in ("first17", "last17"))
        for source, dest in (("npu0_tiles", "npu0"), ("npu1_tiles", "npu1"), ("slots", "slots"), ("grants", "grants"),
                             ("isp_loss", "isp_loss"), ("display_loss", "display_loss"), ("min_ipc", "min_ipc")):
            row[f"pre_{dest}"] = before[source]
        row["post_min_ipc"] = after["min_ipc"]
        row.update({k: spacings[case][k] for k in ("nearest_min_ticks", "nearest_max_ticks", "measured_isp_lines")})
        compact.append(row)

    feedback = []
    for phase in ("original", "half"):
        for policy in ("rt", "guard1024"):
            case = f"f75-c256-{phase}-{policy}"
            log = info(Path(endpoints[case]["run"]))["feedback"]
            check(len(log) == 340 and all(len(r["core_wait_ratios"]) == 4 for r in log), f"Bad feedback sequence: {case}")
            periods, cores, decisions = [], [], []
            for row in log:
                waits = row["core_wait_ratios"]
                worst = max(range(4), key=waits.__getitem__)
                periods.append(str(row["period_cycles"]))
                cores.append(str(worst))
                decisions.append("U" if waits[worst] > 1.12 else "D" if waits[worst] < 1.05 else "H")
            feedback.append(dict(case=case, periods="|".join(periods), worst_cores="".join(cores), feedback="".join(decisions)))
    atomic_csv(batch / "phase_cpu_compact.csv", compact)
    atomic_csv(batch / "phase_75c256_feedback.csv", feedback)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    export(parser.parse_args().batch.resolve())
