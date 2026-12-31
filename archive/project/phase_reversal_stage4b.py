"""Run the registered, continuous 68 ms Phase 4B experiment in Linux."""

import argparse
import difflib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_generalization import sha256
from phase_reversal_stage1 import BASE, CALIBRATION, GEM5_SHA, PHASES, now, option
from phase_reversal_stage4a import STAGE3, run_queue
from phase_reversal_stage4a_seed import persist
from scale_metrics import check


SLICES = 680
BASE_CASE = "cpu-only"
PREFIX = "phase-reversal-stage4b."


def design(config):
    matches = csv_rows(STAGE3/"reference_match.csv")
    check(len(matches) == 4 and all(row["stats_match"] == row["endpoint_and_warmup_match"] == "1" for row in matches),
          "Stage 3 baseline reproduction did not pass")
    mixed = [r for r in csv_rows(STAGE3/"manifest.csv") if r["mode"] in ("confirm1", "confirm2")]
    check(len(mixed) == 8 and all(r["status"] == "complete" for r in mixed), "Incomplete Stage 3 mixed references")
    for row in [dict(case=BASE_CASE, phase="", policy="", mode="cpu-only", run=str(BASE)), *mixed]:
        source = Path(row["run"])
        check(successful(source) and successful(CALIBRATION), f"Prior run failed: {source}")
        cmd = command_from(source)
        check(option(cmd,"--roi-slices") == "340" and option(cmd,"--roi-ticks") == "34000000000" and
              option(cmd,"--cpu-count") == "4" and option(cmd,"--stream-fps") == "75", f"Source differs from design: {source}")
        if row["case"] != BASE_CASE:
            check(option(cmd,"--feedback-baseline") == str(CALIBRATION/"stats.txt") and
                  option(cmd,"--feedback-max-period") == "68" and option(cmd,"--budget-period") == "24" and
                  option(cmd,"--compute-cycles") == option(cmd,"--compute-cycles-second") == "256" and
                  Path(cmd[2]) == STAGE3/"system_confirm.py" and "--budget-track" not in cmd and "--replay-budget" not in cmd,
                  f"Unexpected Stage 3 command: {source}")
        cmd[2] = str(config)
        edit_option(cmd, "--roi-slices", SLICES)
        edit_option(cmd, "--roi-ticks", SLICES*SLICE_TICKS)
        yield dict(case=row["case"], phase=row["phase"], policy=row["policy"], mode=row["mode"], source=str(source),
                   calibration=str(CALIBRATION), roi_slices=SLICES, isp_delay_ps=PHASES.get(row["phase"],""),
                   dependencies="", status="queued", run="", started="", ended="", error=""), cmd


def provenance(batch, scratch, config, cases, jobs):
    gems = {Path(cmd[0]) for _,cmd in cases}
    check(len(gems) == 1, "A single original gem5 binary is required")
    gem5 = gems.pop()
    files = {gem5, config, STAGE3/"system_confirm.py", PROJECT/"system.py", PROJECT/"check_run.py", PROJECT/"matrices.py",
             PROJECT/"pointer_chase.S", PROJECT/"streaming.S", Path(__file__)}
    inputs = set()
    for row, cmd in cases:
        files.update(Path(row["source"])/name for name in ("stats.txt", "run.json", "config.ini", "command.txt"))
        files.update(Path(option(cmd, key)) for key in ("--binary", "--binary-second"))
        inputs.update(Path(option(cmd, key)) for key in ("--input", "--input-second"))
    files.update(CALIBRATION/name for name in ("stats.txt", "run.json", "config.ini", "command.txt"))
    (batch/"inputs").mkdir(exist_ok=True)
    matrix_refs = []
    for path in sorted(inputs):
        with path.open("rb") as f:
            digest = sha256(f)
        saved = batch/"inputs"/f"{digest}.bin"
        persist(saved, path.read_bytes())
        files.update((path,saved))
        matrix_refs.append(dict(source=str(path), copy=str(saved), sha256=digest))
    hashes = []
    for path in sorted(files):
        with path.open("rb") as f:
            digest = sha256(f)
        if path == gem5:
            check(digest == GEM5_SHA, "Original gem5.opt SHA-256 differs")
        hashes.append(dict(path=str(path), bytes=path.stat().st_size, sha256=digest))
    atomic_csv(batch/"input_hashes.csv", hashes)
    atomic_csv(batch/"matrix_refs.csv", matrix_refs)
    atomic_csv(batch/"baseline_refs.csv", [dict(kind=k, run=str(r)) for k,r in (("wait_2ms",CALIBRATION),("ipc_34ms",BASE))])
    (batch/"gem5_build_info.txt").write_text(subprocess.check_output([str(gem5),"--build-info"],text=True), encoding="utf-8")
    (batch/"run_environment.txt").write_text(f"PYTHONPATH={PROJECT}\nPYTHONDONTWRITEBYTECODE=1\n",encoding="utf-8")
    batch / f"machine-{scratch.name.rsplit('.', 1)[-1]}.txt".write_text("Build metadata omitted.\n", encoding="utf-8")


def execute(batch,jobs):
    scratch = Path(tempfile.mkdtemp(prefix=PREFIX,dir="/tmp"))
    check(min(shutil.disk_usage(p).free for p in (scratch,batch)) >= 16*2**30, "Insufficient disk space")
    manifest = batch/"manifest.csv"
    if manifest.exists():
        check(len(csv_rows(manifest)) == 9 and all(int(r["roi_slices"]) == SLICES for r in csv_rows(manifest)),"Different experiment batch")
        nonce = scratch.name.rsplit('.',1)[-1]
        for file in (manifest,batch/"input_hashes.csv"):
            shutil.copy2(file, batch/f"{file.stem}-before-resume-{nonce}.csv")
    else:
        check(not any(batch.iterdir()), "Use an empty output batch")
    config = batch/"system_confirm.py"
    persist(config, (STAGE3/"system_confirm.py").read_bytes())
    persist(batch/"system_confirm.diff", "".join(difflib.unified_diff((PROJECT/"system.py").read_text().splitlines(True),
            config.read_text().splitlines(True), fromfile="system.py", tofile="system_confirm.py")).encode())
    os.environ["PYTHONPATH"] = str(PROJECT)
    resolved = subprocess.check_output(["python3","-c","import check_run; print(check_run.__file__)"],cwd=batch,text=True).strip()
    check(Path(resolved) == PROJECT/"check_run.py", "Isolated config did not resolve the project check_run.py")
    cases = list(design(config))
    provenance(batch,scratch,config,cases,jobs)
    print(f"check_run={resolved}",flush=True)
    run_queue(batch,scratch,cases,jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",nargs="?",type=Path)
    parser.add_argument("--jobs",type=int,default=9)
    args = parser.parse_args()
    check(1 <= args.jobs <= 9,"Use at most nine concurrent processes")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix=PREFIX,dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}",flush=True)
    execute(batch,args.jobs)
