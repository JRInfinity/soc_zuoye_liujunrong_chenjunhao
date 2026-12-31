"""Run the Phase 4C part 1 short matrix. No 34 ms run is defined here."""

import argparse
import hashlib
import os
import shlex
import shutil
import struct
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import product
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, atomic_csv, csv_rows
from phase_reversal_stage1 import GEM5_SHA, PHASES, now, option
from phase_reversal_stage4a import STAGE3
from scale_metrics import check


HERE = Path(__file__).resolve().parent
OLD = ((Path("build-work").resolve() / "soc-final-build"))
OLD_BINARY = OLD / "media-guard-build.public/built.public/gem5.opt"
OLD_CONFIG = STAGE3 / "system_confirm.py"
DATASETS = ("identity", "asymmetric", "extrema")
CYCLES = (256, 47)
POLICIES = ("rt", "guard1024", "slack4")


def matrix_bytes(dataset):
    if dataset == "identity":
        functions = (lambda i,j: int(i == j), lambda i,j: 16*i+j-128, lambda i,j: 127-16*i-j)
    elif dataset == "asymmetric":
        functions = (lambda i,j: (31*i+17*j+13*i*j+101)%256-128, lambda i,j: (19*i+11*j+3*i*j+5)%256-128,
                     lambda i,j: (7*i+23*j+5*i*j+83)%256-128)
    else:
        by_column = lambda i,j: 127 if j%2 else -128
        functions = (by_column, lambda i,j: 127 if i%2 else -128, by_column)
    return struct.pack("<768b", *(f(i,j) for f in functions for i in range(16) for j in range(16)))


def inputs(batch):
    directory = batch/"matrices"
    directory.mkdir(exist_ok=True)
    result = {}
    for label in DATASETS:
        f = directory/f"{label}.bin"
        data = matrix_bytes(label)
        if f.exists():
            check(f.read_bytes() == data, f"Changed frozen matrix {f}")
        else:
            f.write_bytes(data)
        result[label] = f
    atomic_csv(batch/"matrices.csv", [dict(dataset=d,layout="W,X0,X1; row-major signed INT8",bytes=f.stat().st_size,
                                            sha256=hashlib.sha256(f.read_bytes()).hexdigest(),path=str(f)) for d,f in result.items()])
    return result


def define_runs(batch, version, matrices):
    isolated = Path((batch/"isolated_root.txt").read_text().strip())
    is_new = version == "new"
    simulator = Path((batch/"gem5.txt").read_text().strip()) if is_new else OLD_BINARY
    cfg = OLD_CONFIG
    if is_new:
        original = (HERE/"system_phase4c.py").read_bytes()
        config_root = batch/"configs"
        config_root.mkdir(exist_ok=True)
        cfg = config_root/f"system_phase4c.{hashlib.sha256(original).hexdigest()[:16]}.py"
        if cfg.exists():
            check(cfg.read_bytes() == original, f"Recorded configuration changed: {cfg}")
        else:
            cfg.write_bytes(original)
    source = (isolated if is_new else OLD)/"gem5"
    command = [str(simulator),"--outdir=ATTEMPT",str(cfg),"--gem5-source",str(source)]
    for dataset,cycles,granularity in product(DATASETS if is_new else ("asymmetric",), CYCLES, ("block","row") if is_new else ("block",)):
        mode = dict(dataset=dataset,cycles=cycles,granularity=granularity)
        args = ["--binary", str(OLD/"workload/idle"), "--input", str(matrices[dataset]), "--cpu-count","1","--npu-count","1",
                "--mode","functional","--compute-cycles",str(cycles),"--max-in-flight","8","--mechanism-stats"]
        if is_new:
            args.append("--phase4c-dma-trace")
            if granularity == "row":
                args.append("--row-output")
        yield case(f"func-{version}-{dataset}-c{cycles}-{granularity}", "functional", version, **mode), command+args
    if is_new:
        for cycles,granularity in product(CYCLES,("block","row")):
            args = ["--binary",str(OLD/"workload/pointer_chase"),"--input",str(matrices["asymmetric"]),"--cpu-count","1","--npu-count","1",
                    "--mode","performance","--compute-cycles",str(cycles),"--max-in-flight","8","--mechanism-stats","--phase4c-dma-trace",
                    "--wait-stats","--progress-stats","--roi-ticks","100000000","--roi-slices","1"]
            if granularity == "row":
                args.append("--row-output")
            yield case(f"reuse-c{cycles}-{granularity}","reuse",version,dataset="asymmetric",cycles=cycles,granularity=granularity), command+args
    prior = {r["case"]:Path(r["run"]) for r in csv_rows(STAGE3/"manifest.csv")}
    for phase,policy in product(PHASES,POLICIES):
        ref = "rt" if policy == "rt" else "guard1024"
        argv = command_from(prior[f"confirm1-{phase}-{ref}"])
        args = argv[5:]
        check(argv[3] == "--gem5-source" and option(argv,"--budget-period") == "24" and
              option(argv,"--compute-cycles") == option(argv,"--compute-cycles-second") == "256", f"Wrong Stage 3 command: {argv[2]}")
        edit_option(args,"--roi-ticks",500_000_000)
        edit_option(args,"--roi-slices",5)
        if policy == "slack4":
            edit_option(args,"--media-guard-tail")
        for unified in (False,True) if is_new else (False,):
            flags = ["--trace-warmup"] if is_new else []
            if unified:
                flags.append("--unified-rt-warmup")
            label = f"warm-{version}-{phase}-{policy}-{'on' if unified else 'off'}"
            yield case(label,"warmup",version,phase=phase,policy=policy,granularity="block",cycles=256,unified=int(unified)), command+args+flags


def case(name, group, version, dataset="", cycles=0, granularity="", phase="", policy="", unified=0):
    return dict(case=name,group=group,version=version,dataset=dataset,cycles=cycles,granularity=granularity,
                phase=phase,policy=policy,unified=unified,status="queued",run="",started="",ended="",error="")


def launch(batch,scratch,row,template):
    path = batch/"cases"/row["case"]
    path.mkdir(parents=True,exist_ok=True)
    for attempt in sorted(path.glob("attempt-*")):
        if (attempt/"status.txt").exists() and (attempt/"status.txt").read_text().strip() == "exit_code=0" and (attempt/"run.json").is_file():
            previous = command_from(attempt)
            if [previous[0],*previous[2:]] == [template[0],*template[2:]]:
                return attempt,(attempt/"started.txt").read_text().strip(),(attempt/"ended.txt").read_text().strip()
    attempt = path/f"attempt-{len(list(path.glob('attempt-*')))+1:02d}"
    isolate = scratch/row["case"]/attempt.name
    isolate.mkdir(parents=True)
    attempt.mkdir()
    argv = [template[0],f"--outdir={isolate}",*template[2:]]
    stamp = now()
    for dest in (attempt,isolate):
        (dest/"command.txt").write_text(shlex.join(argv)+"\n",encoding="utf-8")
        (dest/"cwd.txt").write_text(str(PROJECT)+"\n",encoding="utf-8")
        (dest/"started.txt").write_text(stamp+"\n",encoding="utf-8")
    print(f"START {row['case']} {stamp}",flush=True)
    status = -1
    try:
        env = dict(os.environ,PYTHONPATH=str(PROJECT),PYTHONDONTWRITEBYTECODE="1")
        with (isolate/"simulation.log").open("wb") as stream:
            status = subprocess.run(argv,cwd=PROJECT,env=env,stdout=stream,stderr=subprocess.STDOUT,check=False).returncode
    finally:
        end = now()
        (isolate/"status.txt").write_text(f"exit_code={status}\n",encoding="utf-8")
        (isolate/"ended.txt").write_text(end+"\n",encoding="utf-8")
        shutil.copytree(isolate,attempt,dirs_exist_ok=True)
    if status or not (attempt/"run.json").is_file():
        reason = f"gem5 exited {status} or missed run.json: {attempt}"
        (attempt/"failure.txt").write_text(reason+"\n",encoding="utf-8")
        raise RuntimeError(reason)
    return attempt,stamp,end


def run(batch,version,jobs):
    check(1 <= jobs <= 8, "At most 8 short jobs")
    scratch = Path(tempfile.mkdtemp(prefix="phase4c-p1-sim.",dir="/tmp"))
    matrix = inputs(batch)
    specs = list(define_runs(batch,version,matrix))
    manifest = batch/f"manifest-{version}.csv"
    if manifest.exists():
        shutil.copy2(manifest,batch/f"manifest-{version}-before-{scratch.name}.csv")
        shutil.copy2(batch/f"run_inputs-{version}.csv",batch/f"run_inputs-{version}-before-{scratch.name}.csv")
    raw = {k for _,c in specs for flag in ("--binary","--binary-second","--input","--input-second") if flag in c
           for k in (Path(option(c,flag)),)} | {Path(specs[0][1][0]),Path(specs[0][1][2]),PROJECT/"check_run.py",HERE/"run_cases.py"}
    fingerprints = []
    for f in sorted(raw):
        with f.open("rb") as stream:
            digest = hashlib.file_digest(stream,"sha256").hexdigest() if hasattr(hashlib,"file_digest") else digest_stream(stream)
        if f == OLD_BINARY:
            check(digest == GEM5_SHA,"Old gem5 binary changed")
        fingerprints.append(dict(path=str(f),bytes=f.stat().st_size,sha256=digest))
    atomic_csv(batch/f"run_inputs-{version}.csv",fingerprints)
    atomic_csv(manifest,[row for row,_ in specs])
    with ThreadPoolExecutor(max_workers=jobs) as workers:
        active = {workers.submit(launch,batch,scratch,row,cmd):row for row,cmd in specs}
        for task in as_completed(active):
            row = active[task]
            try:
                path,started,ended = task.result()
                row.update(status="complete",run=str(path),started=started,ended=ended)
            except Exception as exc:
                row.update(status="failed",error=str(exc))
            atomic_csv(manifest,[r for r,_ in specs])
            print(f"END {row['case']} {row['status']} {row['error']}",flush=True)
    check(all(r["status"] == "complete" for r,_ in specs),f"Review failed attempts in {manifest}")


def digest_stream(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(4*1024*1024), b""):
        h.update(chunk)
    return h.hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("version",choices=("old","new"))
    parser.add_argument("--jobs",type=int,default=6)
    cli = parser.parse_args()
    run(cli.batch.resolve(),cli.version,cli.jobs)
