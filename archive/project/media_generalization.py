"""Run the locked media guard validation without changing the simulator or archives."""

import argparse
import hashlib
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from media_boundary import CYCLES, FPS, PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_guard import run_command
from scale_metrics import check

ARCHIVE = PROJECT / "runs/media-boundary.public"
GUARD = PROJECT / "runs/media-guard.public"
POLICIES = ("rt", "slack4", "slack6", "guard1024")
MULTI_RATES = (60, 75, 90, 105)
DEV_RATES = (60, 75, 90)
HOLDOUTS = ((105, 16), (75, 256))


@dataclass(frozen=True)
class Case:
    stage: str
    fps: int
    cycles: int
    policy: str
    slices: int

    @property
    def name(self):
        name = f"{self.stage}-f{self.fps}-c{self.cycles}-{self.policy}"
        return f"{name}-w{self.slices * 100}" if self.stage == "baseline" else name


def originals(slices):
    path = ARCHIVE / ("results.csv" if slices == 20 else "long/results.csv")
    return {(int(row["fps"]), int(row["cycles"]), int(row["slices"]), row["policy"]): Path(row["run"])
            for row in csv_rows(path) if row["status"] == "complete"}


def archive_baselines(slices):
    path = ARCHIVE / ("baselines.csv" if slices == 20 else "long/baselines.csv")
    return {int(row["fps"]): Path(row["run"]) for row in csv_rows(path)
            if row["status"] == "complete" and int(row["slices"]) == slices}


def plan():
    screen_refs = originals(20)
    long_refs = originals(170)
    screen_base = archive_baselines(20)
    existing_bases = {(fps, count): path for count in (20, 170, 334)
                      for fps, path in archive_baselines(count).items()}
    check(set(screen_base) == set(FPS), "Original per-rate feedback baselines are incomplete")
    guard_refs = {(int(row["fps"]), {"g1024": "guard1024", "service6": "slack6"}[row["variant"]]): Path(row["run"])
                  for row in csv_rows(GUARD / "manifest.csv") if row["loop"] == "closed" and row["status"] == "complete"
                  and row["variant"] in ("g1024", "service6")}
    check(len(guard_refs) == 6, "Missing development long references")
    selected = [(int(row["fps"]), int(row["cycles"]), int(row["slices"]))
                for row in csv_rows(ARCHIVE / "long_selection.csv")]
    check(len(set(selected)) == 6, "Expected six unique archive long coordinates")
    rows = {}
    for fps, cycles in product(FPS, CYCLES):
        for policy, original in (("rt", "rt"), ("slack4", "slack"), ("guard1024", "")):
            rows[Case("screen", fps, cycles, policy, 20)] = screen_refs[fps, cycles, 20, original] if original else None
    for fps, cycles, slices in selected + [(f, c, 170) for f, c in HOLDOUTS]:
        controls = POLICIES if (fps, cycles) in HOLDOUTS or (fps in DEV_RATES and cycles == 16) else (
            "rt", "slack4", "guard1024")
        for policy in controls:
            source = (long_refs.get((fps, cycles, slices, {"rt": "rt", "slack4": "slack"}[policy]))
                      if policy in ("rt", "slack4") else guard_refs.get((fps, policy)) if cycles == 16 and slices == 170 else None)
            if (fps, cycles) not in HOLDOUTS and policy in ("rt", "slack4"):
                check(source is not None, f"Missing archived long control: {(fps, cycles, policy)}")
            rows[Case("long", fps, cycles, policy, slices)] = source
    for fps, policy in product(MULTI_RATES, POLICIES):
        rows[Case("multi", fps, 16, policy, 340)] = None
    for fps, slices in sorted({(case.fps, case.slices) for case in rows}):
        rows[Case("baseline", fps, 0, "cpu-only", slices)] = existing_bases.get((fps, slices))
    check(all(successful(run) for run in rows.values() if run), "A required archived run did not exit successfully")
    check(sum(run is None for case, run in rows.items() if case.stage == "screen") == 24,
          "The short screen must have 24 independent new guard runs")
    return rows


def launch(root, binary, case):
    start = time.monotonic()
    base = case.stage == "baseline"
    options = ["--streams", "isp,display", "--stream-fps", str(case.fps), "--roi-ticks", str(case.slices * SLICE_TICKS),
               "--roi-slices", str(case.slices), "--progress-stats"]
    if not base:
        options += ["--compute-cycles", str(case.cycles), "--compute-cycles-second", str(case.cycles),
                    "--dma-policy", "rt" if case.policy == "rt" else "slack", "--dma-service",
                    "6us" if case.policy == "slack6" else "4us", "--feedback-baseline",
                    str(archive_baselines(20)[case.fps] / "stats.txt"), "--feedback-max-period", "96", "--stream-loss-trace"]
        if case.policy == "guard1024":
            options += ["--media-guard-tail", "1024ns"]
    run = run_command(root, case.name, binary, 4, 2, "cpu-only" if base else "performance", options)
    return run, round(time.monotonic() - start, 2)


def execute(batch, jobs):
    binary = Path((GUARD / "gem5.txt").read_text().strip())
    check(binary.is_file(), f"Validated binary was lost: {binary}")
    result = subprocess.run([str(binary), "--build-info"], capture_output=True, text=True)
    with binary.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else sha256(source)
    published = [path.read_text().split()[0] for path in GUARD.glob("build.*/new.sha256")]
    check(digest in published, "Binary does not match the audited build checksum")
    version = result.stdout if result.returncode == 0 else next(
        line for line in (GUARD / "verification/functional-normal/attempt-01/simulation.log").read_text().splitlines()
        if line.startswith("gem5 version ")) + "\n"
    (batch / "version.txt").write_text(f"binary={binary}\nsha256={digest}\n{version}", encoding="utf-8")
    root = batch / "cases"
    root.mkdir(exist_ok=True)
    manifest = batch / "manifest.csv"
    rows = {case: dict(case=case.name, stage=case.stage, fps=case.fps, cycles=case.cycles, policy=case.policy,
                       slices=case.slices, window_us=case.slices * 100, origin="reused" if path else "new",
                       status="complete" if path else "pending", run=str(path) if path else "", wall_seconds="", error="")
            for case, path in plan().items()}
    atomic_csv(manifest, list(rows.values()))
    print(f"{sum(row['origin'] == 'new' for row in rows.values())} new runs including CPU-only baselines", flush=True)
    # Screens first. Longer jobs and their CPU-only pairs can run independently.
    order = {"screen": 0, "long": 1, "baseline": 2, "multi": 3}
    pending = sorted((case for case, row in rows.items() if row["status"] == "pending"), key=lambda case: order[case.stage])
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(launch, root, binary, case): case for case in pending}
        for future in as_completed(futures):
            case = futures[future]
            row = rows[case]
            try:
                run, wall = future.result()
                row.update(status="complete", run=str(run), wall_seconds=wall)
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            atomic_csv(manifest, list(rows.values()))
            print(f"{row['case']}/{row['window_us']}us: {row['status']} {row['error']}", flush=True)
    check(all(row["status"] == "complete" for row in rows.values()), f"See {manifest} for failures")


def sha256(source):
    digest = hashlib.sha256()
    for chunk in iter(lambda: source.read(1 << 20), b""):
        digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=10)
    args = parser.parse_args()
    check(args.jobs > 0, "Parallelism must be positive")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="media-generalization.", dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch, args.jobs)
