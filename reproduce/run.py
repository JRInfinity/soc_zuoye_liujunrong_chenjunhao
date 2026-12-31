#!/usr/bin/env python3
"""Self-contained entry point for the 5.7F validation runs. Python 3.10+."""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import build
import score
from score import require

SMOKE = "K44-H0-XT275-H1-75"
ROLES = score.ROLES


def plan():
    require(build.sha(build.PLAN) == "7bb4ceeca7bd6888e5a1eab5395383cfa443b90e06c98015c05c92237bf651c7",
            "Unexpected experiment plan; use an LF checkout")
    records = list(map(json.loads, build.PLAN.read_text(encoding="utf-8").splitlines()))
    jobs = {r["case"]: r["argv"] for r in records}
    groups = {name.rsplit("-", 1)[0] for name in jobs}
    require(len(records) == len(jobs) == 144 and len(groups) == 24 and SMOKE in groups,
            "Unexpected cases")
    require(set(jobs) == {g+"-"+r for g in groups for r in ROLES}, "Incomplete policy pairing")
    guests = {r["target"] for r in build.build_entries()}
    for case, cmd in jobs.items():
        role = case.rsplit("-", 1)[1]
        system = {"Multi12": "activity_e", "Zero20": "activity_d", "P12": "activity_c"}.get(
            role, "direction_c")
        require(cmd[:3] == ["@GEM5@", "--outdir=@OUT@", "system_"+system+"_f.py"], case)
        require((build.CONFIG/cmd[2]).is_file(), case)
        cfg = {"--gem5-source": "@SRC@", "--mode": "cpu-only" if role == "U" else "performance",
               "--roi-slices": "400", "--roi-ticks": "40000000000", "--dynamic-epoch-ns": "30000000",
               "--budget-period": "24" if role == "U" else "40",
               "--stream-fps": case.split("-")[-2]}
        for key, value in cfg.items():
            require(cmd.count(key) == 1 and cmd[cmd.index(key)+1] == value, f"{case}: {key}")
        for flag in ("--binary", "--binary-second", "--cpu0-binary", "--input", "--input-second"):
            allowed = build.MATRICES if flag.startswith("--input") else guests
            require(cmd.count(flag) == 1 and cmd[cmd.index(flag)+1] in allowed, f"{case}: {flag}")
    return jobs


def command(work, folder, recipe):
    src = work/"gem5"
    argv = [str(src/build.OPT), "--outdir="+str(folder), str(build.CONFIG/recipe[2]), *recipe[3:]]
    argv[argv.index("--gem5-source")+1] = str(src)
    for flag in ("--input", "--input-second", "--binary", "--binary-second", "--cpu0-binary"):
        i = argv.index(flag)+1
        argv[i] = str(work/"inputs"/argv[i])
    return argv


def run_one(work, folder, case, recipe, fingerprint, keep):
    case_dir = folder/case
    case_dir.mkdir(exist_ok=True)
    dest = case_dir/"measured.json"
    if dest.exists():
        cached = json.loads(dest.read_bytes())
        require(cached["fingerprint"] == fingerprint and cached["case"] == case,
                f"Incompatible previous run: {case}. Select a new --work directory.")
        return cached, "resumed"
    # Keep failed attempts and the exact log. Only remove transient files created
    # by this invocation after the measurement has been saved atomically.
    tmp = Path(tempfile.mkdtemp(prefix="attempt-", dir=case_dir))
    argv = command(work, tmp, recipe)
    env = dict(os.environ, LC_ALL="C", TZ="Asia/Shanghai", PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=os.pathsep.join(map(str, (build.CONFIG, build.PROJECT))))
    env.pop("PYTHONOPTIMIZE", None)
    started = time.time()
    build.save(tmp/"argv.json", argv)
    with (tmp/"simulation.log").open("wb") as log:
        done = subprocess.run(argv, cwd=tmp, stdout=log, stderr=subprocess.STDOUT, env=env)
    require(done.returncode == 0, f"{case} gem5 exit {done.returncode}: {tmp/'simulation.log'}")
    try:
        result = score.extract(tmp, case)
        result.update(fingerprint=fingerprint, started=started, finished=time.time(),
                      probe_sha256=build.sha(tmp/"probe.jsonl"), argv=argv)
        build.save(dest, result)
    except Exception as err:
        raise RuntimeError(f"{case} output check failed ({tmp}): {err}") from err
    if not keep:
        shutil.rmtree(tmp)
    return result, "ran"


def select(jobs, suite):
    return {name: cmd for name, cmd in jobs.items()
            if suite == "full" or name.rsplit("-", 1)[0] == SMOKE}


def measure(work, jobs, suite, parallelism, keep):
    from fcntl import flock, LOCK_EX, LOCK_NB

    info = build.checked_build(work)
    folder = work/"cases"
    folder.mkdir(exist_ok=True)
    lock = (folder/"run.lock").open("a")
    flock(lock, LOCK_EX | LOCK_NB)
    stamp = hashlib.sha256(json.dumps([info["gem5"], info["inputs"], info["source_id"]],
                                      sort_keys=True).encode()).hexdigest()
    stop = threading.Event()
    def task(name, recipe):
        if stop.is_set():
            return None
        try:
            return run_one(work, folder, name, recipe, stamp, keep)
        except BaseException:
            stop.set()
            raise
    records = []
    with cf.ThreadPoolExecutor(parallelism) as pool:
        tasks = [pool.submit(task, case, recipe) for case, recipe in jobs.items()]
        for future in cf.as_completed(tasks):
            got = future.result()
            if got is None:
                continue
            rec, state = got
            records.append(rec)
            print(f"[{len(records)}/{len(jobs)}] {state} {rec['case']} "
                  f"{rec['finished']-rec['started']:.1f}s", flush=True)
    require(len(records) == len(jobs), "At least one job failed")
    out = work/suite
    out.mkdir(exist_ok=True)
    score.summarize(records, out)
    print("Measured results:", out)
    lock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "guests", "build", "run", "compare"))
    parser.add_argument("--work", type=Path, default=build.REPO/".gem5-run")
    parser.add_argument("--jobs", type=int, default=2, help="SCons jobs or concurrent simulations")
    parser.add_argument("--suite", choices=("smoke", "full"), default="smoke")
    parser.add_argument("--binutils", type=Path, help="Optional extracted binutils usr directory")
    parser.add_argument("--linker", choices=("bfd", "gold", "lld", "mold"))
    parser.add_argument("--upstream", default=build.UPSTREAM, help="Public gem5 Git origin or local Git mirror")
    parser.add_argument("--keep-raw", action="store_true", help="Keep all stats and diagnostic traces")
    args = parser.parse_args()
    require(sys.version_info >= (3, 10) and __debug__, "Use Python 3.10+ without -O")
    require(args.jobs > 0, "--jobs must be positive")
    all_jobs = plan()
    jobs = select(all_jobs, args.suite)
    work = args.work.resolve()
    tools = args.binutils.resolve() if args.binutils else None
    if args.action == "plan":
        with tempfile.TemporaryDirectory() as tmp:
            build.make_matrices(Path(tmp))
        print("PASS: 24 conditions, 144 commands, 9 assembly sources, 2 matrix hashes.")
    elif args.action == "guests":
        build.guests(work, tools)
    elif args.action == "build":
        build.build(work, args.jobs, tools, args.upstream, args.linker)
    elif args.action == "run":
        measure(work, jobs, args.suite, args.jobs, args.keep_raw)
    else:
        score.compare(work/args.suite, build.REPO/"results", set(jobs))


if __name__ == "__main__":
    main()
