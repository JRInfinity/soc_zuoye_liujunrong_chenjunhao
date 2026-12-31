"""Run the Stage 1 common-RT-warmup supplement using the accepted Stage 4C executable."""

import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
from itertools import product
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_generalization import sha256
from phase_reversal_stage1 import BASE, CALIBRATION, EXPECTED, PHASES, POLICIES, SLICES, now, option, original
from phase_reversal_stage4a import run_queue
from phase_reversal_stage4a_seed import persist
from scale_metrics import check


STAGE1 = PROJECT/"runs/phase-reversal-stage1.public"
BUILD = PROJECT/"runs/phase-reversal-stage4c-p1.public"
NEW_SHA = "8821865f9603f188e1322e1d815bf7b9a1f47430f336f986fba8da8f16832816"
CONFIG_SHA = "8266569e5ab80b4a7d2902d7912ca4999087aef00c51e48b43e388b2eb5388de"
TARGETS = (*POLICIES,"slack4")
PREFIX = "phase-reversal-common-warmup."


def preflight(batch):
    delivery, = csv_rows(BUILD/"delivery.csv")
    binary = Path(delivery["new_gem5_wsl"])
    root = Path((BUILD/"isolated_root.txt").read_text().strip())
    check(binary == root/"gem5/build/RISCV/gem5.opt" and binary.resolve() == binary and
          delivery["version"] == "25.1.0.1" and delivery["new_gem5_sha256"] == NEW_SHA and delivery["old_hash_check"] == "1",
          "Unexpected construction or version from Stage 4C")
    with binary.open("rb") as f:
        check(sha256(f) == NEW_SHA,"Isolated executable bytes differ from accepted build")
    original_cfg = BUILD/"configs"/delivery["new_config"]
    payload = original_cfg.read_bytes()
    check(hashlib.sha256(payload).hexdigest() == CONFIG_SHA,"Isolated config has changed")
    config = batch/"system_common_warmup.py"
    persist(config,payload)
    control = csv_rows(BUILD/"warmup_short.csv")
    required = [r for r in control if r["required_match"] == "1"]
    check(len(required) == 8 and len(control) == 12 and all(r["same_rt_initial_state"] == r["pass_audit"] == "1" and r["next_offset_ps"] == "16000" for r in required),
          "Stage 4C warmup did not pass")
    func = csv_rows(BUILD/"functional_tiles.csv")
    expected = {"256":[15,15],"47":[4,0]}
    check(len(func) == 28 and all(r["errors"] == "0" for r in func) and
          all([int(r["early_writes"]) for r in func if r["case"] == f"func-new-asymmetric-c{cyc}-row"] == counts
              for cyc,counts in expected.items()),"Stage 4C numerical results were not accepted")
    reg = csv_rows(BUILD/"disabled_regression.csv")
    check(len(reg) == 6 and all(r["exact_simulation"] == "1" for r in reg),"Disabled regression failed")
    atomic_csv(batch/"preflight.csv",[dict(gem5_version=delivery["version"],binary_sha256=NEW_SHA,config_sha256=CONFIG_SHA,
                                              valid_functional_tiles=len(func),short_warmup_matches=len(required),disabled_short_matches=len(reg),
                                              build_reference=str(BUILD),calibration=str(CALIBRATION),cpu_only=str(BASE))])
    return binary,root/"gem5",config


def track_data(batch):
    (batch/"tracks").mkdir(exist_ok=True)
    result,cert = {},[]
    for phase,track in product(PHASES,POLICIES):
        ref = original(phase,track)
        data = info(ref)
        periods = [x["period_cycles"] for x in data["feedback"]]
        raw = ",".join(map(str,periods)).encode("ascii")
        plan = list(opportunities(periods,data))
        digest = hashlib.sha256(raw).hexdigest()
        slots = sum(r["expected_slots"] for r in plan)
        check((digest,slots) == EXPECTED[phase,track] and raw == (STAGE1/"tracks"/f"{phase}-{track}.txt").read_bytes() and
              data["roi_slices"] == SLICES and data["roi_end"]-data["roi_start"] == SLICES*SLICE_TICKS,
              f"Invalid Stage 1 interval archive: {ref}")
        persist(batch/"tracks"/f"{phase}-{track}.txt",raw)
        atomic_csv(batch/"tracks"/f"{phase}-{track}.csv",plan)
        cert.append(dict(phase=phase,track=track,sha256=digest,expected_slots=slots,source=str(ref)))
        result[phase,track] = raw.decode("ascii")
    atomic_csv(batch/"track_hashes.csv",cert)
    return result


def match_stage1(phase,track,policy):
    for entry in csv_rows(STAGE1/"manifest.csv"):
        if (entry["phase"],entry["track"],entry["policy"]) == (phase,track,policy):
            return Path(entry["run"])
    check(track == "live" and policy in POLICIES,"Stage 1 match missing")
    return original(phase,policy)


def specifications(binary,source,config,tracks):
    cases = []
    for phase in PHASES:
        for track,policy in product((*POLICIES,"live"),TARGETS):
            cases.append((phase,track,policy,"common"))
        cases.append((phase,"live","guard1024","native"))
    # Spend the first independent process slots on the four rollback sentinels.
    cases.sort(key=lambda x: not (x[1] == "live" and (x[2] == "rt" or x[3] == "native")))
    for phase,track,policy,warmup in cases:
        prior = match_stage1(phase,track,policy)
        check(successful(prior),f"Failed historical match: {prior}")
        argv = command_from(prior)
        check(option(argv,"--compute-cycles") == option(argv,"--compute-cycles-second") == "256" and
              option(argv,"--stream-fps") == "75" and option(argv,"--cpu-count") == "4" and
              option(argv,"--roi-slices") == "340" and option(argv,"--roi-ticks") == "34000000000" and
              option(argv,"--budget-period") == "24",f"Drift in command: {prior}")
        argv[0],argv[2] = str(binary),str(config)
        edit_option(argv,"--gem5-source",source)
        if track == "live":
            check(option(argv,"--feedback-baseline") == str(CALIBRATION/"stats.txt") and
                  option(argv,"--feedback-max-period") == "68" and "--budget-track" not in argv,
                  f"Invalid live reference: {prior}")
            edit_option(argv,"--feedback-up-confirm",1)
        else:
            check("--feedback-baseline" not in argv and option(argv,"--budget-track") == tracks[phase,track],f"Wrong replay source: {prior}")
        argv.append("--trace-warmup")
        if warmup == "common":
            argv.append("--unified-rt-warmup")
        yield dict(case=f"{phase}-{track}-to-{policy}-{warmup}",phase=phase,track=track,policy=policy,warmup=warmup,source=str(prior),
                   expected_slots=EXPECTED[phase,track][1] if track != "live" else "",dependencies="",status="queued",run="",started="",ended="",error=""),argv


def record_inputs(batch,cases,binary,config):
    source_set = {binary,config,Path(__file__),PROJECT/"check_run.py",PROJECT/"matrices.py",BUILD/"delivery.csv",BUILD/"warmup_short.csv",
                  BUILD/"functional_tiles.csv",BUILD/"disabled_regression.csv",STAGE1/"results.csv",STAGE1/"a_audit.csv",
                  PROJECT/"pointer_chase.S",PROJECT/"streaming.S"}
    for base in (BASE,CALIBRATION):
        check(successful(base),f"Missing CPU-only archive: {base}")
        source_set.update(base/p for p in ("command.txt","config.ini","run.json","stats.txt"))
    for e,cmd in cases:
        source_set.update(Path(e["source"])/p for p in ("config.ini","run.json","command.txt","stats.txt"))
        source_set.update(Path(option(cmd,p)) for p in ("--binary","--binary-second","--input","--input-second"))
    atomic_csv(batch/"reference_paths.csv",[dict(case=e["case"],reference=e["source"]) for e,_ in cases])
    fingerprints = []
    for file in sorted(source_set):
        if file == binary:
            digest = NEW_SHA
        else:
            with file.open("rb") as stream:
                digest = sha256(stream)
        fingerprints.append(dict(path=str(file),bytes=file.stat().st_size,sha256=digest))
    atomic_csv(batch/"input_hashes.csv",fingerprints)
    (batch/"gem5_build_info.txt").write_text(subprocess.check_output([str(binary),"--build-info"],text=True),encoding="utf-8")


def execute(batch,jobs):
    scratch = Path(tempfile.mkdtemp(prefix=PREFIX,dir="/tmp"))
    check(min(shutil.disk_usage(x).free for x in (scratch,batch)) >= 20*2**30,"Insufficient disk space")
    manifest = batch/"manifest.csv"
    if manifest.exists():
        check(len(csv_rows(manifest)) == 20,"Wrong resume batch")
        for file in (manifest,batch/"input_hashes.csv"):
            shutil.copy2(file,batch/f"{file.stem}-before-{scratch.name}.csv")
    else:
        check(not any(batch.iterdir()),"Use an empty batch directory")
    binary,source,config = preflight(batch)
    cases = list(specifications(binary,source,config,track_data(batch)))
    check(len(cases) == 20 and len({r["case"] for r,_ in cases}) == 20,"Matrix drift")
    os.environ["PYTHONPATH"] = str(PROJECT)
    check(subprocess.check_output(["python3","-c","import check_run; print(check_run.__file__)"],cwd=batch,text=True).strip() ==
          str(PROJECT/"check_run.py"),"The isolated config cannot import check_run")
    batch / f"machine-{scratch.name.rsplit('.', 1)[-1]}.txt".write_text("Build metadata omitted.\n", encoding="utf-8")
    # Publish the queued matrix before the expensive archival hashes. The runner
    # does not start until all inputs and references have been fingerprinted.
    atomic_csv(manifest,[e for e,_ in cases])
    record_inputs(batch,cases,binary,config)
    run_queue(batch,scratch,cases,jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",nargs="?",type=Path)
    parser.add_argument("--jobs",default=9,type=int)
    args = parser.parse_args()
    check(1 <= args.jobs <= 10,"Use at most ten processes")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix=PREFIX,dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}",flush=True)
    execute(batch,args.jobs)
