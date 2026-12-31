"""Launch missing registered cases and audit each completed original."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback

from audit_cases import audit
from native_support import table
from prefix_check import prefix
from runner_support import BATCH, now, official, run
from schedule import plan

PILOT={"D-b0-t0500","V-r1-t0400"}

def execute(case):
    if run(case):
        raise RuntimeError("Nonzero gem5 exit; see preserved attempt")
    folder=official(case)
    if not (folder/"audit.json").exists():
        audit(case)
    result=prefix(case,folder)
    return dict(case=case.name,input=case.input,t=case.onset_us,arm=case.arm,status="PASS",
                timestamp=now(),run=folder.relative_to(BATCH).as_posix(),prefix_shots=result["prefix_shots"],
                paused_new=result["paused_new"],residual=result["residual"])

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--jobs",default=12,type=int)
    p.add_argument("--pilot-audit",action="store_true")
    args=p.parse_args()
    assert 1<=args.jobs<=12
    target=plan()
    if args.pilot_audit:
        target=[c for c in target if c.name in PILOT]
        assert all(official(c) is not None for c in target)
    records={}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures={pool.submit(execute,c):c for c in target}
        for task in as_completed(futures):
            c=futures[task]
            try:
                records[c.name]=task.result()
            except Exception as e:
                traceback.print_exception(e)
                records[c.name]=dict(case=c.name,input=c.input,t=c.onset_us,arm=c.arm,status="FAIL",
                    timestamp=now(),run="",prefix_shots="",paused_new="",residual="")
            table(BATCH/("pilot_prefix.csv" if args.pilot_audit else "progress.csv"),
                 [records[c.name] for c in target if c.name in records])
    if any(r["status"]!="PASS" for r in records.values()):
        raise SystemExit("At least one case requires diagnosis; original receipts retained")

if __name__=="__main__":
    main()
