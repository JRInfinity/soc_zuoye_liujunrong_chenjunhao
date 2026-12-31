"""Run paired CPU-only controls and four live simulations of the swapped layout."""

import argparse
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, Case, atomic_csv, configuration, csv_rows, successful
from media_crossover import info
from media_generalization import sha256
from phase_reversal_stage1 import BASE, CALIBRATION, GEM5_SHA, PHASES, POLICIES, launch, now, option, original
from scale_metrics import check


STAGE1 = PROJECT/"runs/phase-reversal-stage1.public"
CAL_CASE = "swapped-calibration-2ms"
BASE_CASE = "swapped-baseline-34ms"


def audit_stage1():
    matrix = csv_rows(STAGE1/"manifest.csv")
    a = csv_rows(STAGE1/"a_audit.csv")
    check(len(matrix) == 14 and all(row["status"] == "complete" for row in matrix) and len(a) == 4 and all(
        row["intervals"] == "340" and row["fields_with_gap"] == "63" and row["exit_code"] == "0" and
        row["expected_slots"] == row["actual_slots"] and all(row[key] == "1" for key in
        ("all_counts_match", "roi_timing_match", "warmup_and_endpoint_match", "delivery_match", "command_config_match"))
        for row in a), "Stage 1 failed acceptance")
    check(sum(int(r["passes"]) for r in csv_rows(STAGE1/"results.csv")) == 11, "Stage 1 joint-pass count changed")


def swapped_command(source):
    cmd = command_from(source)
    one, two = [option(cmd, key) for key in ("--binary", "--binary-second")]
    check(Path(one).name == "pointer_chase" and Path(two).name == "streaming", "Unexpected original layout")
    for key, value in (("--binary", two), ("--binary-second", one)):
        edit_option(cmd, key, value)
    return cmd


def design():
    configurations = {}
    for name, slices in ((CAL_CASE, 20), (BASE_CASE, 340)):
        cmd = swapped_command(BASE)
        for key, value in (("--roi-slices", slices), ("--roi-ticks", slices*100_000_000)):
            edit_option(cmd, key, value)
        configurations[name] = (dict(case=name, group="baseline", layout="swapped", phase="", policy="cpu-only",
                                     source=str(BASE), roi_slices=slices), cmd)
    for phase in PHASES:
        for policy in POLICIES:
            name, source = f"swapped-{phase}-{policy}", original(phase, policy)
            configurations[name] = (dict(case=name, group="mixed", layout="swapped", phase=phase, policy=policy,
                                         source=str(source), roi_slices=340), swapped_command(source))
    return configurations


def preflight(batch, configs, scratch):
    audit_stage1()
    original_short = info(CALIBRATION)
    check(all(successful(p) for p in (BASE, CALIBRATION)) and original_short["roi_slices"] == 20, "Missing original baselines")
    actual_bin = {Path(cmd[0]) for _, cmd in configs.values()}
    check(len(actual_bin) == 1, "Stage 2 would use different gem5 binaries")
    gem5 = actual_bin.pop()
    with gem5.open("rb") as stream:
        check(sha256(stream) == GEM5_SHA, "Unexpected gem5 SHA-256")
    files = {gem5, PROJECT/"system.py", PROJECT/"pointer_chase.S", PROJECT/"streaming.S", Path(__file__),
             STAGE1/"a_audit.csv", STAGE1/"results.csv"}
    for row, cmd in configs.values():
        source = Path(row["source"])
        check(successful(source), f"Invalid source: {source}")
        files.update(source/name for name in ("command.txt", "config.ini", "run.json"))
        files.update(Path(option(cmd, key)) for key in ("--binary", "--binary-second", "--input", "--input-second"))
    for control in (BASE, CALIBRATION):
        files.update(control/name for name in ("config.ini", "run.json", "stats.txt", "command.txt"))
    locked = []
    for path in sorted(files):
        with path.open("rb") as stream:
            locked.append(dict(path=str(path), bytes=path.stat().st_size, sha256=sha256(stream)))
    atomic_csv(batch/"input_hashes.csv", locked)
    (batch/"gem5_build_info.txt").write_text(subprocess.check_output([str(gem5), "--build-info"], text=True), encoding="utf-8")
    disk = shutil.disk_usage(scratch).free, shutil.disk_usage(batch).free
    check(min(disk) >= 4*2**30, "Not enough scratch and archive disk space")
    batch / f"machine-{scratch.name.rsplit('.', 1)[-1]}.txt".write_text("Build metadata omitted.\n", encoding="utf-8")


def launch_group(batch, scratch, entries, specs, names):
    path = batch/"manifest.csv"
    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        pending = {pool.submit(launch, batch, scratch, entries[name], specs[name][1]): name for name in names}
        for result in as_completed(pending):
            row = entries[pending[result]]
            try:
                run, start, end = result.result()
                row.update(status="complete", run=str(run), started=start, ended=end)
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            atomic_csv(path, entries.values())
            print(f"END {row['case']} {row['status']} {row['error']}", flush=True)
    check(all(entries[name]["status"] == "complete" for name in names), f"See failures in {path}")


def execute(batch):
    specs = design()
    manifest = batch/"manifest.csv"
    scratch = Path(tempfile.mkdtemp(prefix="phase-reversal-stage2.", dir="/tmp"))
    if manifest.exists():
        check({row["case"] for row in csv_rows(manifest)} == set(specs), f"Not a Stage 2 batch: {batch}")
        shutil.copy2(manifest, batch/f"manifest-before-resume-{scratch.name.rsplit('.', 1)[-1]}.csv")
    else:
        check(not any(batch.iterdir()), f"Choose an empty batch: {batch}")
    preflight(batch, specs, scratch)
    entries = {name: dict(row, status="queued", run="", started="", ended="", error="") for name, (row, _) in specs.items()}
    atomic_csv(manifest, entries.values())
    launch_group(batch, scratch, entries, specs, (CAL_CASE, BASE_CASE))
    for name, slices in ((CAL_CASE, 20), (BASE_CASE, 340)):
        run = Path(entries[name]["run"])
        data = configuration(run, Case(75, 0, "", slices))
        check(data["binaries"] == info(BASE)["binaries"][1::-1]*2, f"CPU-only calibration not swapped: {run}")
    for name, (row, cmd) in specs.items():
        if row["group"] == "mixed":
            edit_option(cmd, "--feedback-baseline", Path(entries[CAL_CASE]["run"])/"stats.txt")
    launch_group(batch, scratch, entries, specs, tuple(k for k, row in entries.items() if row["group"] == "mixed"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", nargs="?", type=Path)
    args = parser.parse_args()
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="phase-reversal-stage2.", dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch)
