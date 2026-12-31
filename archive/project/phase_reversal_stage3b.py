"""Freeze and replay the Stage 3B Euler permutations at exactly equal slot totals."""

import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_crossover import info
from media_generalization import sha256
from phase_reversal_stage1 import BASE, CALIBRATION, GEM5_SHA, PHASES, SLICES, launch, now, option
from phase_reversal_stage4a import STAGE3
from phase_reversal_stage4a_seed import persist
from scale_metrics import check


STAGE4A = PROJECT / "runs/phase-reversal-stage4a.public"
PREFIX = "phase-reversal-stage3b."
CONFIG = "system_confirm.py"
EXPECTED_HASH = "40133fb3918eca7a558214785dda330990cbd17cbd3d1af9ddd8c9903e1f6d48"
PLOT_CASE = "hold-f90-c256-s3-guard1024-confirm2"
CONTROLS = ("self", "shuffle", "strict")
REMOVED = ("--feedback-baseline", "--feedback-max-period", "--feedback-up-confirm", "--replay-budget", "--budget-track")
STEP_NS = 100_000
BASE_KEYS = ("fps", "cycles", "phase", "seed_index", "policy", "scope", "isp_delay_ps", "cap")


def ascii_counts(values):
    return ",".join(map(str, values)).encode("ascii")


def hash_ascii(values):
    return hashlib.sha256(ascii_counts(values)).hexdigest()


def edges(periods):
    offset, previous = 16, 24
    for i, period in enumerate(periods, 1):
        check(0 < offset <= STEP_NS and period >= 8 and period % 4 == 0, f"Invalid gate recurrence, segment {i}")
        count = 1 + (STEP_NS - offset) // period
        tail = offset + count * period - STEP_NS
        check(0 < tail <= period, f"Invalid carried slot, segment {i}")
        yield dict(slice=i, period_cycles=period, due_ns=offset, next_due_ns=tail, previous_period=previous, slots=count)
        offset, previous = tail, period


def permute(rows, control):
    if control == "self":
        return list(range(1, SLICES + 1))
    strict = control == "strict"
    before = lambda r: (r["due_ns"], r["previous_period"]) if strict else r["due_ns"]
    after = lambda r: (r["next_due_ns"], r["period_cycles"]) if strict else r["next_due_ns"]
    forward = defaultdict(list)
    for edge in rows[1:-1]:
        forward[before(edge)].append(edge["slice"])
    queue = {vertex: deque(sorted(ids, key=lambda j: hashlib.sha256(f"soc3b-v1|{j:03d}".encode("ascii")).hexdigest()))
             for vertex, ids in forward.items()}
    stack, rev = [(after(rows[0]), None)], []
    while stack:
        outgoing = queue.get(stack[-1][0])
        if outgoing:
            j = outgoing.popleft()
            stack.append((after(rows[j - 1]), j))
        else:
            _, previous = stack.pop()
            if previous is not None:
                rev.append(previous)
    order = [1, *reversed(rev), SLICES]
    check(sorted(order) == list(range(1, SLICES + 1)), f"Euler walk did not cover all the edges: {control}")
    return order


def sources():
    for archive, expected in ((STAGE3, 4), (STAGE4A, 16)):
        manifest = {row["case"]: row for row in csv_rows(archive / "manifest.csv")}
        series = {row["case"]: row for row in csv_rows(archive / "tracks.csv")}
        selected = [r for r in csv_rows(archive / "results.csv") if r["mode"] == "confirm2"]
        check(len(selected) == expected, f"Wrong number of original C2 cases: {archive}")
        for result in selected:
            case = result["case"]
            src = manifest[case]
            run, saved = Path(src["run"]), series[case]
            cmd, data = command_from(run), info(run)
            periods = list(map(int, saved["periods"].split("|")))
            check(src["status"] == "complete" and successful(run) and len(periods) == data["roi_slices"] == SLICES and
                  periods == [s["period_cycles"] for s in data["feedback"]] and periods[0] == 24 and not data["replay_periods"] and
                  option(cmd, "--feedback-up-confirm") == "2" and "--budget-track" not in cmd and "--replay-budget" not in cmd,
                  f"Unexpected original C2 case: {run}")
            if archive == STAGE3:
                result.update(fps=75, cycles=256, seed_index=0, scope="development", cap=68, isp_delay_ps=PHASES[result["phase"]])
            cal, base = (CALIBRATION, BASE) if archive == STAGE3 else (Path(src["calibration"]), Path(src["baseline"]))
            check(successful(cal) and successful(base) and option(cmd, "--feedback-baseline") == str(cal / "stats.txt"),
                  f"Wrong paired controls: {run}")
            series_rows = list(edges(periods))
            check(int(result["slots"]) == sum(r["slots"] for r in series_rows), f"C2 source and reference gate totals disagree: {case}")
            meta = dict(source_case=case, archive=str(archive), source=str(run), calibration=str(cal), baseline=str(base),
                        **{k: result[k] for k in BASE_KEYS})
            yield meta, cmd, periods, series_rows


def prepare(batch):
    ledgers, items, skipped = [], [], []
    for meta, cmd, periods, original in sources():
        source_case = meta["source_case"]
        for control in CONTROLS:
            case = f"{source_case}-{control}"
            order = permute(original, control)
            actual = [periods[j - 1] for j in order]
            reordered = list(edges(actual))
            changes = sum(p != q for p, q in zip(periods, actual, strict=True))
            digest = hash_ascii(actual)
            details = dict(case=case, control=control, **meta, permuted_sha256=digest, periods_changed=changes,
                           total_slots=sum(r["slots"] for r in reordered), first_due_ns=reordered[0]["due_ns"],
                           final_due_ns=reordered[-1]["next_due_ns"],
                           max_period_jump=max(abs(r["period_cycles"] - r["previous_period"]) for r in reordered))
            compare = ("due_ns", "next_due_ns", "slots", "period_cycles") + (("previous_period",) if control == "strict" else ())
            check(all(all(r[k] == original[j - 1][k] for k in compare) for r, j in zip(reordered, order, strict=True)) and
                  order[0] == 1 and order[-1] == SLICES and
                  Counter((r["period_cycles"], r["slots"]) for r in original) == Counter((r["period_cycles"], r["slots"]) for r in reordered) and
                  reordered[-1]["next_due_ns"] == original[-1]["next_due_ns"], f"Invalid permutation invariants: {case}")
            if control == "strict":
                check(Counter((r["previous_period"], r["period_cycles"]) for r in original) ==
                      Counter((r["previous_period"], r["period_cycles"]) for r in reordered), f"Changed transition counts: {case}")
            ledgers.append((details, actual, order, reordered))
            if control == "strict" and not changes:
                skipped.append(dict(**details, uses=f"{source_case}-self"))
                continue
            command = cmd.copy()
            command[2] = str(batch / CONFIG)
            for flag in REMOVED:
                edit_option(command, flag)
            command.extend(("--budget-track", ascii_counts(actual).decode("ascii")))
            items.append((dict(**details, status="queued", run="", started="", ended="", error=""), command))
    payload = "".join(f"{s}\n" for s in sorted(f"{x['source_case']}|{x['control']}|{x['permuted_sha256']}" for x, _ in items)).encode("ascii")
    got = hashlib.sha256(payload).hexdigest()
    pick = max((x for x, _ in items if x["control"] == "strict"), key=lambda x: x["periods_changed"])
    persist(batch / "run_input_manifest.txt", payload)
    check(got == EXPECTED_HASH and Counter(x["control"] for x, _ in items) == {"self": 20, "shuffle": 20, "strict": 9} and
          len(skipped) == 11 and (pick["source_case"], pick["periods_changed"]) == (PLOT_CASE, 174),
          f"Frozen input failed (got {got}; expected {EXPECTED_HASH}; picked {pick['source_case']} with {pick['periods_changed']} changes)")
    folder = batch / "tracks"
    folder.mkdir(exist_ok=True)
    for row, periods, order, intervals in ledgers:
        case = row["case"]
        persist(folder / f"{case}.txt", ascii_counts(periods))
        atomic_csv(folder / f"{case}.csv", [dict(source_slice=j, **part) for j, part in zip(order, intervals, strict=True)])
    atomic_csv(batch / "strict_reuse.csv", skipped)
    atomic_csv(batch / "frozen_input.csv", [dict(sha256=got, executed_cases=len(items), strict_reused=len(skipped),
                                                  figure_source=PLOT_CASE, figure_strict_changed_slices=174)])
    print(f"INPUT {got}; 20 self + 20 shuffle + 9 strict; figure={PLOT_CASE} (174)", flush=True)
    return items


def provenance(batch, items):
    binary, = {Path(cmd[0]) for _, cmd in items}
    config = (STAGE3 / CONFIG).read_bytes()
    check(config == (STAGE4A / CONFIG).read_bytes() and hashlib.sha256(config).hexdigest() ==
          next(r["sha256"] for r in csv_rows(STAGE3 / "input_hashes.csv") if r["path"] == str(STAGE3 / CONFIG)), "Original frozen Python configurations differ")
    persist(batch / CONFIG, config)
    with binary.open("rb") as src:
        check(sha256(src) == GEM5_SHA, "Original gem5 executable changed")
    paths = {binary, batch / CONFIG, Path(__file__), STAGE3 / CONFIG, STAGE4A / CONFIG, PROJECT / "check_run.py"}
    for archive in (STAGE3, STAGE4A):
        paths.update(archive / name for name in ("results.csv", "manifest.csv", "tracks.csv"))
    for row, cmd in items:
        if row["control"] != "self":
            continue
        paths.update(Path(option(cmd, f)) for f in ("--binary", "--binary-second", "--input", "--input-second"))
        for key in ("source", "calibration", "baseline"):
            paths.update(Path(row[key]) / f for f in ("command.txt", "config.ini", "run.json", "stats.txt"))
    output = []
    for path in sorted(paths):
        with path.open("rb") as src:
            output.append(dict(path=str(path), bytes=path.stat().st_size, sha256=sha256(src)))
    atomic_csv(batch / "input_hashes.csv", output)
    persist(batch / "gem5_build_info.txt", subprocess.check_output([str(binary), "--build-info"]))


def execute_case(batch, scratch, row, command, check_self):
    run, started, ended = launch(batch, scratch, row, command)
    measured = dict(row, run=str(run), started=started, ended=ended)
    if row["control"] == "self":
        check_self(batch, measured)
    return measured


def dispatch(batch, scratch, items, workers, check_self):
    pending = sorted(items, key=lambda arm: CONTROLS.index(arm[0]["control"]))
    known = {row["case"]: row for row, _ in items}
    active = {}
    manifest = batch / "manifest.csv"
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending or active:
            for row, command in pending[:]:
                if len(active) == workers:
                    break
                if row["control"] != "self":
                    parent = known[f"{row['source_case']}-self"]
                    if parent["status"] == "failed":
                        row.update(status="blocked", error="The self replay must pass first")
                        pending.remove((row, command))
                        continue
                    if parent["status"] != "complete":
                        continue
                row["status"] = "running"
                active[pool.submit(execute_case, batch, scratch, row, command, check_self)] = row
                pending.remove((row, command))
            atomic_csv(manifest, known.values())
            check(bool(active) or not pending, "Dependency queue stalled")
            if active:
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for work in done:
                    row = active.pop(work)
                    try:
                        row.update(work.result(), status="complete")
                    except Exception as exc:
                        row.update(status="failed", error=repr(exc))
                    print(f"END {row['case']} {row['status']} {row['error']}", flush=True)
                atomic_csv(manifest, known.values())
    check(all(r["status"] == "complete" for r in known.values()), "Inspect the preserved failed attempts or the self gate error")


def run(batch, workers):
    from phase_reversal_stage3b_metrics import gate_self

    scratch = Path(tempfile.mkdtemp(prefix=PREFIX, dir="/tmp"))
    space = [shutil.disk_usage(p).free for p in (scratch, batch)]
    check(min(space) >= 16 * 2**30, "Insufficient disk space for full raw stats")
    manifest = batch / "manifest.csv"
    if manifest.exists():
        check(len(csv_rows(manifest)) == 49, "Wrong batch to resume")
        shutil.copy2(manifest, batch / f"manifest-before-{scratch.name}.csv")
    items = prepare(batch)
    atomic_csv(manifest, [r for r, _ in items])
    provenance(batch, items)
    os.environ["PYTHONPATH"] = str(PROJECT)
    batch / f'machine-{scratch.name}.txt'.write_text("Build metadata omitted.\n", encoding="utf-8")
    dispatch(batch, scratch, items, workers, gate_self)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    check(1 <= args.jobs <= 8, "Use at most eight local simulation processes")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix=PREFIX, dir=PROJECT / "runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    run(batch, args.jobs)
