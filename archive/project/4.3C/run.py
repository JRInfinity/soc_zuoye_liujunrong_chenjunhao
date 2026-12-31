"""Launch frozen model in separate scratch/receipt directories."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

from plan import BATCH, PROJECT, ROOT, ONLINE, arguments, mains, preflights, historical

# Use the verified 4.3B archive primitives while changing this batch's
# attempt selection and argv generation.
from archive_io import archive_file, digest, now, reserve, write_json

REFERENCE=BATCH.parent/"4.1"

def plan():
    return mains()


def official(case):
    name=case if isinstance(case,str) else case.name
    for folder in sorted((BATCH/"runs"/name).glob("attempt-*"),reverse=True):
        path=folder/"receipt.json"
        if path.exists():
            x=json.loads(path.read_text())
            if x.get("exit")==0 and x.get("archive")=="verified":
                return folder
    return None


def launch(case,retry=False):
    reserve()
    saved=official(case)
    if saved is not None and not retry:
        return 0
    case_dir=BATCH/"runs"/case.name
    case_dir.mkdir(parents=True,exist_ok=True)
    number=max((int(p.name.split("-")[-1]) for p in case_dir.glob("attempt-*")),default=0)+1
    public=case_dir/f"attempt-{number:02d}"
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
        proc=subprocess.run(argv,cwd=local,env=env,stdout=output,stderr=subprocess.STDOUT)
    meta.update(exit=proc.returncode,ended=now(),path=public.relative_to(BATCH).as_posix())
    write_json(public/"status.json",meta)
    try:
        meta["raw"]=[archive_file(p,public/p.name) for p in sorted(local.iterdir()) if p.is_file()]
        meta["archive"]="verified"
    except Exception as error:
        meta.update(archive="failed",archive_error=repr(error))
        write_json(public/"receipt.json",meta)
        raise
    write_json(public/"receipt.json",meta)
    print(f"{meta['ended']} {case.name} {public.name} exit={proc.returncode} archive=verified",flush=True)
    return proc.returncode


def main():
    p=argparse.ArgumentParser()
    p.add_argument("group",choices=("preflight","baseline","pilot","main","replay","case"))
    p.add_argument("--case")
    p.add_argument("--retry",action="store_true")
    p.add_argument("--jobs",type=int,default=12)
    a=p.parse_args()
    assert 1<=a.jobs<=12
    if a.group=="preflight":
        work=preflights()
    elif a.group=="pilot":
        work=[c for c in mains() if c.name=="D5-hybrid"]
    elif a.group=="baseline":
        work=[c for c in mains() if not c.reuse and c.mode=="cpu-only"]
    elif a.group=="main":
        work=[c for c in mains() if not c.reuse and c.mode not in ("cpu-only","rd","rh")]
        priority={"demand":0,"hybrid":1,"alert":2}
        work.sort(key=lambda c:priority.get(c.mode,3))
    elif a.group=="replay":
        work=[c for c in mains() if c.mode in ("rd","rh")]
    else:
        work=[c for c in [*preflights(),*mains()] if c.name==a.case and not c.reuse]
    assert work
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        result=list(pool.map(lambda c:launch(c,a.retry),work))
    return int(any(result))


if __name__=="__main__":
    raise SystemExit(main())
