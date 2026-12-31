"""Run gem5 with one immutable receipt and scratch directory per launch."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

from archive_io import archive_file, digest, now, reserve, write_json
from plan import BATCH, PROJECT, ROOT, V41, arguments, mains, historical

REFERENCE = V41
plan = mains

def official(target):
    name = target if isinstance(target, str) else target.name
    for folder in sorted((BATCH / "runs" / name).glob("attempt-*"), reverse=True):
        path = folder / "receipt.json"
        if path.exists():
            receipt = json.loads(path.read_text())
            if receipt.get("exit") == 0 and receipt.get("archive") == "verified":
                return folder
    return None

def launch(case, retry=False):
    reserve()
    if official(case) is not None and not retry:
        return 0
    case_dir = BATCH / "runs" / case.name
    case_dir.mkdir(parents=True, exist_ok=True)
    number = max((int(p.name.split("-")[-1]) for p in case_dir.glob("attempt-*")), default=0) + 1
    public = case_dir / f"attempt-{number:02d}"
    public.mkdir()
    local = ROOT / "runs" / case.name / public.name
    local.mkdir(parents=True)
    argv = arguments(case, local)
    env = os.environ.copy()
    env.update(PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", TZ="Asia/Shanghai",
               PYTHONPATH=os.pathsep.join(map(str, (BATCH, PROJECT))))
    receipt = dict(case=case.name, input=case.input, mode=case.mode, kind=case.kind, attempt=public.name,
                   cwd=str(local), argv=argv, started=now(), pythonpath=env["PYTHONPATH"])
    write_json(public / "launch.json", receipt)
    (public / "command.txt").write_text(shlex.join(argv) + "\n")
    shutil.copyfile(argv[2], public / "system_used.py")
    print(receipt["started"], case.name, public.name, "start", flush=True)
    with (local / "simulation.log").open("wb") as output:
        proc = subprocess.run(argv, cwd=local, env=env, stdout=output, stderr=subprocess.STDOUT)
    receipt.update(exit=proc.returncode, ended=now(), path=public.relative_to(BATCH).as_posix())
    write_json(public / "status.json", receipt)
    try:
        receipt["raw"] = [archive_file(p, public / p.name) for p in sorted(local.iterdir()) if p.is_file()]
        receipt["archive"] = "verified"
    except Exception as error:
        receipt.update(archive="failed", archive_error=repr(error))
        write_json(public / "receipt.json", receipt)
        raise
    write_json(public / "receipt.json", receipt)
    print(receipt["ended"], case.name, public.name, f"exit={proc.returncode}", "archive=verified", flush=True)
    return proc.returncode

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case")
    parser.add_argument("--retry", action="store_true")
    args = parser.parse_args()
    case = next(c for c in mains() if c.name == args.case)
    assert not case.reuse
    raise SystemExit(launch(case, args.retry))
