"""Finite queue of the prespecified main/replay cases, with per-attempt review."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED,ThreadPoolExecutor,wait
import json
from pathlib import Path
import traceback
import subprocess
import time
import argparse

from audit_stage import inspect
from native_support import table
from plan import BATCH,mains
from run import launch,now,official


def worker(case):
    try:
        if launch(case):
            raise RuntimeError("gem5 exit; inspect receipt")
        result=inspect(case)
        return dict(case=case.name,status="PASS",ended=now(),path=result["path"],error="")
    except Exception as error:
        path=BATCH/"audit_failures"
        path.mkdir(exist_ok=True)
        target=path/f"{case.name}.{now().replace(':','-')}.log"
        target.write_text(traceback.format_exc())
        return dict(case=case.name,status="FAIL",ended=now(),path=str(target.relative_to(BATCH)),error=repr(error))


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--jobs",type=int,default=12)
    args=p.parse_args()
    assert 1<=args.jobs<=12
    all_cases=mains()
    pilot=official("D5-hybrid")
    assert pilot is not None and (pilot/"control_audit.json").is_file()
    baseline_audit=BATCH/"baseline_negative_control.csv"
    baseline_cases=[c for c in mains() if not c.reuse and c.mode=="cpu-only"]
    assert (BATCH/"native_preflight.csv").is_file()
    all_cases=[c for c in all_cases if not c.reuse and c.mode!="cpu-only"]
    replay={c.name:c for c in all_cases if c.mode in ("rd","rh")}
    queue=deque(sorted((c for c in all_cases if c.mode not in ("rd","rh")),
                       key=lambda c:{"demand":0,"hybrid":1,"alert":2}.get(c.mode,3)))
    outputs=[]
    started=[]
    running={}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        while queue or running:
            if not baseline_audit.is_file() and all(official(c) for c in baseline_cases):
                with (BATCH/"baseline-audit.log").open("w") as log:
                    subprocess.run(["bash","audit_stage.sh","baseline"],cwd=BATCH,
                                   stdout=log,stderr=subprocess.STDOUT,check=True)
            while queue and len(running)<args.jobs:
                case=next((c for c in queue if c.seed=="original" or baseline_audit.is_file()),None)
                if case is None:
                    break
                queue.remove(case)
                future=pool.submit(worker,case)
                running[future]=case
                started.append(case.name)
            if not running:
                if queue:
                    time.sleep(12)
                continue
            done,_=wait(running,timeout=15,return_when=FIRST_COMPLETED)
            for future in done:
                c=running.pop(future)
                row=future.result()
                outputs.append(row)
                if c.mode in ("demand","hybrid") and row["status"]=="PASS":
                    key=f"{c.input}-"+("rd" if c.mode=="demand" else "rh")
                    queue.appendleft(replay.pop(key))
                table(BATCH/"campaign_progress.csv",outputs)
                print(now(),len(outputs),"/",len(all_cases),row,flush=True)
    if replay:
        print("Blocked replay plans",sorted(replay),flush=True)
    assert len(started)==len(all_cases) and len(set(started))==len(started)
    return int(any(r["status"]!="PASS" for r in outputs))


if __name__=="__main__":
    raise SystemExit(main())
