"""Launch the locked closed-loop confirmation study with a copied Python configuration."""

import argparse
import difflib
import hashlib
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import product
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_generalization import sha256
from phase_reversal_stage1 import BASE, CALIBRATION, GEM5_SHA, PHASES, POLICIES, launch, now, option, original
from phase_reversal_stage2 import audit_stage1
from scale_metrics import check


MODES = ("confirm1", "confirm2", "fixed24")
STAGE2 = PROJECT/"runs/phase-reversal-stage2.public"
PATCHES = (
    ('    parser.add_argument("--feedback-max-period", type=int, default=32)\n',
     '    parser.add_argument("--feedback-max-period", type=int, default=32)\n'
     '    parser.add_argument("--feedback-up-confirm", type=int, choices=(1, 2), default=1)\n'),
    ('        period = args.budget_period\n        feedback_stats = out / "stats.txt"\n',
     '        period = args.budget_period\n        high_wait_streak = 0\n        feedback_stats = out / "stats.txt"\n'),
    ('                next_period = period\n                if max(ratios) > 1.12:\n'
     '                    next_period = min(period + 4, args.feedback_max_period)\n                elif max(ratios) < 1.05:\n',
     '                max_wait = max(ratios)\n'
     '                high_wait_streak = high_wait_streak + 1 if max_wait > 1.12 else 0\n'
     '                next_period = period\n                if high_wait_streak >= args.feedback_up_confirm:\n'
     '                    next_period = min(period + 4, args.feedback_max_period)\n                elif max_wait < 1.05:\n'),
)


def audit_prior():
    audit_stage1()
    stage2 = csv_rows(STAGE2/"results.csv")
    check(len(stage2) == 8 and all(row["passes"] == "1" and row["isp_loss"] == row["display_loss"] == "0" for row in stage2),
          "Stage 2 failed acceptance")
    original_layout = [row for row in stage2 if row["layout"] == "original"]
    swapped = [row for row in stage2 if row["layout"] == "swapped"]
    for rows, expected in ((original_layout, (110, 109, 107, 102)), (swapped, (113, 112, 110, 105))):
        actual = tuple(sum(int(row[k]) for row in rows) for k in ("applied_up", "stream_up", "up_bursts", "isolated_bursts"))
        check(len(rows) == 4 and actual == expected, "Stage 2 feedback attribution changed")
    check(all(successful(path) for path in (BASE, CALIBRATION, *(original(h, p) for h, p in product(PHASES, POLICIES)))),
          "Locked baseline or release reference is missing")


def create_config(batch):
    source = PROJECT/"system.py"
    raw = source.read_bytes()
    recorded = next(row for row in csv_rows(STAGE2/"input_hashes.csv") if Path(row["path"]) == source)
    check(hashlib.sha256(raw).hexdigest() == recorded["sha256"], "Original system.py differs from Stage 2")
    before = source.read_text(encoding="utf-8")
    after = before
    for old, new in PATCHES:
        check(after.count(old) == 1, "Configuration feedback patch no longer applies exactly once")
        after = after.replace(old, new)
    dest = batch/"system_confirm.py"
    data = after.encode("utf-8")
    compile(data, str(dest), "exec")
    if dest.exists():
        check(dest.read_bytes() == data, f"Existing isolated configuration changed: {dest}")
    else:
        dest.write_bytes(data)
    diff = difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                fromfile="FinalProject/system.py", tofile="system_confirm.py")
    (batch/"system_confirm.diff").write_text("".join(diff), encoding="utf-8")
    return dest


def design(config):
    for mode, phase, policy in product(MODES, PHASES, POLICIES):
        ref = original(phase, policy)
        command = command_from(ref)
        check(Path(command[2]) == PROJECT/"system.py" and option(command, "--budget-period") == "24" and
              option(command, "--feedback-max-period") == "68" and option(command, "--feedback-baseline") == str(CALIBRATION/"stats.txt") and
              "--budget-track" not in command and "--replay-budget" not in command, f"Source command drifted: {ref}")
        command[2] = str(config)
        if mode == "confirm2":
            command.extend(("--feedback-up-confirm", "2"))
        elif mode == "fixed24":
            edit_option(command, "--feedback-baseline")
        yield dict(case=f"{mode}-{phase}-{policy}", phase=phase, policy=policy, mode=mode, source=str(ref),
                   status="queued", run="", started="", ended="", error=""), command


def record(batch, scratch, cases, config):
    binaries = {Path(cmd[0]) for _, cmd in cases}
    check(len(binaries) == 1, "Multiple simulator binaries in Stage 3")
    gem5 = binaries.pop()
    files = {gem5, config, PROJECT/"system.py", Path(__file__), PROJECT/"pointer_chase.S", PROJECT/"streaming.S", STAGE2/"results.csv"}
    for row, cmd in cases:
        files.update(Path(row["source"])/file for file in ("config.ini", "command.txt", "run.json"))
        files.update(Path(option(cmd, key)) for key in ("--binary", "--binary-second", "--input", "--input-second"))
    for ref in (BASE, CALIBRATION):
        files.update(ref/f for f in ("command.txt", "run.json", "config.ini", "stats.txt"))
    hashes = []
    for path in sorted(files):
        with path.open("rb") as f:
            digest = sha256(f)
        if path == gem5:
            check(digest == GEM5_SHA, "The original gem5 binary changed")
        hashes.append(dict(path=str(path), bytes=path.stat().st_size, sha256=digest))
    atomic_csv(batch/"input_hashes.csv", hashes)
    atomic_csv(batch/"baseline_refs.csv", [dict(kind=kind, run=str(ref)) for kind, ref in (("wait_2ms", CALIBRATION), ("ipc_34ms", BASE))])
    (batch/"gem5_build_info.txt").write_text(subprocess.check_output([str(gem5), "--build-info"], text=True), encoding="utf-8")
    disk = [shutil.disk_usage(p).free for p in (scratch, batch)]
    check(min(disk) >= 6*2**30, "Stage 3 requires free scratch and archive disk space")
    batch / f"machine-{scratch.name.rsplit('.', 1)[-1]}.txt".write_text("Build metadata omitted.\n", encoding="utf-8")


def execute(batch, jobs):
    audit_prior()
    manifest = batch/"manifest.csv"
    scratch = Path(tempfile.mkdtemp(prefix="phase-reversal-stage3.", dir="/tmp"))
    if manifest.exists():
        rows = csv_rows(manifest)
        check({r["case"] for r in rows} == {f"{m}-{h}-{p}" for m, h, p in product(MODES, PHASES, POLICIES)},
              f"Not a Stage 3 batch: {batch}")
        suffix = scratch.name.rsplit('.', 1)[-1]
        shutil.copy2(manifest, batch/f"manifest-before-resume-{suffix}.csv")
        shutil.copy2(batch/"input_hashes.csv", batch/f"input_hashes-before-resume-{suffix}.csv")
    else:
        check(not any(batch.iterdir()), f"Choose an empty Stage 3 directory: {batch}")
    config = create_config(batch)
    cases = list(design(config))
    record(batch, scratch, cases, config)
    # gem5 starts the embedded interpreter with the isolated script directory.
    # Resolve the same project helper modules that system.py imports directly.
    os.environ["PYTHONPATH"] = str(PROJECT)
    (batch/"run_environment.txt").write_text(f"PYTHONPATH={PROJECT}\nPYTHONDONTWRITEBYTECODE=1\n", encoding="utf-8")
    def export():
        atomic_csv(manifest, [row for row, _ in cases])
    export()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {pool.submit(launch, batch, scratch, row, cmd): row for row, cmd in cases}
        for task in as_completed(tasks):
            row = tasks[task]
            try:
                run, start, end = task.result()
                row.update(status="complete", run=str(run), started=start, ended=end)
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            export()
            print(f"END {row['case']} {row['status']} {row['error']}", flush=True)
    check(all(row["status"] == "complete" for row, _ in cases), f"Review failures in {manifest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", nargs="?", type=Path)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    check(1 <= args.jobs <= 10, "Use 1 to 10 workers")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="phase-reversal-stage3.", dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch, args.jobs)
