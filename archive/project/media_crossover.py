"""Replay audited media experiment budgets and isolate one budget interval."""

import argparse
import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from scale_metrics import check

RATES = (75, 90)
POLICIES = ("slack", "slack-npu-rr")
INTERVALS = 170
ORIGINAL = PROJECT / "runs" / "media-boundary.public" / "long"
LOSS_FIELDS = ("stream0.overflowLines", "stream1.underflowLines")


@dataclass(frozen=True)
class Replay:
    actual_fps: int
    track_fps: int
    policy: str
    changed_slice: int = 0

    @property
    def name(self):
        suffix = "pulse40" if self.changed_slice else f"track{self.track_fps}"
        return f"f{self.actual_fps}-{self.policy}-{suffix}"

    @property
    def paired_run(self):
        return original(self.actual_fps, self.policy)

    @property
    def track_run(self):
        return original(self.track_fps, self.policy)


def original(fps, policy):
    return ORIGINAL / f"f{fps}-c16-{policy}"


def info(run):
    return json.loads((run / "run.json").read_text(encoding="utf-8"))


def first_loss(rows, fields=LOSS_FIELDS):
    return next((int(row["slice"]) for row in rows if any(int(row[key]) for key in fields)), None)


def opportunities(periods, run_info):
    clock = run_info["clock_period_ticks"]
    start = run_info["roi_start"]
    workbegin = run_info["workbegin"]
    step = periods[0] * clock
    # Applying a new period leaves the next scheduled event in place.
    next_slot = workbegin + ((start - workbegin) // step + 1) * step
    for index, period in enumerate(periods, 1):
        end = start + index * SLICE_TICKS
        spacing = period * clock
        slots = max(0, (end - next_slot) // spacing + 1)
        yield dict(slice=index, end_tick=end, period_cycles=period, expected_slots=slots)
        next_slot += slots * spacing


def create_plan(replay):
    track = csv_rows(replay.track_run / "boundary_intervals.csv")
    control = info(replay.track_run)
    periods = [int(row["period_cycles"]) for row in track]
    check(len(periods) == INTERVALS and periods[0] == 24 and
          periods == [row["period_cycles"] for row in control["feedback"]],
          f"Unverified recorded track: {replay.track_run}")
    plan = list(opportunities(periods, info(replay.paired_run)))
    check(all(p["expected_slots"] == int(row["slots"]) for p, row in zip(plan, track)),
          f"Recorded slot counters are inconsistent: {replay.track_run}")
    if replay.changed_slice:
        index = replay.changed_slice - 1
        check(periods[index] == 44, f"Expected a 44-cycle first miss: {replay.paired_run}")
        periods[index] = 40
        plan = list(opportunities(periods, info(replay.paired_run)))
    return plan


def replays(pulse):
    if pulse:
        return [Replay(75, 75, policy, first_loss(csv_rows(original(75, policy) / "boundary_intervals.csv")))
                for policy in POLICIES]
    return [Replay(actual, track, policy) for policy, actual, track in product(POLICIES, RATES, RATES)]


def simulate(root, replay):
    output = root / replay.name
    if successful(output):
        return
    check(not output.exists(), f"An incomplete attempt is preserved at {output}. Use a fresh batch to retry.")
    plan = create_plan(replay)
    atomic_csv(root / "plans" / f"{replay.name}.csv", plan)
    args = ["bash", str(PROJECT / "run_scale.sh"), replay.name, "4", "2", "performance", "24",
            "--streams", "isp,display", "--stream-fps", str(replay.actual_fps),
            "--roi-ticks", str(INTERVALS * SLICE_TICKS), "--roi-slices", str(INTERVALS),
            "--progress-stats", "--compute-cycles", "16", "--compute-cycles-second", "16",
            "--dma-policy", replay.policy, "--dma-service", "4us", "--stream-loss-trace",
            "--budget-track", ",".join(str(row["period_cycles"]) for row in plan)]
    if replay.actual_fps == 75:
        first = first_loss(csv_rows(original(75, replay.policy) / "boundary_intervals.csv"))
        line = (first - 1) * 81000 // 10000
        args += ["--stream-trace-first", str(line - 3), "--stream-trace-count", "24"]
    env = dict(os.environ, FINAL_SCALE_BATCH=str(root), PYTHONDONTWRITEBYTECODE="1")
    ran = subprocess.run(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         encoding="utf-8", errors="replace")
    if output.is_dir():
        (output / "runner.log").write_text(ran.stdout, encoding="utf-8")
    check(ran.returncode == 0 and successful(output), f"{replay.name} exited {ran.returncode}: {ran.stdout[-1200:]}")


def run_batch(root, pulse, jobs):
    if pulse:
        verified = csv_rows(root / "diagonal_checks.csv")
        check(len(verified) == 4 and all(r["match"] == "True" for r in verified),
              "Audit all four diagonal runs before launching the pulse")
    (root / "plans").mkdir(exist_ok=True)
    rows = {}
    for replay in replays(pulse):
        rows[replay] = dict(case=replay.name, actual_fps=replay.actual_fps, track_fps=replay.track_fps,
                            policy=replay.policy, changed_slice=replay.changed_slice, status="queued", error="")
    path = root / ("pulse_manifest.csv" if pulse else "cross_manifest.csv")
    atomic_csv(path, list(rows.values()))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {pool.submit(simulate, root, replay): replay for replay in rows}
        for job in as_completed(tasks):
            replay = tasks[job]
            try:
                job.result()
                rows[replay]["status"] = "complete"
            except Exception as exc:
                rows[replay].update(status="failed", error=str(exc))
            print(f"{replay.name}: {rows[replay]['status']} {rows[replay]['error']}", flush=True)
            atomic_csv(path, list(rows.values()))
    check(all(row["status"] == "complete" for row in rows.values()), f"See failures in {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("cross", "pulse"))
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    check(args.jobs > 0 and (args.batch is not None or args.stage == "cross"), "Provide a valid batch and job count")
    root = (args.batch.resolve() if args.batch
            else Path(tempfile.mkdtemp(prefix="media-crossover.", dir=PROJECT / "runs")))
    root.mkdir(exist_ok=True)
    print(f"batch={root}", flush=True)
    run_batch(root, args.stage == "pulse", args.jobs)
