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

from prepare import DIR, EPOCH_NS, OLD, PROJECT

def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")

def option(args, flag, value):
    while flag in args:
        index=args.index(flag)
        del args[index:index+2]
    if value is not None:
        args.extend((flag,str(value)))

def plan(group):
    if group=="probes":
        return [("regression","regression",0,340),("probe-cpu","cpu-only",100,8),
                ("probe-mixed","fixed24",100,8),("calibration","cpu-only",5000,100)]
    return [(f"p{phase}-{mode}",mode,phase,400) for phase,mode in product(
        (5000,500,100),("cpu-only","fixed24","fixed36","c1","c2","fixed28","fixed32","fixed40"))]

def launch(case, mode, phase, slices):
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
    original=shlex.split((OLD/"command.txt").read_text())
    config=DIR/"system_dynamic.py"
    args=[str(sandbox/"sim/gem5.opt"),f"--outdir={local}",str(config),*original[3:]]
    opts={"--gem5-source":sandbox/"sim","--binary":sandbox/"workload/pointer_chase"}
    if mode!="regression":
        opts.update({"--binary-second":sandbox/"workload"/f"phase{phase}",
                     "--dynamic-phase-us":phase, "--dynamic-epoch-ns":EPOCH_NS,
                     "--roi-ticks":slices*100_000_000, "--roi-slices":slices,
                     "--mode":"cpu-only" if mode=="cpu-only" else "performance",
                     "--budget-period":int(mode[5:]) if mode.startswith("fixed") else 24,
                     "--feedback-baseline":None,"--feedback-up-confirm":None})
        if mode in ("c1","c2"):
            baseline=latest("calibration")
            assert (baseline/"status.txt").read_text().strip()=="0"
            opts.update({"--feedback-baseline":baseline/"stats.txt", "--feedback-up-confirm":int(mode[1])})
    else:
        opts["--binary-second"]=sandbox/"workload/streaming"
    for k,v in opts.items():
        option(args,k,v)
    shutil.copy2(config,dest/"system_used.py")
    started=now()
    receipt={"case":case,"mode":mode,"phase_us":phase,"slices":slices,"local":str(local),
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
    p.add_argument("group",choices=("probes","main"))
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
