"""Run 32 real feedback cases and 16 matched replays on the accepted Stage 4C binary."""

import argparse
import difflib
import hashlib
import os
import shutil
import tempfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import product
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_generalization import sha256
from phase_reversal_common_warmup import BUILD, preflight
from phase_reversal_stage1 import BASE, CALIBRATION, PHASES, POLICIES, SLICES, launch, now, option
from phase_reversal_stage4a import STAGE3
from phase_reversal_stage4a_seed import persist
from scale_metrics import check


PREFIX = "phase-reversal-stage4c-full."
CYCLES = (256,47)
GRANULARITIES = ("block","row")
LIVE = ("confirm1","confirm2")


def name(cycles,granularity,phase,policy,mode):
    return f"c{cycles}-{granularity}-{phase}-{policy}-{mode}"


def config_for_batch(batch,baseline):
    before = baseline.read_bytes().decode("utf-8")
    guard = "            if args.phase4c_dma_trace and not args.row_output:\n"
    check(before.count(guard) == 2,"Accepted configuration checkpoint hooks changed")
    after = before.replace(guard,"            if not args.row_output:\n")
    config = batch/"system_stage4c_full.py"
    persist(config,after.encode("utf-8"))
    diff = difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile="system_common_warmup.py",tofile=config.name)
    persist(batch/"observation_only.diff","".join(diff).encode("utf-8"))
    return config


def design(binary,source,config):
    manifest = {row["case"]:row for row in csv_rows(STAGE3/"manifest.csv")}
    points = list(product(CYCLES,PHASES,POLICIES))
    arms = [(c,"block",p,s,"confirm1") for c,p,s in points]
    arms += [(c,g,p,s,m) for c,p,s in points for g,m in product(GRANULARITIES,LIVE) if (g,m) != ("block","confirm1")]
    arms += [(c,g,p,s,"replay") for c,p,s in points for g in GRANULARITIES]
    for cycles,granularity,phase,policy,mode in arms:
        archive = manifest[f"{mode if mode in LIVE else 'confirm1'}-{phase}-{policy}"]
        old = Path(archive["run"])
        check(archive["status"] == "complete" and successful(old), f"Missing Stage 3 source: {old}")
        command = command_from(old)
        check(option(command,"--stream-fps") == "75" and option(command,"--cpu-count") == "4" and
              option(command,"--roi-slices") == "340" and option(command,"--roi-ticks") == "34000000000" and
              option(command,"--feedback-baseline") == str(CALIBRATION/"stats.txt") and
              option(command,"--feedback-max-period") == "68" and option(command,"--budget-period") == "24",f"Configuration drift: {old}")
        command[0],command[2] = str(binary),str(config)
        edit_option(command,"--gem5-source",source)
        edit_option(command,"--compute-cycles",cycles)
        edit_option(command,"--compute-cycles-second",cycles)
        if granularity == "row":
            command.append("--row-output")
        tape_source = ""
        if mode == "replay":
            for key in ("--feedback-baseline","--feedback-max-period","--feedback-up-confirm"):
                edit_option(command,key)
            tape_source = name(cycles,"block",phase,policy,"confirm1")
        else:
            edit_option(command,"--feedback-up-confirm",int(mode[-1]))
        yield dict(case=name(cycles,granularity,phase,policy,mode),cycles=cycles,granularity=granularity,phase=phase,policy=policy,
                   mode=mode,warmup="native",source=str(old),tape_source=tape_source,tape_sha256="",status="queued",run="",
                   started="",ended="",error=""),command


def note_tape(batch,parent):
    data = info(Path(parent["run"]))
    periods = [x["period_cycles"] for x in data["feedback"]]
    check(data["roi_slices"] == len(periods) == SLICES and data["roi_end"]-data["roi_start"] == SLICES*SLICE_TICKS and
          periods[0] == 24 and all(8<=p<=68 and not p%4 for p in periods),f"Invalid live tape source: {parent['case']}")
    raw = ",".join(map(str,periods)).encode("ascii")
    persist(batch/"tracks"/f"{parent['case']}.txt",raw)
    plan = list(opportunities(periods,data))
    atomic_csv(batch/"tracks"/f"{parent['case']}.csv",plan)
    return dict(source=parent["case"],run=parent["run"],slices=len(periods),expected_slots=sum(r["expected_slots"] for r in plan),
                sha256=hashlib.sha256(raw).hexdigest()),raw.decode("ascii")


def queue(batch,scratch,cases,jobs):
    manifest = batch/"manifest.csv"
    by_case = {r["case"]:r for r,_ in cases}
    tapes,active,pending = {},{},list(cases)
    def export():
        atomic_csv(manifest,by_case.values())
    export()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        while active or pending:
            for entry,template in pending[:]:
                if len(active) >= jobs:
                    break
                dependency = by_case.get(entry["tape_source"])
                command = template.copy()
                if dependency:
                    if dependency["status"] == "failed":
                        entry.update(status="failed",error="The block confirm1 source failed")
                        pending.remove((entry,template))
                        continue
                    if dependency["status"] != "complete":
                        continue
                    key = dependency["case"]
                    if key not in tapes:
                        tapes[key] = note_tape(batch,dependency)
                        atomic_csv(batch/"track_hashes.csv",[x for x,_ in tapes.values()])
                    receipt,raw = tapes[key]
                    edit_option(command,"--budget-track",raw)
                    entry["tape_sha256"] = receipt["sha256"]
                entry["status"] = "running"
                active[pool.submit(launch,batch,scratch,entry,command)] = entry
                pending.remove((entry,template))
            export()
            check(active or not pending,"Replay dependency queue is stalled")
            if active:
                done,_ = wait(active,return_when=FIRST_COMPLETED)
                for task in done:
                    entry = active.pop(task)
                    try:
                        path,started,ended = task.result()
                        entry.update(status="complete",run=str(path),started=started,ended=ended)
                    except Exception as exc:
                        entry.update(status="failed",error=str(exc))
                    print(f"END {entry['case']} {entry['status']} {entry['error']}",flush=True)
                export()
    check(all(r["status"] == "complete" for r in by_case.values()),f"Review retained failures in {manifest}")


def provenance(batch,config,cases):
    paths = {config,Path(__file__),PROJECT/"check_run.py",PROJECT/"pointer_chase.S",PROJECT/"streaming.S",BUILD/"delivery.csv",
             BUILD/"functional_tiles.csv",BUILD/"slot_reuse.csv",BUILD/"all_rows.csv",BUILD/"negative_check.csv"}
    for ctl in (BASE,CALIBRATION):
        paths.update(ctl/f for f in ("config.ini","stats.txt","run.json","command.txt"))
    for row,cmd in cases:
        paths.update(Path(row["source"])/f for f in ("config.ini","run.json","command.txt"))
        paths.update(Path(option(cmd,k)) for k in ("--binary","--binary-second","--input","--input-second"))
    files = []
    for p in sorted(paths):
        with p.open("rb") as f:
            digest=sha256(f)
        files.append(dict(path=str(p),bytes=p.stat().st_size,sha256=digest))
    atomic_csv(batch/"input_hashes.csv",files)


def execute(batch,jobs):
    scratch = Path(tempfile.mkdtemp(prefix=PREFIX,dir="/tmp"))
    check(min(shutil.disk_usage(p).free for p in (scratch,batch)) >= 32*2**30,"Insufficient space for full trace-free matrix")
    manifest = batch/"manifest.csv"
    if manifest.exists():
        check(len(csv_rows(manifest)) == 48,"Not a Stage 4C full batch")
        for p in (manifest,batch/"input_hashes.csv"):
            if p.exists():
                shutil.copy2(p,batch/f"{p.stem}-before-{scratch.name}.csv")
    else:
        check(not any(batch.iterdir()),"Use an empty batch directory")
    binary,source,accepted = preflight(batch)
    config = config_for_batch(batch,accepted)
    candidates = list(design(binary,source,config))
    check(len(candidates) == len({r["case"] for r,_ in candidates}) == 48,"Incomplete matrix")
    (batch/"tracks").mkdir(exist_ok=True)
    os.environ["PYTHONPATH"] = str(PROJECT)
    batch / f"machine-{scratch.name.rsplit('.', 1)[-1]}.txt".write_text("Build metadata omitted.\n", encoding="utf-8")
    provenance(batch,config,candidates)
    queue(batch,scratch,candidates,jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",nargs="?",type=Path)
    parser.add_argument("--jobs",type=int,default=10)
    args = parser.parse_args()
    check(1 <= args.jobs <= 10,"Use at most ten simultaneous processes")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix=PREFIX,dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}",flush=True)
    execute(batch,args.jobs)
