"""Run the four guarded replays with only the NPU group round-robin enabled."""

import argparse
import difflib
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from dram_forensics import command_from
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_crossover import info
from media_crossover_report import configuration
from media_generalization import sha256
from phase_reversal_common_warmup import BUILD, NEW_SHA, preflight
from phase_reversal_stage1 import BASE, CALIBRATION, EXPECTED, now, option
from phase_reversal_stage4a import run_queue
from phase_reversal_stage4a_seed import persist
from scale_metrics import check


SOURCE = PROJECT / "runs/phase-reversal-common-warmup.public"
PREFIX = "phase-reversal-stage1c."
CONFIG = "system_guard_rr.py"
POLICY = "guard1024_rr"


def source_cases():
    rows = [r for r in csv_rows(SOURCE / "manifest.csv") if r["warmup"] == "common"
            and r["track"] in ("rt", "guard1024") and r["policy"] == "guard1024"]
    check(len(rows) == 4 and {(r["phase"], r["track"]) for r in rows} == set(EXPECTED), "Incorrect common-warmup source set")
    for row in rows:
        run = Path(row["run"])
        check(row["status"] == "complete" and successful(run), f"Missing source run: {run}")
        gate = configuration(run)["system.dma_budget"]
        check(not gate.getboolean("npu_round_robin"), f"Source already enables NPU RR: {run}; stop without new runs")
        check(gate.getboolean("dynamic") and gate.getboolean("unified_rt_warmup") and gate.getboolean("trace_warmup") and
              gate.getint("service") == 4_000_000 and gate.getint("media_guard_tail") == 1_024_000,
              f"The source is not 4 us + guard1024 with common RT warmup: {run}")
    return rows


def setup_config(batch, accepted):
    original = SOURCE / "system_common_warmup.py"
    payload = original.read_bytes()
    check(payload == accepted.read_bytes(), "The archived and accepted Python configurations differ")
    before = payload.decode("utf-8")
    anchor = "    m5.instantiate()\n"
    check(before.count(anchor) == 1, "Cannot identify the pre-instantiation hook")
    after = before.replace(anchor, "    system.dma_budget.npu_round_robin = True\n" + anchor)
    result = batch / CONFIG
    persist(result, after.encode("utf-8"))
    patch = difflib.unified_diff(before.splitlines(True), after.splitlines(True), fromfile=original.name, tofile=result.name)
    persist(batch / "cfg_delta.diff", "".join(patch).encode("utf-8"))
    return result


def specifications(batch, binary, config, rows):
    tracks = batch / "tracks"
    tracks.mkdir(exist_ok=True)
    for row in rows:
        source = Path(row["run"])
        phase, track = row["phase"], row["track"]
        stamp = f"{phase}-{track}"
        raw = (SOURCE / "tracks" / f"{stamp}.txt").read_bytes()
        digest, slots = EXPECTED[phase, track]
        command = command_from(source)
        control = info(source)
        check(hashlib.sha256(raw).hexdigest() == digest and command[0] == str(binary) and
              command[2] == str(SOURCE / "system_common_warmup.py") and option(command, "--dma-policy") == "slack" and
              option(command, "--budget-track") == raw.decode("ascii") == ",".join(map(str, control["replay_periods"])) and
              not control["feedback"] and "--feedback-baseline" not in command,
              f"Source command or frozen trace changed: {source}")
        for ext in ("txt", "csv"):
            tape = f"{stamp}.{ext}"
            persist(tracks / tape, (SOURCE / "tracks" / tape).read_bytes())
        command[2] = str(config)
        yield dict(case=f"{stamp}-to-{POLICY}-common", source_case=row["case"], phase=phase, track=track,
                   policy=POLICY, warmup="common", source=str(source), expected_slots=slots, periods_sha256=digest,
                   dependencies="", status="queued", run="", started="", ended="", error=""), command


def fingerprint(batch, cases, binary, config):
    paths = {config, Path(__file__), SOURCE / "results.csv", SOURCE / "warmup_state_by_source.json", BUILD / "delivery.csv"}
    paths.update(PROJECT / name for name in ("check_run.py", "pointer_chase.S", "streaming.S", "phase_reversal_common_warmup.py",
                                            "phase_reversal_common_warmup_metrics.py", "phase_reversal_stage1.py"))
    for root in (BASE, CALIBRATION, *(Path(row["source"]) for row, _ in cases)):
        paths.update(root / f for f in ("command.txt", "config.ini", "config.json", "run.json", "stats.txt", "simulation.log"))
    for _, cmd in cases:
        paths.update(Path(option(cmd, key)) for key in ("--binary", "--binary-second", "--input", "--input-second"))
    (batch / "gem5_build_info.txt").write_bytes((SOURCE / "gem5_build_info.txt").read_bytes())
    records = [dict(path=str(binary), bytes=binary.stat().st_size, sha256=NEW_SHA)]
    for path in sorted(paths):
        if path.is_file():
            with path.open("rb") as src:
                records.append(dict(path=str(path), bytes=path.stat().st_size, sha256=sha256(src)))
    atomic_csv(batch / "input_hashes.csv", records)


def run(batch, rows):
    scratch = Path(tempfile.mkdtemp(prefix=PREFIX, dir="/tmp"))
    free_scratch, free_archive = (shutil.disk_usage(path).free for path in (scratch, batch))
    check(min(free_scratch, free_archive) >= 4 * 2**30, "Insufficient workspace for all four archives")
    manifest = batch / "manifest.csv"
    if manifest.exists():
        check(len(csv_rows(manifest)) == 4 and all(r["policy"] == POLICY for r in csv_rows(manifest)), "Unexpected resume batch")
        shutil.copy2(manifest, batch / f"manifest-before-{scratch.name}.csv")
    else:
        check(not any(batch.iterdir()), "Choose a new empty batch directory")
    binary, _, accepted = preflight(batch)
    config = setup_config(batch, accepted)
    cases = list(specifications(batch, binary, config, rows))
    os.environ["PYTHONPATH"] = str(PROJECT)
    batch / f'machine-{scratch.name}.txt'.write_text("Build metadata omitted.\n", encoding="utf-8")
    atomic_csv(manifest, [entry for entry, _ in cases])
    fingerprint(batch, cases, binary, config)
    run_queue(batch, scratch, cases, 4)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", nargs="?", type=Path)
    args = parser.parse_args()
    rows = source_cases()
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix=PREFIX, dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    run(batch, rows)
