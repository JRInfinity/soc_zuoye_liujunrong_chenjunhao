"""Launch real processes and audit completed raw attempts in bounded workers."""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
import subprocess
import sys

from plan import BATCH,mains,preflights
from run import launch,now,official


def existing(case):
    path=official(case)
    return path is not None and (path/"audit.json").exists()


def audit(case):
    if existing(case):
        return 0
    return subprocess.run([sys.executable,"-B","audit_44c.py","case","--case",case.name,"--jobs","1"],
                          cwd=BATCH).returncode


def summarize():
    return subprocess.run([sys.executable,"-B","summarize_44c.py","--partial"],cwd=BATCH).returncode


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--jobs",type=int,default=12)
    ap.add_argument("--audit-jobs",type=int,default=2)
    arg=ap.parse_args()
    assert 1<=arg.jobs<=12 and 1<=arg.audit_jobs<=4
    assert all(existing(c) for c in preflights())
    assert (BATCH/"regression.csv").exists() and (BATCH/"seed_fingerprints.csv").exists()
    cases=mains()
    failures=[]
    scores=[]
    print(f"{now()} main verified preflight; {sum(existing(c) for c in cases)}/{len(cases)} main measurements already accepted",flush=True)
    with ThreadPoolExecutor(max_workers=arg.jobs) as simulators,ThreadPoolExecutor(max_workers=arg.audit_jobs) as assessors:
        pending={simulators.submit(launch,c):c for c in cases}
        for task in as_completed(pending):
            c=pending[task]
            try:
                rc=task.result()
            except Exception as err:
                print(f"{now()} {c.name} launch exception {err!r}",flush=True)
                failures.append(c.name)
                continue
            if rc:
                failures.append(c.name)
            else:
                scores.append((c,assessors.submit(audit,c)))
            launched=len(scores)+len(failures)
            if launched%14==0:
                done=sum(p.done() and not p.exception() and p.result()==0 for _,p in scores)
                print(f"{now()} processes ready {launched}/{len(cases)}, audit accepted {done}, errors {len(failures)}",flush=True)
                if done and summarize():
                    print(f"{now()} partial summary failed; archived originals kept",flush=True)
        for c,task in scores:
            if task.result()!=0:
                failures.append(c.name)
    if failures:
        print(f"{now()} failures={failures}",flush=True)
        return 1
    print(f"{now()} all {len(cases)} processes and independent per-case audits PASS",flush=True)
    return subprocess.run([sys.executable,"-B","summarize_44c.py"],cwd=BATCH).returncode


if __name__=="__main__":
    raise SystemExit(main())

