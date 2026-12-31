"""Retain immutable attempt receipts and independently verified gzip outputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from plan import BATCH, PROJECT, ROOT, V41, arguments, mains, preflights, probes, historical
from archive_io import archive_file, digest, now, reserve, write_json

REFERENCE=V41
plan=mains


def official(case):
    name=case if isinstance(case,str) else case.name
    for folder in sorted((BATCH/"runs"/name).glob("attempt-*"),reverse=True):
        path=folder/"receipt.json"
        if path.exists():
            meta=json.loads(path.read_text())
            if meta.get("exit")==0 and meta.get("archive")=="verified":
                return folder
    return None


def launch(case,retry=False):
    reserve()
    if official(case) is not None and not retry:
        return 0
    folder=BATCH/"runs"/case.name
    folder.mkdir(parents=True,exist_ok=True)
    number=max((int(p.name.split("-")[-1]) for p in folder.glob("attempt-*")),default=0)+1
    public=folder/f"attempt-{number:02d}"
    public.mkdir()
    local=ROOT/"runs"/case.name/public.name
    local.mkdir(parents=True)
    argv=arguments(case,local)
    env=os.environ.copy()
    env.update(PYTHONDONTWRITEBYTECODE="1",LC_ALL="C",TZ="Asia/Shanghai",
               PYTHONPATH=os.pathsep.join((str(BATCH),str(PROJECT))))
    meta=dict(case=case.name,input=case.input,mode=case.mode,kind=case.kind,attempt=public.name,
              cwd=str(local),argv=argv,started=now(),pythonpath=env["PYTHONPATH"])
    write_json(public/"launch.json",meta)
    (public/"command.txt").write_text(shlex.join(argv)+"\n")
    shutil.copyfile(argv[2],public/"system_used.py")
    print(f"{meta['started']} {case.name} {public.name} start",flush=True)
    with (local/"simulation.log").open("wb") as output:
        proc=subprocess.Popen(argv,cwd=local,env=env,stdout=output,stderr=subprocess.STDOUT)
        meta['gem5_pid']=proc.pid
        write_json(public/"pid.json",dict(case=case.name,pid=proc.pid,started=meta['started']))
        print(now(),case.name,"gem5_pid",proc.pid,flush=True)
        rc=proc.wait()
    meta.update(exit=rc,ended=now(),path=public.relative_to(BATCH).as_posix())
    write_json(public/"status.json",meta)
    try:
        meta["raw"]=[archive_file(p,public/p.name) for p in sorted(local.iterdir()) if p.is_file()]
        meta["archive"]="verified"
    except Exception as error:
        meta.update(archive="failed",archive_error=repr(error))
        write_json(public/"receipt.json",meta)
        raise
    write_json(public/"receipt.json",meta)
    print(f"{meta['ended']} {case.name} {public.name} exit={rc} archive=verified",flush=True)
    return rc


def group(name,select):
    main=mains()
    if name=="checks":
        return [*preflights(),*probes()]
    if name=="pilot":
        return [x for x in main if x.input=="e75HDn"]
    if name=="main":
        return main
    if name=="baseline":
        return [x for x in main if x.mode=="cpu-only"]
    if name=="case":
        return [x for x in (*main,*preflights(),*probes()) if x.name in select]
    raise KeyError(name)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("group",choices=("checks","pilot","main","baseline","case"))
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--retry",action="store_true")
    p.add_argument("--jobs",type=int,default=12)
    a=p.parse_args()
    assert 1<=a.jobs<=12
    work=group(a.group,a.case)
    assert work
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        outcome=list(pool.map(lambda c:launch(c,a.retry),work))
    return int(any(outcome))


if __name__=="__main__":
    raise SystemExit(main())

