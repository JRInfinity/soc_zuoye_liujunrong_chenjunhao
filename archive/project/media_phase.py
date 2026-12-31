"""Run fixed-track ISP phase and service-margin controls in a separate batch."""

import argparse
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import INTERVALS, POLICIES, RATES, Replay, create_plan
from scale_metrics import check

CROSS = PROJECT / "runs" / "media-crossover.public"
TICKS_S = 10**12
PREFILL = 50_000_000
HEIGHT = 1080
TREATMENTS = ("align", "half", "one-line")


@dataclass(frozen=True)
class Case:
    fps: int
    policy: str
    treatment: str

    @property
    def name(self):
        return f"f{self.fps}-{self.policy}-{self.treatment}"

    @property
    def ref(self):
        return CROSS / f"f{self.fps}-{self.policy}-track75"

    @property
    def line_ticks(self):
        return Fraction(TICKS_S, HEIGHT * self.fps)

    @property
    def phase(self):
        if self.treatment == "align":
            return round(PREFILL % self.line_ticks)
        if self.treatment == "half":
            return round((PREFILL - self.line_ticks / 2) % self.line_ticks)
        return round(self.line_ticks) if self.treatment == "one-line" else 0

    @property
    def service_us(self):
        return 6 if self.treatment == "service6" else 4


def cases():
    combinations = [(fps, policy) for policy in POLICIES for fps in RATES]
    return ([Case(fps, "slack", "service6") for fps in RATES] +
            [Case(fps, policy, kind) for kind in TREATMENTS for fps, policy in combinations])


def confirm_previous():
    names = set()
    for stage, total in (("cross", 8), ("pulse", 2)):
        manifest = csv_rows(CROSS / f"{stage}_manifest.csv")
        report = csv_rows(CROSS / f"{stage}_results.csv")
        check(len(manifest) == len(report) == total and
              {row["case"] for row in manifest} == {row["case"] for row in report},
              f"Previous {stage} is incomplete")
        for row in manifest:
            run = CROSS / row["case"]
            check(row["status"] == "complete" and successful(run) and row["case"] not in names and
                  len(csv_rows(run / "crossover_intervals.csv")) == INTERVALS, f"Unaudited reference: {run}")
            names.add(row["case"])
    diagonals = csv_rows(CROSS / "diagonal_checks.csv")
    check(len(diagonals) == 4 and all(row["match"] == "True" for row in diagonals), "Unaudited original replay")
    check(all(case.ref.name in names for case in cases()), "Missing phase reference")


def disk_plan(root):
    plans = {}
    for policy in POLICIES:
        first = create_plan(Replay(75, 75, policy))
        for fps in RATES:
            reference = CROSS / f"f{fps}-{policy}-track75"
            replay = csv_rows(reference / "crossover_intervals.csv")
            check(first == create_plan(Replay(fps, 75, policy)) and
                  [(row["slice"], row["period_cycles"], row["expected_slots"]) for row in first] ==
                  [(int(row["slice"]), int(row["period_cycles"]), int(row["slots"])) for row in replay],
                  f"Reference does not match the common track: {reference}")
        atomic_csv(root / f"{policy}-track75.csv", first)
        plans[policy] = [row["period_cycles"] for row in first]
    return plans


def run_case(parent, case, periods):
    directory = parent / case.name
    directory.mkdir(exist_ok=True)
    previous = sorted(directory.glob("attempt-*"))
    for prior in previous:
        if successful(prior):
            return str(prior)
    name = f"attempt-{len(previous) + 1:02d}"
    run = directory / name
    ns, ps = divmod(case.phase, 1000)
    command = ["bash", str(PROJECT / "run_scale.sh"), name, "4", "2", "performance", "24",
               "--streams", "isp,display", "--stream-fps", str(case.fps), "--stream-buffer", "3",
               "--stream-prefill", "50us", "--isp-phase", f"{ns}.{ps:03d}ns", "--display-phase", "0ns",
               "--roi-ticks", str(INTERVALS * SLICE_TICKS), "--roi-slices", str(INTERVALS), "--progress-stats",
               "--compute-cycles", "16", "--compute-cycles-second", "16", "--dma-policy", case.policy,
               "--dma-service", f"{case.service_us}us", "--stream-loss-trace",
               "--stream-trace-first", "0", "--stream-trace-count", "7",
               "--budget-track", ",".join(map(str, periods))]
    env = dict(os.environ, FINAL_SCALE_BATCH=str(directory), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            encoding="utf-8", errors="replace")
    run.mkdir(exist_ok=True)
    (run / "runner.log").write_text(result.stdout, encoding="utf-8")
    (run / "launcher-status.txt").write_text(f"exit_code={result.returncode}\n", encoding="utf-8")
    check(result.returncode == 0 and successful(run), f"{run} exited {result.returncode}: {result.stdout[-900:]}")
    return str(run)


def run_all(root, jobs):
    confirm_previous()
    plans = disk_plan(root)
    parent = root / "cases"
    parent.mkdir(exist_ok=True)
    rows = {case: dict(case=case.name, fps=case.fps, policy=case.policy, treatment=case.treatment,
                       phase_ticks=case.phase, service_us=case.service_us, reference=str(case.ref),
                       status="queued", run="", error="") for case in cases()}
    manifest = root / "manifest.csv"
    atomic_csv(manifest, list(rows.values()))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {pool.submit(run_case, parent, case, plans[case.policy]): case for case in rows}
        for future in as_completed(tasks):
            case = tasks[future]
            try:
                rows[case].update(status="complete", run=future.result())
            except Exception as exc:
                rows[case].update(status="failed", error=str(exc))
            print(f"{case.name}: {rows[case]['status']} {rows[case]['error']}", flush=True)
            atomic_csv(manifest, list(rows.values()))
    return all(row["status"] == "complete" for row in rows.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    check(args.jobs > 0, "Job count must be positive")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="media-phase.", dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    raise SystemExit(0 if run_all(batch, args.jobs) else 1)
