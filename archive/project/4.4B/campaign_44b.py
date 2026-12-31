"""Run registered 4.4B main cases and verify completed evidence immediately."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback

from audit_cases import audit
from native_support import CORE,csv_rows,table
from pulse_44b import prefix
from runner_support import BATCH, now, official, run
from schedule import LAYOUTS, plan

def execute(case):
    if run(case):
        raise RuntimeError("Nonzero gem5 exit; see original attempt")
    folder=official(case)
    if not (folder/"audit.json").exists():
        audit(case)
    if case.kind=="B" and not (folder/"prefix_audit.csv").exists():
        prefix(case,folder)
    return dict(case=case.name,layout=case.layout,t=case.onset_us,arm=case.arm,status="PASS",
                recorded=now(),run=folder.relative_to(BATCH).as_posix())

def negative():
    all_rows=[]
    for l in LAYOUTS:
        c=next(c for c in plan() if c.layout==l and c.kind=="U")
        known=next(c for c in plan() if c.layout==l[0]+"Rn" and c.kind=="U")
        p,q=official(c),official(known)
        a,b=(csv_rows(x/"segments_100us.csv") for x in (p,q))
        diffs=0
        max_inst=max_cyc=max_other=0
        assert len(a)==len(b)==100
        for x,y in zip(a,b,strict=True):
            assert (x["begin"],x["end"])==(y["begin"],y["end"])
            assert x["gate_slots"]==y["gate_slots"]=="0"
            for i in range(4):
                for k in CORE:
                    v=abs(int(x[f"cpu{i}_{k}"])-int(y[f"cpu{i}_{k}"]))
                    diffs+=v!=0
                    if k=="inst":
                        max_inst=max(max_inst,v)
                    elif k=="cycles":
                        max_cyc=max(max_cyc,v)
                    else:
                        max_other=max(max_other,v)
        all_rows.append(dict(layout=l,ref_layout=known.layout,case=c.name,base_case=known.name,
            segments=100,cores=4,fields_per_core=len(CORE),diff_fields=diffs,max_inst_diff=max_inst,
            max_cycles_diff=max_cyc,max_other_diff=max_other,passed=int(diffs==0)))
    table(BATCH/"negative.csv",all_rows)
    assert all(r["passed"] for r in all_rows),all_rows

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("group",choices=("controls","pulse","all","case","negative"))
    parser.add_argument("--jobs",type=int,default=12)
    parser.add_argument("--case",action="append",default=[])
    args=parser.parse_args()
    assert 1<=args.jobs<=12
    if args.group=="negative":
        negative()
        return
    cases=[c for c in plan() if (args.group=="all" or
            (args.group=="controls" and c.kind!="B") or (args.group=="pulse" and c.kind=="B") or
            (args.group=="case" and c.name in args.case))]
    record={}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures={pool.submit(execute,c):c for c in cases}
        for f in as_completed(futures):
            c=futures[f]
            try:
                record[c.name]=f.result()
            except Exception as error:
                traceback.print_exception(error)
                record[c.name]=dict(case=c.name,layout=c.layout,t=c.onset_us,arm=c.arm,status="FAIL",
                    recorded=now(),run="")
            table(BATCH/f"progress-{args.group}.csv",[record[c.name] for c in cases if c.name in record])
    if any(r["status"]!="PASS" for r in record.values()):
        raise SystemExit("A primary case needs diagnosis; see preserved attempt")
    if args.group=="controls":
        negative()

if __name__=="__main__":
    main()
