"""Execute the preregistered fixed-24/fixed-36 Stage 4A supplement."""

import argparse
import os
import shutil
import subprocess
import tempfile
from fractions import Fraction
from itertools import product
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_generalization import sha256
from phase_reversal_stage1 import BASE, CALIBRATION, GEM5_SHA, PHASES, POLICIES, now, option
from phase_reversal_stage4a import CAP, RATES, REGRESSION, STAGE3, phase_check, run_queue
from phase_reversal_stage4a_seed import persist, sha
from scale_metrics import check


STAGE4A = PROJECT/"runs/phase-reversal-stage4a.public"
SLICES = 340
STATIC_PERIODS = (24,36)
CONTROL_OPTIONS = ("--feedback-baseline", "--feedback-up-confirm", "--replay-budget", "--budget-track")


def history():
    stage3 = {r["case"]: r for r in csv_rows(STAGE3/"manifest.csv")}
    results3 = {r["case"]: r for r in csv_rows(STAGE3/"results.csv")}
    stage4 = {r["case"]: r for r in csv_rows(STAGE4A/"manifest.csv")}
    results4 = {r["case"]: r for r in csv_rows(STAGE4A/"results.csv")}
    check(len(results3) == 12 and len(results4) == 32 and all(r["passes"] == "1" for r in results4.values()),
          "Prerequisite batches did not pass acceptance")
    developed_slots = sum(int(r["slots"]) for r in results3.values() if r["mode"] == "confirm2")
    check(developed_slots == 3_927_737 and round(Fraction(136_000_000,4*developed_slots))*4 == 36,
          "The frozen static period does not reproduce its registered choice")
    for phase,policy in product(PHASES,POLICIES):
        names = [f"{m}-{phase}-{policy}" for m in ("confirm1","confirm2","fixed24")]
        key = dict(scope="development",fps=75,cycles=256,phase=phase,seed_index=0,policy=policy,cap=68,isp_delay_ps=PHASES[phase])
        yield key,[(stage3[n],results3[n]) for n in names],CALIBRATION,BASE
    for row in results4.values():
        if row["mode"] != "confirm1":
            continue
        arm = stage4[row["case"]]
        other = row["case"].removesuffix("confirm1")+"confirm2"
        key = {k: row[k] for k in ("scope","fps","cycles","phase","seed_index","policy","cap","isp_delay_ps")}
        for k in ("fps","cycles","seed_index","cap","isp_delay_ps"):
            key[k] = int(key[k])
        allow = RATES if key["scope"] == "holdout" else REGRESSION
        check(key["fps"] in allow and CAP[key["fps"]] == key["cap"] and arm["calibration"] == stage4[other]["calibration"] and
              arm["baseline"] == stage4[other]["baseline"], f"Bad matched Stage 4A reference: {row['case']}")
        yield key,[(arm,row),(stage4[other],results4[other])],Path(arm["calibration"]),Path(arm["baseline"])


def point_name(key):
    return "{scope}-f{fps}-c{cycles}-{phase}-s{seed_index}-{policy}".format(**key)


def design(config):
    for key,arms,cal,base in history():
        source = Path(arms[0][0]["run"])
        check(all(r["status"] == "complete" and successful(Path(r["run"])) for r,_ in arms) and
              successful(cal) and successful(base), f"Missing successful historical input: {source}")
        original = command_from(source)
        check(option(original,"--feedback-baseline") == str(cal/"stats.txt") and option(original,"--budget-period") == "24" and
              option(original,"--feedback-max-period") == str(key["cap"]), f"Wrong historical calibration or bound: {source}")
        point = point_name(key)
        for period in (36,) if key["scope"] == "development" else STATIC_PERIODS:
            cmd = original.copy()
            cmd[2] = str(config)
            for flag in CONTROL_OPTIONS:
                edit_option(cmd,flag)
            edit_option(cmd,"--budget-period",period)
            mode = f"fixed{period}"
            yield dict(case=f"{point}-{mode}",point=point,**key,mode=mode,fixed_period=period,roi_slices=SLICES,
                       source=str(source),calibration=str(cal),baseline=str(base),dependencies="",status="queued",run="",started="",ended="",error=""),cmd


def archive_inputs(batch,cases,config):
    refs = []
    files = {Path(__file__),config,STAGE3/"system_confirm.py",STAGE4A/"system_confirm.py",PROJECT/"system.py",
             PROJECT/"check_run.py",PROJECT/"matrices.py",STAGE3/"results.csv",STAGE4A/"results.csv"}
    inputs = set()
    for key,arms,cal,base in history():
        for row,prior in arms:
            path = Path(row["run"])
            refs.append(dict(point=point_name(key),**key,mode=prior["mode"],case=prior["case"],run=str(path),calibration=str(cal),baseline=str(base)))
            files.update(path/name for name in ("command.txt","config.ini","run.json"))
        for r in (cal,base):
            files.update(r/name for name in ("stats.txt","config.ini","run.json","command.txt"))
    binaries = {cmd[0] for _,cmd in cases}
    check(len(binaries) == 1, "Cannot mix gem5 binaries")
    gem5 = binaries.pop()
    files.add(Path(gem5))
    for _,cmd in cases:
        files.update(Path(option(cmd,k)) for k in ("--binary","--binary-second"))
        inputs.update(Path(option(cmd,k)) for k in ("--input","--input-second"))
    stored = batch/"inputs"
    stored.mkdir(exist_ok=True)
    matrix = []
    for path in sorted(inputs):
        data = path.read_bytes()
        check(len(data) == 768, f"Wrong matrices: {path}")
        digest = sha(data)
        copy = stored/f"{digest}.bin"
        persist(copy,data)
        files.update((path,copy))
        matrix.append(dict(original=str(path),copy=str(copy),sha256=digest))
    hashes = []
    for path in sorted(files):
        with path.open("rb") as stream:
            digest = sha256(stream)
        if str(path) == gem5:
            check(digest == GEM5_SHA,"The frozen gem5.opt did not match")
        hashes.append(dict(path=str(path),bytes=path.stat().st_size,sha256=digest))
    atomic_csv(batch/"input_hashes.csv",hashes)
    atomic_csv(batch/"historical_refs.csv",refs)
    atomic_csv(batch/"matrix_refs.csv",matrix)
    registration(batch)
    (batch/"gem5_build_info.txt").write_text(subprocess.check_output([gem5,"--build-info"],text=True),encoding="utf-8")


def registration(batch):
    developed = [r for r in csv_rows(STAGE3/"results.csv") if r["mode"] == "confirm2"]
    cycles = 34_000_000*len(developed)
    slots = sum(int(r["slots"]) for r in developed)
    check((cycles,slots) == (136_000_000,3_927_737),"The registered rate inputs changed")
    atomic_csv(batch/"registered_periods.csv",[dict(development_cases=len(developed),development_cycles=cycles,development_c2_slots=slots,
        cycles_per_slot=float(Fraction(cycles,slots)),round_to_multiple_of_cycles=4,selected_fixed_cycles=36,active_control_cycles=24)])


def execute(batch,jobs):
    phase_check()
    scratch = Path(tempfile.mkdtemp(prefix="phase-reversal-stage4a-static.",dir="/tmp"))
    manifest = batch/"manifest.csv"
    if manifest.exists():
        check(len(csv_rows(manifest)) == 36 and all(r["mode"] in ("fixed24","fixed36") for r in csv_rows(manifest)),"Not a Stage 4A static batch")
        nonce = scratch.name.rsplit('.',1)[-1]
        for f in (manifest,batch/"input_hashes.csv"):
            shutil.copy2(f,batch/f"{f.stem}-before-resume-{nonce}.csv")
    else:
        check(not any(batch.iterdir()),f"Use an empty output batch: {batch}")
    disks = [shutil.disk_usage(p).free for p in (scratch,batch)]
    check(min(disks) >= 14*2**30,"Insufficient scratch or archive space")
    config = batch/"system_confirm.py"
    persist(config,(STAGE3/"system_confirm.py").read_bytes())
    check(config.read_bytes() == (STAGE4A/"system_confirm.py").read_bytes(),"Stage 3 and 4A installed configs differ")
    cases = list(design(config))
    check(len(cases) == len({r["case"] for r,_ in cases}) == 36,"Wrong frozen matrix")
    archive_inputs(batch,cases,config)
    os.environ["PYTHONPATH"] = str(PROJECT)
    (batch/"run_environment.txt").write_text(f"PYTHONPATH={PROJECT}\nPYTHONDONTWRITEBYTECODE=1\n",encoding="utf-8")
    batch / f"machine-{scratch.name.rsplit('.', 1)[-1]}.txt".write_text("Build metadata omitted.\n", encoding="utf-8")
    run_queue(batch,scratch,cases,jobs)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("batch",nargs="?",type=Path)
    args.add_argument("--jobs",type=int,default=8)
    parsed = args.parse_args()
    check(1 <= parsed.jobs <= 10,"Use at most ten concurrent gem5 processes")
    batch = parsed.batch.resolve() if parsed.batch else Path(tempfile.mkdtemp(prefix="phase-reversal-stage4a-static.",dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}",flush=True)
    execute(batch,parsed.jobs)
