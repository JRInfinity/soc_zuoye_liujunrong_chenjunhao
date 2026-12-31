"""Run capped RT and guard on a preregistered grid of ISP raster phases."""

import argparse
import shutil
import tempfile
from itertools import product
from pathlib import Path

from dram_forensics import command_from, run_batch
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_feedback_cap import SLICES, capacity_cap, label, replace
from media_generalization import sha256
from media_order_cross import references
from media_phase import Case as PhaseCase
from scale_metrics import check

CAP_BATCH = PROJECT / "runs/media-feedback-cap.public"
PHASE_ARCHIVE = PROJECT / "runs/media-phase.public"
LOADS = ((75, 16), (105, 16), (120, 16), (75, 256))
POLICIES = ("rt", "guard1024")
PHASES = ("original", "align", "half")


def phase_ticks(fps, phase):
    return PhaseCase(fps, "slack", phase).phase


def replace_last(argv, option, value):
    index = max(i for i, item in enumerate(argv) if item == option)
    argv[index+1] = str(value)


def execute(batch, jobs):
    check(shutil.disk_usage(batch).free >= 8 * 2**30, "Insufficient free space for raw stats")
    cap_paths = {row["case"]: Path(row["run"]) for row in csv_rows(CAP_BATCH / "cases_manifest.csv") if row["status"] == "complete"}
    cap_results = {row["case"]: row for row in csv_rows(CAP_BATCH / "results.csv")}
    cap_pairing = {row["case"]: row for row in csv_rows(CAP_BATCH / "pairing.csv")}
    old_runs, baselines = references()
    archive_phases = csv_rows(PHASE_ARCHIVE / "manifest.csv")
    for entry in archive_phases:
        if entry["treatment"] in PHASES[1:]:
            check(entry["status"] == "complete" and int(entry["phase_ticks"]) == phase_ticks(int(entry["fps"]), entry["treatment"]),
                  f"Phase no longer agrees with the validated implementation: {entry['case']}")
    check({entry["treatment"] for entry in archive_phases} >= set(PHASES[1:]), "Missing phase implementation references")
    version = (CAP_BATCH / "version.txt").read_text(encoding="utf-8")
    binary = Path(version.splitlines()[0].removeprefix("binary="))
    with binary.open("rb") as stream:
        check(f"sha256={sha256(stream)}\n" in version, "Archived gem5 binary checksum differs")
    (batch / "version.txt").write_text(version, encoding="utf-8")

    specs, plan = [], []
    for (fps, cycles), phase, policy in product(LOADS, PHASES, POLICIES):
        cap = capacity_cap(fps)
        archived = label(fps, policy, cap)
        case = f"f{fps}-c{cycles}-{phase}-{policy}"
        delay = phase_ticks(fps, phase)
        check(archived in cap_results and successful(cap_paths[archived]), f"Unaudited original phase: {archived}")
        ref17 = old_runs[fps, cycles, 170, policy] if cycles == 256 else ""
        source = Path(ref17) if ref17 else cap_paths[archived]
        base = baselines[fps, SLICES] if fps != 120 else cap_paths["f120-cpu-only"]
        reused = cycles == 16 and phase == "original"
        check(successful(base) and successful(source), f"Missing paired reference: {case}")
        plan.append(dict(case=case, fps=fps, cycles=cycles, phase=phase, isp_phase_ticks=delay, policy=policy, cap=cap,
                         origin="reused" if reused else "new", source=str(source), baseline=str(base),
                         calibration=cap_pairing[archived]["calibration"], comparison17=str(ref17)))
        if reused:
            continue
        argv = command_from(source)
        check(Path(argv[0]) == binary and "--budget-track" not in argv and "--isp-phase" not in argv and
              "--display-phase" not in argv and not any(part.startswith("--debug-") for part in argv), f"Bad source command: {source}")
        if cycles == 256:
            replace(argv, "--feedback-max-period", cap)
            replace_last(argv, "--roi-ticks", SLICES * SLICE_TICKS)
            replace_last(argv, "--roi-slices", SLICES)
        if delay:
            ns, ps = divmod(delay, 1000)
            argv += ["--isp-phase", f"{ns}.{ps:03d}ns"]
        specs.append((case, source, argv))
    check(len(plan) == 24 and len(specs) == 18, "Incorrect case matrix")
    atomic_csv(batch / "pairing.csv", plan)
    run_batch(batch, "cases", specs, jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=10)
    args = parser.parse_args()
    check(args.jobs > 0, "Parallelism must be positive")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="media-phase-generalization.", dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch, args.jobs)
