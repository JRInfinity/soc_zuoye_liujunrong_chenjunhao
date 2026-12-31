"""Reproduce targeted DRAM and budget-replay cases without touching their references."""

import argparse
import os
import shlex
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, successful
from media_crossover import ORIGINAL, info
from media_guard_metrics import counter_blocks, feedback_track
from media_phase import CROSS
from scale_metrics import check

GUARD_ROOT = PROJECT / "runs" / "media-guard.public"
CLOSED = {"service4": ORIGINAL / "f90-c16-slack",
          "g512": GUARD_ROOT / "cases/closed-f90-original-g512/attempt-01"}
ARCHIVED_DIAGONAL = CROSS / "f90-slack-track90"


@dataclass(frozen=True)
class Target:
    reference: Path
    line: int
    deadline: int
    accept: int
    intervals: int

    @property
    def name(self):
        return self.reference.name


TARGETS = (
    Target(CROSS / "f75-slack-track75", 381, 23211193383, 23210816000, 48),
    Target(CROSS / "f75-slack-pulse40", 381, 23211193383, 23210433000, 48),
    Target(CROSS / "f75-slack-npu-rr-track75", 270, 21840823013, 21840473000, 34),
    Target(CROSS / "f75-slack-npu-rr-pulse40", 270, 21840823013, 21840072000, 34),
)


def archives():
    for path in (*CLOSED.values(), ARCHIVED_DIAGONAL, *(target.reference for target in TARGETS)):
        check(successful(path), f"Archive incomplete: {path}")


def periods(path):
    data = info(path)
    return [row["period_cycles"] for row in data["feedback"]] if data["feedback"] else data["replay_periods"]


def feedback_plans():
    from media_guard import Case

    return {key: feedback_track(Case("closed", 90, "original", key), path, info(path), counter_blocks(path))
            for key, path in CLOSED.items()}


def command_from(reference):
    return shlex.split((reference / "command.txt").read_text(encoding="utf-8"))


def edit_option(argv, key, value=None):
    # The scale runner supplies defaults before the experiment overrides.
    matches = [i for i, item in enumerate(argv) if item == key]
    for index in reversed(matches):
        del argv[index:index + 2]
    if value is not None:
        argv.extend((key, str(value)))


def with_track(argv, track):
    for flag in ("--feedback-baseline", "--feedback-max-period"):
        edit_option(argv, flag)
    edit_option(argv, "--budget-track", ",".join(map(str, track)))
    return argv


def perf_specs(binary):
    specs = []
    for variant, tape in (("g512", "g512"), ("service4", "g512"), ("g512", "service4")):
        ref = CLOSED[variant]
        command = with_track(command_from(ref), periods(CLOSED[tape]))
        if "--stream-loss-trace" not in command:
            command.append("--stream-loss-trace")
        command[0] = binary
        specs.append((f"f90-{variant}-on-{tape}", ref, command))
    for fps in (75, 90):
        ref = GUARD_ROOT / f"cases/open-f{fps}-align-g1024/attempt-01"
        check(successful(ref), f"Missing aligned guard configuration: {ref}")
        command = command_from(ref)
        edit_option(command, "--media-guard-tail")
        edit_option(command, "--dma-policy", "rt")
        command[0] = binary
        specs.append((f"f{fps}-align-rt", ref, command))
    return specs


def trace_specs(binary, flags):
    specs = []
    for target in TARGETS:
        argv = with_track(command_from(target.reference), periods(target.reference)[:target.intervals])
        edit_option(argv, "--roi-ticks", target.intervals * SLICE_TICKS)
        edit_option(argv, "--roi-slices", target.intervals)
        argv[0] = binary
        # Trace competing reads, writes and refresh around the identified packet.
        argv[2:2] = [f"--debug-flags={flags}", f"--debug-start={target.accept - 3_000_000}",
                     f"--debug-end={target.deadline + 1_500_000}", "--debug-file=dram.debug"]
        specs.append((target.name, target.reference, argv))
    return specs


def launch(root, name, template):
    case = root / name
    case.mkdir(exist_ok=True)
    attempts = sorted(case.glob("attempt-*"))
    for path in attempts:
        if successful(path):
            return path
    path = case / f"attempt-{len(attempts) + 1:02d}"
    path.mkdir()
    argv = [f"--outdir={path}" if part.startswith("--outdir=") else part for part in template]
    check(argv[1] == f"--outdir={path}", "No gem5 output redirection in reference command")
    (path / "command.txt").write_text(shlex.join(argv) + "\n", encoding="utf-8")
    with (path / "simulation.log").open("wb") as log:
        result = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    (path / "status.txt").write_text(f"exit_code={result.returncode}\n", encoding="utf-8")
    check(result.returncode == 0, f"gem5 failed: {path}")
    return path


def run_batch(batch, stage, specs, jobs):
    directory = batch / stage
    directory.mkdir(exist_ok=True)
    manifest = batch / f"{stage}_manifest.csv"
    rows = {name: dict(case=name, reference=str(ref), status="queued", run="", error="") for name, ref, _ in specs}
    atomic_csv(manifest, list(rows.values()))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {pool.submit(launch, directory, name, argv): name for name, _, argv in specs}
        for task in as_completed(tasks):
            row = rows[tasks[task]]
            try:
                row.update(status="complete", run=str(task.result()))
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            atomic_csv(manifest, list(rows.values()))
            print(f"{row['case']}: {row['status']} {row['error']}", flush=True)
    check(all(row["status"] == "complete" for row in rows.values()), f"See {manifest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("perf", "trace"))
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=5)
    parser.add_argument("--binary")
    parser.add_argument("--flags", default="MemCtrl,DRAM,DRAMState,PacketQueue,CoherentXBar,QOS")
    args = parser.parse_args()
    check(args.jobs > 0, "Specify positive parallelism")
    archives()
    root = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="dram-forensics.", dir=PROJECT / "runs"))
    root.mkdir(exist_ok=True)
    default = ((GUARD_ROOT / "gem5.txt").read_text().strip() if args.stage == "perf" else
               str(Path((GUARD_ROOT / "rollback.txt").read_text().strip()) / "gem5-before.opt"))
    binary = args.binary or default
    check(Path(binary).is_file(), f"Missing gem5 executable: {binary}")
    print(f"batch={root}", flush=True)
    if args.stage == "perf":
        for label, plan in feedback_plans().items():
            atomic_csv(root / f"feedback_{label}_track.csv", plan)
        run_batch(root, args.stage, perf_specs(binary), args.jobs)
    else:
        run_batch(root, args.stage, trace_specs(binary, args.flags), args.jobs)
