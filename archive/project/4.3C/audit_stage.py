"""Independently audit available attempts and paired baseline negative controls."""
from concurrent.futures import ProcessPoolExecutor
import argparse
from pathlib import Path

from audit_native import CORE, validate
from audit_control import reconstruct
from native_support import csv_rows, table
from plan import BATCH, ONLINE, mains, preflights
from run import official,digest


def inspect(case):
    a=validate(case)
    if case.mode in ONLINE:
        reconstruct(case)
    return a


def negative():
    rows=[]
    for s in "cd":
        for l in "SA":
            ids=[f"{s}{l}{h}-cpu-only" for h in (75,90)]
            a,b=[official(c) for c in ids]
            assert a and b
            x,y=(csv_rows(r/"segments_100us.csv") for r in (a,b))
            k=[f"cpu{i}_{key}" for i in range(4) for key in CORE]
            assert len(x)==len(y)==400
            assert all((p["begin_tick"],p["end_tick"])==(q["begin_tick"],q["end_tick"]) and
                       all(p[n]==q[n] for n in k) for p,q in zip(x,y,strict=True))
            assert digest(a/"switches.tsv")==digest(b/"switches.tsv")
            rows.append(dict(seed=s,layout=l,reference75=ids[0],reference90=ids[1],snapshots=400,
                     cpu_fields=len(k),compared_values=400*len(k),different=0,
                     switches_sha256=digest(a/"switches.tsv")[1],dma_zero=1))
    table(BATCH/"baseline_negative_control.csv",rows)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("group",choices=("preflight","pilot","baseline","available","all"))
    p.add_argument("--jobs",type=int,default=4)
    a=p.parse_args()
    cases=[c for c in [*preflights(),*mains()] if not c.reuse and c.kind!="seed-probe"]
    if a.group=="preflight":
        chosen=[c for c in cases if c.kind!="main"]
    elif a.group=="pilot":
        chosen=[c for c in cases if c.name=="D5-hybrid"]
    elif a.group=="baseline":
        chosen=[c for c in cases if c.kind=="main" and c.mode=="cpu-only"]
    elif a.group=="available":
        chosen=[c for c in cases if official(c)]
    else:
        chosen=cases
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        results=list(pool.map(inspect,chosen))
    if a.group in ("baseline","all"):
        negative()
    table(BATCH/f"native_{a.group}.csv",results)


if __name__=="__main__":
    main()
