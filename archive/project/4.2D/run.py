"""Start, archive, and resume an independent dynamic-load batch."""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from itertools import product
from pathlib import Path

from prepare import DIR, PROJECT, T, read_csv, source_run

def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")

def option(args, flag, value):
    while flag in args:
        index=args.index(flag)
        del args[index:index+2]
    if value is not None:
        args.extend((flag,str(value)))

def plan(group):
    ref = [("regression-p500-c2", "c2", 500, 100)]
    baselines = [(f"p{phase}-s{sample}-cpu-only", "cpu-only", phase, sample)
                 for phase, sample in product((500, 100), (50, 200))]
    mods = ["c3p4", "c3p8", "c3ref"]
    if int(read_csv(DIR/"preregistration.csv")[0]["guard_required"]):
        mods.append("c3guard")
    alpha = [(f"p{phase}-s100-{mode}", mode, phase, 100)
             for phase, mode in product((5000, 500, 100), mods)]
    beta = [(f"p{phase}-s{sample}-{mode}", mode, phase, sample)
            for phase, sample, mode in product((500, 100), (50, 200), ("c2", "c3p4", "c3p8"))]
    return {"regression": ref, "main": baselines+alpha+beta, "all": ref+baselines+alpha+beta}[group]

def launch(case, mode, phase, sample):
    slices = 800 if sample == 50 else 400
    sandbox=Path((DIR/"build_root.txt").read_text().strip())
    base=DIR/"runs"/case
    base.mkdir(parents=True,exist_ok=True)
    prior=sorted(base.glob("attempt-*"))
    if prior and (prior[-1]/"status.txt").is_file() and (prior[-1]/"status.txt").read_text().strip()=="0" and (prior[-1]/"run.json").is_file():
        return prior[-1]
    number=f"attempt-{len(prior)+1:02d}"
    dest=base/number
    dest.mkdir()
    local=sandbox/"runs"/case/number
    local.mkdir(parents=True)
    original=shlex.split((source_run(f"p{phase}-c2")/"command.txt").read_text())
    config=DIR/"system_sample.py"
    args=[original[0], f"--outdir={local}", str(config), *original[3:]]
    opts={"--roi-slices": slices, "--feedback-sample-us": sample,
          "--mode": "cpu-only" if mode=="cpu-only" else "performance"}
    if mode=="cpu-only":
        opts.update({"--feedback-baseline": None, "--feedback-up-confirm": None})
    if mode.startswith("c3"):
        opts.update({"--feedback-severe-threshold": 1.30 if mode=="c3ref" else T,
                     "--feedback-severe-step": 4 if mode=="c3p4" else 8,
                     "--feedback-severe-min-misses": 32 if mode=="c3guard" else 0})
    for k,v in opts.items():
        option(args,k,v)
    shutil.copy2(config,dest/"system_used.py")
    started=now()
    receipt={"case":case,"mode":mode,"phase_us":phase,"sample_us":sample,"slices":slices,"local":str(local),
             "attempt":number,"started":started,"argv":args}
    (dest/"command.txt").write_text(shlex.join(args)+"\n")
    (dest/"launch.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(f"{started} start {case} {number}",flush=True)
    env=dict(os.environ,PYTHONPATH=str(PROJECT),PYTHONDONTWRITEBYTECODE="1")
    with (local/"simulation.log").open("w") as log:
        proc=subprocess.Popen(args,cwd=PROJECT,env=env,stdout=log,stderr=subprocess.STDOUT)
        receipt["pid"]=proc.pid
        (dest/"launch.json").write_text(json.dumps(receipt,indent=2)+"\n")
        status=proc.wait()
    for path in local.iterdir():
        if path.is_file():
            shutil.copy2(path,dest/path.name)
    (dest/"status.txt").write_text(str(status)+"\n")
    receipt.update(ended=now(),exit_code=status)
    (dest/"receipt.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(f"{receipt['ended']} end {case} {number} exit={status}",flush=True)
    if status or not (dest/"run.json").exists():
        raise RuntimeError(f"Simulation failed: {dest}")
    return dest

def latest(case):
    return sorted((DIR/"runs"/case).glob("attempt-*"))[-1]

def main():
    p=argparse.ArgumentParser()
    p.add_argument("group",choices=("regression","main"))
    p.add_argument("--jobs",type=int,default=6)
    p.add_argument("--case",action="append",help="Select specific cases")
    a=p.parse_args()
    chosen=[x for x in plan(a.group) if not a.case or x[0] in a.case]
    if not chosen or a.case and len(chosen)!=len(set(a.case)):
        p.error("Unknown case")
    chosen.sort(key=lambda case: case[1] in ("c1","c2"))
    failures=[]
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        tasks={pool.submit(launch,*x):x[0] for x in chosen}
        for future in as_completed(tasks):
            try:
                future.result()
            except Exception as exc:
                print(f"{tasks[future]}: {exc}",file=sys.stderr,flush=True)
                failures.append(tasks[future])
    if failures:
        raise SystemExit(f"Failed cases: {', '.join(failures)}")

if __name__=="__main__":
    main()
