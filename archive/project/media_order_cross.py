"""Replay the locked RT and guard gates with both ordering policies."""

import argparse
import shutil
import tempfile
from itertools import product
from pathlib import Path

from dram_forensics import command_from, run_batch, with_track
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_generalization import GUARD, sha256
from scale_metrics import check

GENERALIZATION = PROJECT / "runs/media-generalization.public"
DEV17 = PROJECT / "runs/media-guard.public"
POLICIES = ("rt", "guard1024")
POINTS = [(fps, 16, 340) for fps in (60, 75, 90, 105)] + [(75, 256, 170)]


def tag(fps, cycles, track, policy):
    return f"f{fps}-c{cycles}-{policy}-on-{track}"


def references():
    rows = csv_rows(GENERALIZATION / "manifest.csv")
    check(all(row["status"] == "complete" for row in rows), "Reference suite was incomplete")
    performance, bases = {}, {}
    for row in rows:
        fps, cycles, slices = (int(row[name]) for name in ("fps", "cycles", "slices"))
        path = Path(row["run"])
        if row["stage"] == "baseline" and slices in (170, 340):
            bases[fps, slices] = path
        if row["stage"] in ("long", "multi") and row["policy"] in POLICIES:
            performance[fps, cycles, slices, row["policy"]] = path
    required = {(f, c, n, p) for f, c, n in {*(POINTS), *((f, c, 170) for f, c, _ in POINTS)} for p in POLICIES}
    check(required <= performance.keys() and all(successful(performance[k]) for k in required) and
          all(successful(bases[f, n]) for f, _, n in POINTS) and all(successful(bases[f, 170]) for f, _, _ in POINTS),
          "Missing matched closed-loop or CPU-only references")
    return performance, bases


def execute(batch, jobs):
    refs, bases = references()
    version = (GENERALIZATION / "version.txt").read_text()
    binary = Path((GUARD / "gem5.txt").read_text().strip())
    check(f"binary={binary}\n" in version, "Guard binary path does not match the closed loop")
    with binary.open("rb") as executable:
        check(f"sha256={sha256(executable)}\n" in version, "Guard binary hash does not match")
    check(shutil.disk_usage(batch).free >= 8 * 2**30, "Space is too tight for 20 raw runs, leaving existing data intact")
    (batch / "version.txt").write_text(version, encoding="utf-8")
    specs, associations, tracks = [], [], []
    for fps, cycles, count in POINTS:
        for track in POLICIES:
            tape = refs[fps, cycles, count, track]
            control = info(tape)
            feedback = control["feedback"]
            periods = [row["period_cycles"] for row in feedback]
            check(len(periods) == count and periods[0] == 24 and not control["replay_periods"], f"Invalid track: {tape}")
            plan = list(opportunities(periods, control))
            verified = csv_rows(tape / "verified_intervals.csv")
            check(len(verified) == count and [(r["period_cycles"], r["expected_slots"]) for r in plan] ==
                  [(int(r["period_cycles"]), int(r["slots"])) for r in verified], f"Unaudited slot sequence: {tape}")
            tracks.extend(dict(fps=fps, cycles=cycles, track=track, **r) for r in plan)
            for policy in POLICIES:
                source = refs[fps, cycles, count, policy]
                argv = command_from(source)
                check(Path(argv[0]) == binary and not any(x.startswith("--debug-") for x in argv), f"Wrong executable: {source}")
                argv = with_track(argv, periods)
                case = tag(fps, cycles, track, policy)
                specs.append((case, source, argv))
                associations.append(dict(case=case, fps=fps, cycles=cycles, policy=policy, track=track, slices=count,
                                         policy_source=str(source), track_source=str(tape), cpu_only=str(bases[fps, count]),
                                         cpu_only17=str(bases[fps, 170]), comparison17=str(refs[fps, cycles, 170, policy])))
    atomic_csv(batch / "pairing.csv", associations)
    atomic_csv(batch / "tracks.csv", tracks)
    run_batch(batch, "replay", specs, jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=10)
    args = parser.parse_args()
    check(args.jobs > 0, "Use positive parallelism")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="media-order-cross.", dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch, args.jobs)
