"""Post-hoc closed-loop ablation of the media sustainable-capacity limit."""

import argparse
import shutil
import tempfile
from pathlib import Path

from dram_forensics import command_from, run_batch
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_generalization import archive_baselines, sha256
from media_order_cross import GENERALIZATION
from scale_metrics import check

RATES = (60, 75, 90, 105, 120)
POLICIES = ("rt", "slack4", "guard1024")
ORIGINAL_CAP = 96
SLICES = 340
CLOCK_HZ = 1_000_000_000
LINES_PER_FRAME = 1080
REQUESTS_PER_LINE = 90


def capacity_cap(fps):
    return min(ORIGINAL_CAP, 4 * (CLOCK_HZ // (4 * 2 * REQUESTS_PER_LINE * LINES_PER_FRAME * fps)))


def label(fps, policy, cap):
    return f"f{fps}-c16-{policy}-cap{cap}" if policy != "cpu-only" else f"f{fps}-cpu-only"


def references():
    rows = csv_rows(GENERALIZATION / "manifest.csv")
    performance = {(int(r["fps"]), r["policy"]): Path(r["run"]) for r in rows
                   if r["stage"] == "multi" and r["policy"] in POLICIES and r["status"] == "complete"}
    baseline = {int(r["fps"]): Path(r["run"]) for r in rows if r["stage"] == "baseline" and
                int(r["slices"]) == SLICES and r["status"] == "complete"}
    check(set(performance) == {(f, p) for f in RATES[:-1] for p in POLICIES} and set(baseline) == set(RATES[:-1]),
          "Missing reference matrix")
    check(all(successful(p) for p in (*performance.values(), *baseline.values())), "Incomplete 34 ms reference")
    return performance, baseline


def replace(argv, flag, value):
    indices = [i for i, x in enumerate(argv) if x == flag]
    check(len(indices) == 1, f"Expected one existing {flag}")
    argv[indices[0] + 1] = str(value)


def execute(batch, jobs):
    check([capacity_cap(f) for f in RATES] == [84, 68, 56, 48, 40], "Unexpected analytic limits")
    check(shutil.disk_usage(batch).free >= 8 * 2**30, "Insufficient free space for raw stats")
    performance, bases = references()
    calibration = archive_baselines(20)
    check(all(successful(calibration[f]) for f in RATES), "Missing 2 ms feedback calibration")
    version = (GENERALIZATION / "version.txt").read_text(encoding="utf-8")
    binary = Path(version.splitlines()[0].removeprefix("binary="))
    with binary.open("rb") as stream:
        check(f"sha256={sha256(stream)}\n" in version, "Original gem5 binary checksum differs")
    (batch / "version.txt").write_text(version, encoding="utf-8")
    specs, plan = [], []

    def add(fps, policy, cap, source, reused):
        case = label(fps, policy, cap)
        plan.append(dict(case=case, fps=fps, policy=policy, cap=cap, origin="reused" if reused else "new",
                         source=str(source), calibration=str(calibration[fps]),
                         baseline=str(bases[fps]) if fps in bases else label(fps, "cpu-only", "")))
        if reused:
            return
        argv = command_from(source)
        check(Path(argv[0]) == binary and "--budget-track" not in argv and not any(s.startswith("--debug-") for s in argv),
              f"Unexpected original invocation: {source}")
        if fps == 120:
            replace(argv, "--stream-fps", fps)
        if policy != "cpu-only":
            check(argv[argv.index("--feedback-baseline") + 1] == str(calibration[min(fps, 105)] / "stats.txt") and
                  argv[argv.index("--feedback-max-period") + 1] == str(ORIGINAL_CAP), f"Wrong original controller: {source}")
            replace(argv, "--feedback-max-period", cap)
            if fps == 120:
                replace(argv, "--feedback-baseline", calibration[fps] / "stats.txt")
        specs.append((case, source, argv))

    # Start the mechanism check and CPU-only baseline before the other 34 ms simulations.
    add(75, "rt", capacity_cap(75), performance[75, "rt"], False)
    add(120, "cpu-only", "", bases[105], False)
    for fps in (75, 120, 60, 90, 105):
        for policy in POLICIES:
            source = performance[min(fps, 105), policy]
            add(fps, policy, ORIGINAL_CAP, source, fps != 120)
            if (fps, policy) != (75, "rt"):
                add(fps, policy, capacity_cap(fps), source, False)
    check(len(specs) == 19 and len(plan) == 31, "Wrong ablation matrix")
    atomic_csv(batch / "pairing.csv", plan)
    run_batch(batch, "cases", specs, jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=10)
    args = parser.parse_args()
    check(args.jobs > 0, "Use positive parallelism")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="media-feedback-cap.", dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch, args.jobs)
