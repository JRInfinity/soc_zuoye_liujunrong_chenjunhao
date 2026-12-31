"""Run the locked 75 Hz /256-cycle Stage 1 matrix on the original gem5."""

import argparse
import hashlib
import os
import shlex
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from itertools import product
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_generalization import sha256
from scale_metrics import check

PHASE_BATCH = PROJECT / "runs/media-phase-generalization.public"
BASE = PROJECT / "runs/media-generalization.public/cases/baseline-f75-c0-cpu-only-w34000/attempt-01"
CALIBRATION = PROJECT / "runs/media-boundary.public/base-f75"
PHASES = {"original": 0, "half": 6_790_123}
POLICIES = ("rt", "guard1024")
EXPECTED = {
    ("half", "guard1024"): ("2a06aa43cd0d283f543ccc7ccd632bbe0a3747dfadcbc7cd6af1e2427488005d", 778640),
    ("half", "rt"): ("92844b5d467f6fd3a7e98edb252f9a65c5bc9db4f06244f1b57ecc15596b3a54", 849930),
    ("original", "guard1024"): ("35ef838e30f6ec45f9d6e256ffef4d2faab49c22c28994b0593dae60aabf8a56", 828628),
    ("original", "rt"): ("003986daadcdd0e71862b4761ac21c1439b14f166bcdbf194867c2b03c07a4cc", 690409),
}
GEM5_SHA = "87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e"
SLICES = 340


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def original(phase, policy):
    return PHASE_BATCH / f"cases/f75-c256-{phase}-{policy}/attempt-01"


def option(argv, flag):
    return [argv[i+1] for i, arg in enumerate(argv[:-1]) if arg == flag][-1]


def design(batch, scratch):
    check(all(successful(p) for p in (BASE, CALIBRATION)), "Missing CPU-only controls")
    check(info(BASE)["roi_slices"] == SLICES and info(CALIBRATION)["roi_slices"] == 20, "Wrong baseline duration")
    (batch/"tracks").mkdir(exist_ok=True)
    schedules, tracks, files = {}, [], set()
    for phase, policy in product(PHASES, POLICIES):
        ref = original(phase, policy)
        check(successful(ref), f"Missing original result: {ref}")
        command, data, cfg = command_from(ref), info(ref), configuration(ref)
        check(option(command, "--feedback-baseline") == str(CALIBRATION/"stats.txt") and
              option(command, "--feedback-max-period") == "68" and option(command, "--budget-period") == "24" and
              option(command, "--compute-cycles") == option(command, "--compute-cycles-second") == "256" and
              cfg["system.stream0"].getint("phase") == PHASES[phase] and cfg["system.stream1"].getint("phase") == 0 and
              not data["replay_periods"] and data["roi_slices"] == SLICES and data["roi_end"]-data["roi_start"] == SLICES*SLICE_TICKS,
              f"Source not locked: {ref}")
        periods = [r["period_cycles"] for r in data["feedback"]]
        raw = ",".join(map(str, periods)).encode("ascii")
        plan = list(opportunities(periods, data))
        digest, slots = hashlib.sha256(raw).hexdigest(), sum(r["expected_slots"] for r in plan)
        check(len(periods) == SLICES and periods[0] == 24 and 8 <= min(periods) <= max(periods) <= 68 and
              (digest, slots) == EXPECTED[phase, policy], f"Source tape or total changed: {ref}: {digest}, {slots}")
        (batch/"tracks"/f"{phase}-{policy}.txt").write_bytes(raw)
        atomic_csv(batch/"tracks"/f"{phase}-{policy}.csv", plan)
        schedules[phase, policy] = raw.decode("ascii")
        tracks.append(dict(phase=phase, track=policy, slices=len(periods), expected_slots=slots, sha256=digest, reference=str(ref)))
        files.update((Path(command[0]), *(Path(file) for file in data["binaries"]), *(ref/k for k in ("command.txt", "config.ini", "run.json")),
                      *(Path(option(command, arg)) for arg in ("--input", "--input-second"))))
    atomic_csv(batch/"track_hashes.csv", tracks)
    for control in (BASE, CALIBRATION):
        files.update(control/k for k in ("stats.txt", "command.txt", "config.ini", "run.json"))
    files.update(p for p in PROJECT.iterdir() if p.is_file() and p.suffix in (".py", ".sh", ".S"))
    files.update(p for p in (PROJECT/"npu").iterdir() if p.is_file())
    hashes = []
    for file in sorted(files):
        with file.open("rb") as stream:
            digest = sha256(stream)
        if file.name == "gem5.opt":
            check(digest == GEM5_SHA, f"gem5 SHA256 changed: {file}")
            version = subprocess.check_output([str(file), "--build-info"], text=True)
            (batch/"gem5_build_info.txt").write_text(version, encoding="utf-8")
        hashes.append(dict(path=str(file), bytes=file.stat().st_size, sha256=digest))
    atomic_csv(batch/"input_hashes.csv", hashes)
    refs = [dict(kind="cpu_only_34ms", path=str(BASE)), dict(kind="wait_calibration_2ms", path=str(CALIBRATION))]
    atomic_csv(batch/"baseline_refs.csv", refs)
    machine = batch/"machine.txt"
    if machine.exists():
        machine = batch/f"machine-resume-{scratch.name.rsplit('.', 1)[-1]}.txt"
    machine.write_text("Build metadata omitted.\n", encoding="utf-8")
    cases = []
    for stage in "ABCD":
        for phase in PHASES:
            for track in (("live",) if stage == "D" else POLICIES):
                policy = track if stage == "A" else next(p for p in POLICIES if p != track) if stage == "B" else "slack4"
                ref = original(phase, "guard1024" if policy == "slack4" else policy)
                cmd = command_from(ref)
                if policy == "slack4":
                    edit_option(cmd, "--media-guard-tail")
                if track != "live":
                    for flag in ("--feedback-baseline", "--feedback-max-period", "--replay-budget"):
                        edit_option(cmd, flag)
                    edit_option(cmd, "--budget-track", schedules[phase, track])
                name = f"D-{phase}-live-slack4" if stage == "D" else f"{stage}-{phase}-{track}-to-{policy}"
                record = dict(case=name, stage=stage, phase=phase, track=track, policy=policy, source=str(ref),
                              expected_slots=EXPECTED[phase, track][1] if track != "live" else "", status="queued",
                              run="", started="", ended="", error="")
                cases.append((record, cmd))
    check(len(cases) == 14, "Wrong Stage 1 matrix size")
    return cases


def launch(batch, scratch, row, template):
    root = batch/"cases"/row["case"]
    root.mkdir(parents=True, exist_ok=True)
    for prior in sorted(root.glob("attempt-*")):
        if successful(prior):
            return prior, (prior/"started.txt").read_text().strip(), (prior/"ended.txt").read_text().strip()
    number = len(list(root.glob("attempt-*")))+1
    label = f"attempt-{number:02d}"
    local, saved = scratch/row["case"]/label, root/label
    local.mkdir(parents=True)
    saved.mkdir()
    cmd = [f"--outdir={local}" if arg.startswith("--outdir=") else arg for arg in template]
    cwd = configuration(Path(row["source"]))["system.cpu0.workload"]["cwd"]
    started = now()
    for target in (local, saved):
        (target/"command.txt").write_text(shlex.join(cmd)+"\n", encoding="utf-8")
        (target/"cwd.txt").write_text(cwd+"\n", encoding="utf-8")
        (target/"started.txt").write_text(started+"\n", encoding="utf-8")
    print(f"START {row['case']} {started}", flush=True)
    code = -1
    try:
        with (local/"simulation.log").open("wb") as log:
            code = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False,
                                  env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1")).returncode
    except Exception as exc:
        (local/"failure.txt").write_text(f"Unable to execute: {exc}\n", encoding="utf-8")
        raise
    finally:
        ended = now()
        (local/"status.txt").write_text(f"exit_code={code}\n", encoding="utf-8")
        (local/"ended.txt").write_text(ended+"\n", encoding="utf-8")
        shutil.copytree(local, saved, dirs_exist_ok=True)
    if code != 0 or not successful(saved):
        reason = f"gem5 exited {code} or did not produce a complete ROI: {saved}"
        (saved/"failure.txt").write_text(reason+"\n", encoding="utf-8")
        raise ValueError(reason)
    return saved, started, ended


def execute(batch, jobs):
    scratch = Path(tempfile.mkdtemp(prefix="phase-reversal-stage1.", dir="/tmp"))
    check(shutil.disk_usage(scratch).free >= 6*2**30 and shutil.disk_usage(batch).free >= 6*2**30, "Not enough scratch or archive disk space")
    prior = batch/"manifest.csv"
    if prior.exists():
        previous = csv_rows(prior)
        check(len(previous) == 14 and all(r.get("stage") in ("A", "B", "C", "D") and r.get("phase") in PHASES and
              r.get("case", "").startswith(f"{r['stage']}-{r['phase']}-") for r in previous), f"Not a Stage 1 batch: {batch}")
        shutil.copy2(prior, batch/f"manifest-before-resume-{scratch.name.rsplit('.', 1)[-1]}.csv")
    else:
        check(all(p.is_file() and p.name.startswith("execute-") and p.suffix == ".log" for p in batch.iterdir()),
              f"Choose a new empty batch directory: {batch}")
    cases = design(batch, scratch)
    def export():
        atomic_csv(batch/"manifest.csv", [row for row, _ in cases])
    export()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        pending = {pool.submit(launch, batch, scratch, row, cmd): row for row, cmd in cases}
        for job in as_completed(pending):
            row = pending[job]
            try:
                path, start, end = job.result()
                row.update(status="complete", run=str(path), started=start, ended=end)
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            export()
            print(f"END {row['case']} {row['status']} {row['error']}", flush=True)
    check(all(row["status"] == "complete" for row, _ in cases), f"See failures in {batch/ 'manifest.csv'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", nargs="?", type=Path)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    check(1 <= args.jobs <= 10, "Use 1–10 workers")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="phase-reversal-stage1.", dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch, args.jobs)
