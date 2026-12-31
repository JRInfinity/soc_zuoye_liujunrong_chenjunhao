"""Repeat three fixed-budget simulations with streamed Display and rank observations."""

import argparse
import csv
import gzip
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, atomic_csv, successful
from media_crossover import info
from media_crossover_report import configuration
from media_generalization import sha256
from scale_metrics import check

CROSS = PROJECT / "runs/media-crossover.public"
GUARD = PROJECT / "runs/media-guard.public"
SOURCES = {
    "slack": (CROSS / "f75-slack-track75", 298),
    "slack_npu_rr": (CROSS / "f75-slack-npu-rr-track75", 60),
    "guard1024": (GUARD / "cases/open-f75-original-g1024/attempt-01", 0),
}
DISPLAY = re.compile(rb"^STREAM_LINE source=system\.stream1 line=(\d+) event=(\w+) tick=(\d+) deadline=(-?\d+) "
                     rb"offset=(\d+) queue=(\d+) ready=(\d+) issued=(\d+) received=(\d+) eligible_slots=(\d+)")
DISPLAY_EVENTS = {b"grant", b"accept", b"response", b"consume", b"underflow", b"prefetch", b"release_expired", b"first_eligible", b"reject"}
DISPLAY_FIELDS = ("sequence", "line", "event", "tick", "deadline", "offset", "queue", "ready", "issued", "received", "eligible_slots")
REFRESH = re.compile(rb"^\s*(\d+): system\.mem_ctrl\.dram\.rank([01]): "
                     rb"(Refresh due|Refreshing|Refresh done at (\d+) and next refresh at (\d+))\s*$")
REFRESH_FIELDS = ("sequence", "tick", "rank", "event", "done_tick_from_message", "next_from_message")
RANK_DEBUG = "--debug-activate=system.mem_ctrl.dram.rank0,system.mem_ctrl.dram.rank1"


def observer(batch):
    original = (PROJECT / "system.py").read_bytes()
    substitutions = (
        (b"args.stream_trace_count <= 32", b"args.stream_trace_count <= 1536"),
        (b"Trace must specify at most 32 consecutive media lines", b"Trace must specify at most 1536 consecutive media lines"),
        (b"trace_first=args.stream_trace_first, trace_count=args.stream_trace_count,",
         b"trace_first=args.stream_trace_first, trace_count=args.stream_trace_count if kind == 'display' else 0,"),
    )
    patched = original
    for old, new in substitutions:
        check(patched.count(old) == 1, f"Unexpected trace interface: {old!r}")
        patched = patched.replace(old, new)
    path = batch / "display_observer_system.py"
    path.write_bytes(patched)
    return path


def launch(batch, tag, ref, script):
    data = info(ref)
    case = batch / "cases" / tag
    case.mkdir(exist_ok=True, parents=True)
    attempts = sorted(case.glob("attempt-*"))
    for prior in attempts:
        if successful(prior) and (prior / "observation_counts.csv").exists():
            return prior
    path = case / f"attempt-{len(attempts)+1:02d}"
    path.mkdir()
    argv = command_from(ref)
    check(argv[1].startswith("--outdir=") and Path(argv[2]) == PROJECT / "system.py", f"Bad archived command: {ref}")
    argv[1:3] = [f"--outdir={path}", "--debug-flags=DRAM,DRAMState", RANK_DEBUG,
                 f"--debug-start={data['workbegin']-16_000_000}", f"--debug-end={data['roi_end']+1}", str(script)]
    edit_option(argv, "--stream-trace-first", 0)
    edit_option(argv, "--stream-trace-count", 1380)
    cwd = configuration(ref)["system.cpu0.workload"]["cwd"]
    (path / "command.txt").write_text(shlex.join(argv) + "\n", encoding="utf-8")
    (path / "cwd.txt").write_text(cwd + "\n", encoding="utf-8")
    display_count = refresh_count = 0
    with subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1 << 20,
                          env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1")) as process, \
            gzip.open(path / "display_events.csv.gz", "wt", encoding="utf-8", newline="", compresslevel=2) as display, \
            (path / "refresh_events.csv").open("w", encoding="utf-8", newline="") as refresh, \
            (path / "simulation.log").open("wb") as log:
        screen, rank = csv.writer(display), csv.writer(refresh)
        screen.writerow(DISPLAY_FIELDS)
        rank.writerow(REFRESH_FIELDS)
        for seq, line in enumerate(process.stdout, 1):
            if line.startswith(b"STREAM_LINE source=system.stream1 "):
                packet = DISPLAY.fullmatch(line.rstrip())
                check(packet is not None and packet[2] in DISPLAY_EVENTS, f"Unrecognized Display trace: {line[:200]!r}")
                screen.writerow((seq, *(x.decode() for x in packet.groups())))
                display_count += 1
            elif match := REFRESH.fullmatch(line):
                tick, owner, event, done, next_at = match.groups()
                rank.writerow((seq, tick.decode(), owner.decode(), event.decode() if not done else "Refresh done",
                               done.decode() if done else "", next_at.decode() if next_at else ""))
                refresh_count += 1
            elif not re.match(rb"^\s*\d+: system\.mem_ctrl", line):
                log.write(line)
        code = process.wait()
    (path / "status.txt").write_text(f"exit_code={code}\n", encoding="utf-8")
    check(code == 0 and display_count > 350000 and refresh_count > 10000, f"Incomplete observation at {path}: {code}, {display_count}, {refresh_count}")
    atomic_csv(path / "observation_counts.csv", [dict(display_events=display_count, refresh_events=refresh_count)])
    return path


def execute(batch):
    check(shutil.disk_usage(batch).free >= 4 * 2**30, "Insufficient storage for three 17 ms observations")
    script = observer(batch)
    binaries = set()
    for ref, _ in SOURCES.values():
        check(successful(ref), f"Archived case incomplete: {ref}")
        native = info(ref)
        check(native["roi_slices"] == len(native["replay_periods"]) == 170 and not native["feedback"], f"Bad source track: {ref}")
        binaries.add(Path(command_from(ref)[0]))
    check(info(SOURCES["slack"][0])["replay_periods"] == info(SOURCES["guard1024"][0])["replay_periods"], "Guard track differs")
    versions = []
    for binary in sorted(binaries):
        with binary.open("rb") as file:
            digest = sha256(file)
        versions.append(dict(binary=str(binary), sha256=digest))
    atomic_csv(batch / "versions.csv", versions)
    manifest = batch / "manifest.csv"
    records = {tag: dict(case=tag, source=str(ref), expected_display_loss=loss, status="queued", run="", error="")
               for tag, (ref, loss) in SOURCES.items()}
    atomic_csv(manifest, list(records.values()))
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(launch, batch, tag, ref, script): tag for tag, (ref, _) in SOURCES.items()}
        for job in as_completed(jobs):
            tag = jobs[job]
            try:
                records[tag].update(status="complete", run=str(job.result()))
            except Exception as error:
                records[tag].update(status="failed", error=str(error))
            atomic_csv(manifest, list(records.values()))
            print(f"{tag}: {records[tag]['status']} {records[tag]['error']}", flush=True)
    check(all(row["status"] == "complete" for row in records.values()), f"See {manifest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, nargs="?")
    args = parser.parse_args()
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="display-refresh.", dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch)
