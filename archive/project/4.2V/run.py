
"""Execute or resume only the frozen independent-input matrix."""
import argparse
import json
import os
import shlex
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import product
from pathlib import Path
from threading import Lock
from prepare import DIR, PROJECT, V41, V42, LOCAL, ORIGIN, GEM5, T, archived, write_csv

PRINT=Lock()
MODES=("fixed24","fixed28","fixed32","fixed36","fixed40","c1","c2","c3p4","c3p8")

@dataclass(frozen=True)
class Case:
    case:str
    kind:str
    mode:str
    seed:str
    layout:str
    hz:int
    segments:int

def plan(group):
    reg=[Case("regression-p500-c2","regression","c2","old","original",75,400)]
    probes=[Case(f"seed-{s}","seed-probe","probe",s,"",0,0) for s in ("a","b")]
    pre=reg+probes+[Case("clock-a-S-h75","clock-probe","cpu-only","a","S",75,12),
                    Case("clock-b-A-h90","clock-probe","fixed24","b","A",90,12)]
    calibration=[Case(f"cal-{s}","calibration","cpu-only",s,"calibration",75,100) for s in ("a","b")]
    coordinates=list(product(("a","b"),("S","A"),(75,90)))
    def point(kind, mode, seed, layout, hz):
        return Case(f"v-{seed}-{layout}-h{hz}-{mode}",kind,mode,seed,layout,hz,400)
    base=[point("baseline","cpu-only",*p) for p in coordinates]
    mix=[point("mixed",m,*p) for m in MODES for p in coordinates]
    return {"preflight":pre+calibration, "baselines":base, "mixed":mix, "main":base+mix,
            "all":pre+calibration+base+mix}[group]

def last(case):
    dirs=(DIR/"runs"/case).glob("attempt-*")
    return max(dirs)

def success(run,kind):
    evidence="observed-chain.u32le" if kind=="seed-probe" else "run.json"
    return (run/"status.txt").is_file() and (run/"status.txt").read_text().strip()=="0" and (run/evidence).is_file()

def official(case,kind):
    return max(p for p in (DIR/"runs"/case).glob("attempt-*") if success(p,kind))

def opt(args,flag,value):
    while flag in args:
        k=args.index(flag)
        del args[k:k+2]
    if value is not None:
        args.extend((flag,str(value)))

def command(e, local):
    if e.kind=="seed-probe":
        text=[str(GEM5),f"--outdir={local}",str(DIR/"probe_config.py"),
              "--binary",str(LOCAL/"inputs"/e.seed/"probe")]
        return text
    hist=archived(V42,"regression-p500-c2")
    original=shlex.split((hist/"command.txt").read_text())
    args=[str(GEM5),f"--outdir={local}",str(DIR/"system_blind.py"),*original[3:]]
    if e.kind=="regression":
        return args
    pure=e.mode=="cpu-only"
    calibrating=e.kind=="calibration"
    live=e.mode in ("c1","c2","c3p4","c3p8")
    options={
      "--binary":LOCAL/"inputs"/e.seed/"pointer_chase",
      "--binary-second":ORIGIN/"workload/phase5000" if calibrating else LOCAL/"inputs"/f"blind-{e.layout}",
      "--dynamic-phase-us":5000 if calibrating else 500,
      "--blind-first-cpu3-us":None if calibrating else 50 if e.layout=="S" else 300,
      "--dynamic-epoch-ns":25000000, "--mode":"cpu-only" if pure else "performance",
      "--roi-slices":e.segments, "--roi-ticks":e.segments*100_000_000,
      "--stream-fps":e.hz, "--feedback-max-period":68 if e.hz==75 else 56,
      "--budget-period":int(e.mode[5:]) if e.mode.startswith("fixed") else 24,
      "--feedback-baseline":official(f"cal-{e.seed}","calibration")/"stats.txt" if live else None,
      "--feedback-up-confirm":1 if e.mode=="c1" else 2 if live else None,
      "--feedback-severe-threshold":T if e.mode.startswith("c3") else None,
      "--feedback-severe-step":int(e.mode[-1]) if e.mode.startswith("c3") else None,
      "--feedback-severe-min-misses":None,"--budget-track":None}
    for flag,value in options.items():
        opt(args,flag,value)
    return args

def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")

def launch(entry, retry_cases):
    base=DIR/"runs"/entry.case
    base.mkdir(parents=True,exist_ok=True)
    prior=sorted(base.glob("attempt-*"))
    if prior and entry.case not in retry_cases and success(prior[-1],entry.kind):
        return prior[-1]
    number=f"attempt-{len(prior)+1:02}"
    dest=base/number
    dest.mkdir()
    local=LOCAL/"runs"/entry.case/number
    local.mkdir(parents=True)
    args=command(entry,local)
    shutil.copyfile(args[2],dest/"system_used.py")
    receipt=asdict(entry)|dict(attempt=number,argv=args,started=now(),local=str(local))
    record=lambda path:(dest/path).write_text(json.dumps(receipt,indent=2)+"\n")
    (dest/"command.txt").write_text(shlex.join(args)+"\n")
    record("launch.json")
    with PRINT:
        print(receipt["started"],"start",entry.case,number,flush=True)
    env=dict(os.environ,PYTHONPATH=str(PROJECT),PYTHONDONTWRITEBYTECODE="1")
    try:
        with (local/"simulation.log").open("w") as log:
            proc=subprocess.Popen(args,cwd=PROJECT,env=env,stdout=log,stderr=subprocess.STDOUT)
            receipt["pid"]=proc.pid
            record("launch.json")
            status=proc.wait()
    except OSError as err:
        status=126
        (dest/"launcher-error.txt").write_text(str(err)+"\n")
    for path in local.iterdir():
        if path.is_file():
            shutil.copy2(path,dest/path.name)
    receipt.update(ended=now(),exit_code=status)
    (dest/"status.txt").write_text(str(status)+"\n")
    record("receipt.json")
    with PRINT:
        print(receipt["ended"],"end",entry.case,number,f"exit={status}",flush=True)
    if not success(dest,entry.kind):
        raise RuntimeError(dest)
    return dest

def main():
    p=argparse.ArgumentParser()
    p.add_argument("group",choices=("preflight","baselines","mixed","main","all"))
    p.add_argument("--jobs",type=int,default=10)
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--retry-case",action="append",default=[])
    a=p.parse_args()
    write_csv(DIR/"plan.csv",[asdict(e) for e in plan("all")])
    chosen=[e for e in plan(a.group) if not a.case or e.case in a.case]
    assert chosen and (not a.case or set(a.case)=={e.case for e in chosen})
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        pending={pool.submit(launch,e,set(a.retry_case)):e.case for e in chosen}
        failed=[]
        for f in as_completed(pending):
            try:
                f.result()
            except Exception as exc:
                failed.append(pending[f])
                with PRINT:
                    print("failed",pending[f],repr(exc),flush=True)
    if failed:
        raise SystemExit(f"Failed: {failed}")

if __name__=="__main__":
    main()
