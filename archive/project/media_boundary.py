"""Resumable, audited gem5 media QoS boundary scan."""

import argparse
import csv
import json
import math
import os
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from configparser import ConfigParser
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from check_run import read_stats
from scale_metrics import SNAP, audit, check, integer

PROJECT = Path(__file__).resolve().parent
FPS = (30, 60, 75, 90, 105, 120)
CYCLES = (800, 256, 64, 16)
POLICIES = ("rr", "rt", "slack", "slack-npu-rr")
PILOT = (90, 64)
SLICE_TICKS = 100_000_000
CATEGORIES = ("pass", "cpu_only", "media_only", "both", "missing")


@dataclass(frozen=True)
class Case:
    fps: int
    cycles: int
    policy: str
    slices: int = 20

    @property
    def name(self):
        if not self.policy:
            return f"base-f{self.fps}"
        return f"f{self.fps}-c{self.cycles}-{self.policy}"


def csv_rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def atomic_csv(path, rows, fields=None):
    if fields is None:
        fields = list(dict.fromkeys(key for row in rows for key in row))
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", newline="", encoding="utf-8",
                                     prefix=path.name + ".", delete=False) as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(file.name, path)


def grid():
    return [Case(fps, cycles, policy) for fps, cycles, policy in product(FPS, CYCLES, POLICIES)]


def configuration(run, case):
    info = json.loads((run / "run.json").read_text(encoding="utf-8"))
    config = ConfigParser(interpolation=None)
    config.read(run / "config.ini", encoding="utf-8")
    active = bool(case.policy)
    check(info["mode"] == ("performance" if active else "cpu-only") and
          (info["cpu_count"], info["npu_count"], info["memory_channels"]) == (4, 2, 1) and
          info["stream_types"] == ["isp", "display"], f"Wrong hardware for {run}")
    check(info["roi_slices"] == case.slices and info["roi_end"] - info["roi_start"] == case.slices * SLICE_TICKS and
          info["roi_start"] - info["workbegin"] == 50_000_000 and info["clock_period_ticks"] == 1000,
          f"Wrong CPU clock, warmup or ROI: {run}")
    for i in range(2):
        stream = config[f"system.stream{i}"]
        actual = tuple(stream.getint(key) for key in ("fps", "width", "height", "pixel_bytes", "buffer_lines",
                    "phase", "prefill", "processing", "max_in_flight", "ring_lines"))
        check(actual == (case.fps, 1920, 1080, 3, 3, 0, 50_000_000, 2_000_000, 8, 64),
              f"Wrong media geometry, timing or buffers: {run}")
        if active:
            npu = config[f"system.npu{i}"]
            actual = tuple(npu.getint(key) for key in ("compute_cycles", "max_in_flight", "output_ring_tiles",
                                                       "reserved_pages", "delay_x1_cycles"))
            check(actual == (case.cycles, 8, 64, 17, 0), f"Wrong NPU profile: {run}")
    if not active:
        check(not info["feedback"] and all(t is None for t in info["npu_start_ticks"]) and
              not any(snapshot[-1] for snapshot in info["stream_end"]), f"Active DMA in baseline: {run}")
        return info
    check(info["dma_policy"] == case.policy and info["budget_period"] == 24 and not info["replay_periods"] and
          all(t == info["workbegin"] for t in info["npu_start_ticks"]), f"Wrong policy or feedback mode: {run}")
    check(tuple(snapshot[-1] for snapshot in info["stream_start"]) ==
          (info["workbegin"], info["workbegin"] + 50_000_000), f"Unexpected active raster epochs: {run}")
    budget = config["system.dma_budget"]
    expected = (case.policy == "rr", case.policy == "rt", case.policy.startswith("slack"),
                case.policy == "slack-npu-rr")
    flags = tuple(budget.getboolean(flag) for flag in ("borrow", "real_time", "dynamic", "npu_round_robin"))
    check(flags == expected and budget.getint("age_slots") == 32 and
          (not expected[2] or budget.getint("service") == 4_000_000), f"Wrong arbitration parameters: {run}")
    period = 24
    check(len(info["feedback"]) == case.slices, f"Incomplete feedback history: {run}")
    for index, control in enumerate(info["feedback"], 1):
        check(control["tick"] == info["roi_start"] + index * SLICE_TICKS and control["period_cycles"] == period
              and len(control["core_wait_ratios"]) == 4, f"Feedback timing differs: {run}, slice {index}")
        largest = max(control["core_wait_ratios"])
        if largest > 1.12:
            period = min(period + 4, 96)
        elif largest < 1.05:
            period = max(period - 4, 8)
        check(control["next_period_cycles"] == period, f"Feedback rule differs: {run}")
    return info


def final_stats(run):
    path = run / "stats.txt"
    with path.open("rb") as file:
        offset = max(0, path.stat().st_size - 2 ** 20)
        file.seek(offset)
        marker = file.read().rfind(b"Begin Simulation Statistics")
    return read_stats(path, offset + marker if marker >= 0 else 0)


def collect(run, baseline, case, feedback_baseline=None):
    info = configuration(run, case)
    base = configuration(baseline, Case(case.fps, 0, "", case.slices))
    keys = ("roi_start", "roi_end", "workbegin_ticks", "binaries")
    check(all(info[k] == base[k] for k in keys), f"Unpaired absolute CPU timing: {run}")
    check(csv_rows(run / "dma_regions.csv") == csv_rows(baseline / "dma_regions.csv"),
          f"Physical regions or requestor IDs differ from CPU-only: {run}")
    cpus = csv_rows(run / "cpu.csv")
    row = csv_rows(run / "summary.csv")[0].copy()
    row.update(roi_start_tick=info["roi_start"], roi_end_tick=info["roi_end"],
               worst_slice_ipc=math.inf, worst_slice_core="", worst_slice=0)
    for core in cpus:
        row[core["core"] + "_ratio"] = float(core["normalized_ipc"])
        row[core["core"] + "_retired"] = int(core["retired_instructions"])
    measured = csv_rows(run / "slices.csv")
    denominators = csv_rows(baseline / "slices.csv")
    feedback_baseline = feedback_baseline or baseline
    base_wait = {r["core"]: float(r["mean_l1d_read_miss_ns"]) for r in csv_rows(feedback_baseline / "cpu.csv")}
    row["feedback_baseline"] = str(feedback_baseline)
    check(len(measured) == len(denominators) == case.slices, f"Subwindow counts differ: {run}")
    intervals = []
    clock = info["clock_period_ticks"]
    initial_step = info["budget_period"] * clock
    # Changing period updates the next spacing without moving an already scheduled slot.
    next_slot = info["workbegin"] + ((info["roi_start"] - info["workbegin"]) // initial_step + 1) * initial_step
    for actual, reference, control in zip(measured, denominators, info["feedback"]):
        check(actual["elapsed_us"] == reference["elapsed_us"], f"Different interval endpoints: {run}")
        interval = dict(actual, period_cycles=control["period_cycles"], next_period_cycles=control["next_period_cycles"],
                        max_wait_ratio=max(control["core_wait_ratios"]))
        step = control["period_cycles"] * clock
        slots = max(0, (control["tick"] - next_slot) // step + 1)
        check(slots == int(actual["slots"]), f"Scheduled opportunities do not match feedback intervals: {run}")
        next_slot += slots * step
        for i, core in enumerate(cpus):
            name = core["core"]
            pressure = float(actual[name + "_mean_l1d_read_miss_ns"]) / base_wait[name]
            check(math.isclose(pressure, control["core_wait_ratios"][i], rel_tol=1e-10),
                  f"Feedback pressure does not match measured demand read wait: {run}")
            ratio = float(actual[name + "_ipc"]) / float(reference[name + "_ipc"])
            interval[name + "_normalized_ipc"] = ratio
            if ratio < row["worst_slice_ipc"]:
                row.update(worst_slice_ipc=ratio, worst_slice_core=name, worst_slice=int(actual["slice"]))
        intervals.append(interval)
    atomic_csv(run / "boundary_intervals.csv", intervals)
    check(all(sum(int(v[key]) for v in intervals) == int(row[key]) for key in ("slots", "grants")) and
          all(int(v["grants"]) <= int(v["slots"]) for v in intervals), f"Budget counters differ: {run}")
    periods = [v["period_cycles"] for v in intervals]
    stats = final_stats(run)
    row.update(period_min=min(periods), period_max=max(periods), period_first=periods[0], period_last=periods[-1],
               period_track="/".join(map(str, periods)), npu_combined_tiles_per_second=0, dma_accepted=0)
    row["dram_bus_util_pct"] = stats["system.mem_ctrl.dram.busUtil"]
    for npu in csv_rows(run / "npu.csv"):
        check(npu["active"] == "True" and npu["longest_no_progress_us"] != "", f"NPU progress unaudited: {run}")
        prefix = "system." + npu["source"]
        accepted = sum(integer(stats, f"{prefix}.{direction}Requests") for direction in ("read", "write"))
        row[npu["source"] + "_accepted"] = accepted
        row["dma_accepted"] += accepted
        row["npu_combined_tiles_per_second"] += float(npu["tiles_per_second"])
        for key in ("tiles", "tiles_per_second", "longest_no_progress_us", "output_wait_us", "grants",
                    "dram_read_MBps", "dram_write_MBps"):
            row[npu["source"] + "_" + key] = npu[key]
    for i, media in enumerate(csv_rows(run / "streams.csv")):
        kind = media["kind"]
        start, end = (dict(zip(SNAP, info[f"stream_{when}"][i])) for when in ("start", "end"))
        for key in ("offered_MBps", "raster_lines", "delivered_lines", "delivered_bytes", "granted",
                    "initial_pending", "initial_ready", "final_pending", "final_ready",
                    "dram_read_MBps", "dram_write_MBps"):
            row[kind + "_" + key] = media[key]
        row[kind + "_lost_lines"] = int(media["overflow"]) + int(media["underflow"])
        check(int(media["accepted_bytes"]) % 64 == 0, f"Non-64 B media transaction: {run}")
        row[kind + "_accepted"] = int(media["accepted_bytes"]) // 64
        row["dma_accepted"] += row[kind + "_accepted"]
        row[kind + "_final_buffered_bytes"] = end["buffered"]
        row[kind + "_final_inflight_bytes"] = end["inflight"]
        row[kind + "_first_raster"] = start["raster"]
        row[kind + "_last_raster"] = end["raster"] - 1
        count = "overflowLines" if kind == "isp" else "underflowLines"
        check(sum(int(v[f"stream{i}.{count}"]) for v in intervals) == row[kind + "_lost_lines"],
              f"Interval and raster loss counts differ: {run}")
    cpu_ok = min(row[f"cpu{i}_ratio"] for i in range(4)) >= .90
    media_ok = not (row["isp_lost_lines"] or row["display_lost_lines"])
    row.update(cpu_ok=cpu_ok, media_ok=media_ok,
               outcome="pass" if cpu_ok and media_ok else "cpu_only" if media_ok else "media_only" if cpu_ok else "both")
    return row


def successful(run):
    path = run / "status.txt"
    return path.is_file() and path.read_text(encoding="utf-8").strip() == "exit_code=0"


def run_case(root, case, baseline=None, feedback_baseline=None):
    began = time.monotonic()
    primary = root / case.name
    parent = root / "attempts"
    prior = [primary, *(p / case.name for p in sorted(parent.glob(case.name + ".*"), reverse=True))]
    earlier_error = ""
    for run in prior:
        if not successful(run):
            continue
        try:
            if not (run / "summary.csv").is_file():
                audit(run, baseline)
            configuration(run, case)
            return run, collect(run, baseline, case, feedback_baseline) if baseline else {}, "", 0
        except Exception as exc:
            earlier_error = str(exc)
    run = primary
    if primary.exists():
        parent.mkdir(exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix=case.name + ".", dir=parent)) / case.name
    args = ["bash", str(PROJECT / "run_scale.sh"), case.name, "4", "2",
            "performance" if baseline else "cpu-only", "24", "--streams", "isp,display",
            "--stream-fps", str(case.fps), "--roi-ticks", str(case.slices * SLICE_TICKS),
            "--roi-slices", str(case.slices), "--progress-stats"]
    if baseline:
        feedback_baseline = feedback_baseline or baseline
        args.extend(("--compute-cycles", str(case.cycles), "--compute-cycles-second", str(case.cycles),
                     "--dma-policy", case.policy, "--dma-service", "4us", "--feedback-baseline",
                     str(feedback_baseline / "stats.txt"), "--feedback-max-period", "96"))
    env = dict(os.environ, FINAL_SCALE_BATCH=str(run.parent), PYTHONDONTWRITEBYTECODE="1")
    try:
        job = subprocess.run(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             encoding="utf-8", errors="replace", check=False)
        check(run.is_dir(), f"gem5 runner did not create {run}: {job.stdout[-1600:]}")
        (run / "runner.log").write_text(job.stdout, encoding="utf-8")
        check(job.returncode == 0, f"gem5 exit {job.returncode}: {run / 'simulation.log'}")
        audit(run, baseline)
        configuration(run, case)
        return run, collect(run, baseline, case, feedback_baseline) if baseline else {}, "", round(time.monotonic() - began, 2)
    except Exception as exc:
        error = str(exc) + (f"; earlier audit: {earlier_error}" if earlier_error else "")
        if run.is_dir():
            (run / "audit_error.txt").write_text(error + "\n", encoding="utf-8")
        return run, {}, error, round(time.monotonic() - began, 2)


def entry(case, status="pending", run="", baseline="", error="", wall_seconds=""):
    return dict(fps=case.fps, cycles=case.cycles, policy=case.policy, slices=case.slices,
                window_us=100 * case.slices, status=status, run=str(run), baseline=str(baseline),
                error=error, wall_seconds=wall_seconds, outcome="missing")


def sweep(root, cases, jobs, label, manifest="results.csv", baseline_manifest="baselines.csv", reference=None,
          feedback_bases=None):
    root.mkdir(parents=True, exist_ok=True)
    rows = {case.name: entry(case) for case in cases}
    output = root / manifest
    if output.is_file():
        saved = {(int(r["fps"]), int(r["cycles"]), r["policy"], int(r["slices"])): r for r in csv_rows(output)}
        for case in cases:
            record = saved.get((case.fps, case.cycles, case.policy, case.slices))
            if record and record["status"] == "complete" and successful(Path(record["run"])):
                rows[case.name] = record

    def flush():
        atomic_csv(output, list(rows.values()))

    flush()
    baselines = {}
    by_rate = {case.fps: Case(case.fps, 0, "", case.slices) for case in cases}
    reused = None
    if reference is not None:
        check(successful(reference) and (reference / "summary.csv").is_file(), "Reusable baseline is unaudited")
        data = json.loads((reference / "run.json").read_text(encoding="utf-8"))
        config = ConfigParser(interpolation=None)
        config.read(reference / "config.ini", encoding="utf-8")
        rate = config["system.stream0"].getint("fps")
        if rate in by_rate:
            candidate = by_rate[rate]
            check(data["roi_slices"] == candidate.slices, "Reusable baseline has a different measurement interval")
            configuration(reference, candidate)
            baselines[rate] = entry(candidate, "complete", reference, wall_seconds=0)
            reused = rate
            atomic_csv(root / baseline_manifest, list(baselines.values()))
            print(f"{label} baseline {rate} Hz: reused audited CPU-only", flush=True)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        pending = {pool.submit(run_case, root, case): case for case in by_rate.values() if case.fps != reused}
        for done in as_completed(pending):
            base = pending[done]
            run, _, error, wall = done.result()
            baselines[base.fps] = entry(base, "failed" if error else "complete", run, error=error, wall_seconds=wall)
            atomic_csv(root / baseline_manifest, [baselines[key] for key in sorted(baselines)])
            print(f"{label} baseline {base.fps} Hz: {baselines[base.fps]['status']}", flush=True)
        pending = {}
        for case in cases:
            if rows[case.name]["status"] == "complete":
                continue
            parent = baselines[case.fps]
            if parent["status"] != "complete":
                rows[case.name] = entry(case, "failed", baseline=parent["run"], error=parent["error"])
                continue
            rows[case.name] = entry(case, "queued", baseline=parent["run"])
            pressure_reference = feedback_bases[case.fps] if feedback_bases else None
            pending[pool.submit(run_case, root, case, Path(parent["run"]), pressure_reference)] = case
        flush()
        for done in as_completed(pending):
            case = pending[done]
            run, result, error, wall = done.result()
            row = entry(case, "failed" if error else "complete", run, rows[case.name]["baseline"], error, wall)
            row.update({key: value for key, value in result.items() if key not in row or key == "outcome"})
            rows[case.name] = row
            flush()
            count = sum(r["status"] == "complete" for r in rows.values())
            print(f"{label} {case.name}: {row['outcome']} [{count}/{len(rows)} audited]", flush=True)
    return all(r["status"] == "complete" for r in rows.values())


def choose_long(root, additions=()):
    measured = csv_rows(root / "results.csv")
    rows = {(int(r["fps"]), int(r["cycles"]), r["policy"]): r for r in measured}
    planned = {(c.fps, c.cycles, c.policy) for c in grid()}
    check(len(measured) == len(rows) == len(planned) and rows.keys() == planned and
          all(r["status"] == "complete" for r in measured), "Complete and audit all 96 screening cases first")
    reasons = {PILOT: {"90 Hz / 64-cycle pilot"}}
    entries = []
    obligations = set()
    axes = (("fps", [[(fps, c) for fps in FPS] for c in CYCLES]),
            ("cycles", [[(fps, c) for c in CYCLES] for fps in FPS]))
    for axis, fixed_grid in axes:
        for line in fixed_grid:
            for mode in POLICIES:
                edges = []
                for left, right in zip(line, line[1:]):
                    a, b = (rows[(*p, mode)]["outcome"] for p in (left, right))
                    if (a == "pass") != (b == "pass"):
                        failure = b if a == "pass" else a
                        edge = ((left, right), (mode, axis, failure))
                        edges.append(edge)
                        obligations.add(edge[1])
                        entries.append(edge)
                if len(edges) > 1:
                    for edge, _ in edges:
                        for coord in edge:
                            reasons.setdefault(coord, set()).add(f"Non-monotonic {axis} crossings ({mode})")
    edges = {pair for pair, _ in entries}
    while obligations:
        obligations -= {key for pair, key in entries if all(p in reasons for p in pair)}
        if not obligations:
            break
        pair = min(edges, key=lambda p: (
            -len({key for edge, key in entries if edge == p and key in obligations}),
            sum(coord not in reasons for coord in p), abs(p[0][0] - 90), p))
        for coord in pair:
            reasons.setdefault(coord, set()).add("Representative adjacent crossing")
    patterns = {}
    for fps, cycles in product(FPS, CYCLES):
        pattern = tuple(rows[(fps, cycles, p)]["outcome"] for p in POLICIES)
        patterns.setdefault(pattern, []).append((fps, cycles))
    for pattern, candidates in patterns.items():
        if len(set(pattern)) > 1:
            location = min(candidates, key=lambda p: (p not in reasons, abs(p[0] - 90), CYCLES.index(p[1])))
            reasons.setdefault(location, set()).add("Contrasting strategies: " + "/".join(pattern))
    without_failure = [mode for mode in POLICIES
                       if all(rows[(fps, cycles, mode)]["outcome"] == "pass"
                              for fps, cycles in product(FPS, CYCLES))]
    if without_failure:
        reasons.setdefault((FPS[-1], CYCLES[-1]), set()).add(
            "Highest-load check for policies with no screened failure: " + "/".join(without_failure))
    extra_file = root / "additional_long.csv"
    previous = {(int(r["fps"]), int(r["cycles"])) for r in csv_rows(extra_file)} if extra_file.exists() else set()
    for point in previous | set(additions):
        check(point[0] in FPS and point[1] in CYCLES, f"Additional point outside screening matrix: {point}")
        reasons.setdefault(point, set()).add("Follow-up to a classification change in the 17 ms checks")
    if previous or additions:
        atomic_csv(extra_file, [dict(fps=p[0], cycles=p[1]) for p in sorted(previous | set(additions))])
    order = sorted(reasons, key=lambda p: (p != PILOT, abs(p[0] - 90), CYCLES.index(p[1]), p[0]))
    atomic_csv(root / "long_selection.csv", [
        dict(fps=p[0], cycles=p[1], slices=max(170, math.ceil(10_000 / p[0])), reasons="; ".join(sorted(reasons[p])))
        for p in order])
    atomic_csv(root / "crossings.csv", [
        dict(policy=key[0], axis=key[1], failure=key[2], fps_a=a[0], cycles_a=a[1], fps_b=b[0], cycles_b=b[1],
             paired_long=(a in reasons and b in reasons)) for (a, b), key in entries],
        ["policy", "axis", "failure", "fps_a", "cycles_a", "fps_b", "cycles_b", "paired_long"])
    return [Case(p[0], p[1], mode, max(170, math.ceil(10_000 / p[0]))) for p in order for mode in POLICIES]


def verify(root):
    primary = root / "results.csv"
    screening = {(int(r["fps"]), int(r["cycles"]), r["policy"]): r for r in csv_rows(primary)} if primary.is_file() else {}
    for output in (primary, root / "tail120.csv", root / "pilot.csv",
                   root / "long" / "results.csv", root / "long" / "pilot.csv"):
        if not output.exists():
            continue
        rows = csv_rows(output)
        keys = {(int(row["fps"]), int(row["cycles"]), row["policy"], int(row["slices"])) for row in rows}
        check(len(keys) == len(rows), f"Duplicate points in {output}")
        count = 0
        for row in rows:
            if row["status"] != "complete":
                continue
            case = Case(int(row["fps"]), int(row["cycles"]), row["policy"], int(row["slices"]))
            pressure_reference = Path(row.get("feedback_baseline") or row["baseline"])
            result = collect(Path(row["run"]), Path(row["baseline"]), case, pressure_reference)
            check(result["outcome"] == row["outcome"], f"Recorded classification differs: {row['run']}")
            for field, value in result.items():
                if field not in row or row[field] == "":
                    row[field] = value
            prefix = screening.get((case.fps, case.cycles, case.policy))
            if output.parent != root and prefix and prefix["status"] == "complete":
                original = csv_rows(Path(prefix["run"]) / "boundary_intervals.csv")
                longer = csv_rows(Path(row["run"]) / "boundary_intervals.csv")
                raw = [k for k in original[0] if not k.endswith("_normalized_ipc")]
                check(len(original) == 20 and all(all(a[k] == b[k] for k in raw) for a, b in zip(original, longer)),
                      f"Long window does not reproduce the first 2 ms: {row['run']}")
            count += 1
        if count == len(rows):
            atomic_csv(output, rows)
        print(f"{output.parent.name}/{output.name}: verified {count}/{len(rows)} recorded points", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("stage", choices=("pilot", "screen", "tail120", "plan", "long-pilot", "long", "verify"))
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--reference-base", type=Path)
    parser.add_argument("--extra-point", action="append", default=[], metavar="HZ,CYCLES")
    args = parser.parse_args()
    check(args.jobs > 0, "Parallelism must be positive")
    args.root = args.root.resolve()
    if args.stage == "verify":
        verify(args.root)
    elif args.stage in ("pilot", "screen", "tail120"):
        cases = grid()
        if args.stage == "pilot":
            cases = [c for c in cases if (c.fps, c.cycles) == PILOT]
            complete = sweep(args.root, cases, args.jobs, args.stage, "pilot.csv", "pilot_baseline.csv")
        elif args.stage == "tail120":
            cases = [c for c in cases if c.fps == 120]
            complete = sweep(args.root, cases, args.jobs, args.stage, "tail120.csv", "tail120_baseline.csv")
        else:
            complete = sweep(args.root, cases, args.jobs, args.stage)
        if not complete:
            raise SystemExit("Some cases are missing. Re-run this stage to resume or retry.")
    else:
        if args.stage == "long-pilot":
            cases = [Case(*PILOT, policy, 170) for policy in POLICIES]
        else:
            extra = [tuple(map(int, point.split(","))) for point in args.extra_point]
            check(all(len(point) == 2 for point in extra), "Use HZ,CYCLES for each additional point")
            cases = choose_long(args.root, extra)
        print(f"Selected {len(cases) // len(POLICIES)} matched long-window coordinates", flush=True)
        reference = args.reference_base.resolve() if args.reference_base else None
        if args.stage in ("long", "long-pilot"):
            feedback = {int(row["fps"]): Path(row["run"]) for row in csv_rows(args.root / "baselines.csv")
                        if row["status"] == "complete"}
            pilot = args.stage == "long-pilot"
            if not sweep(args.root / "long", cases, args.jobs, args.stage,
                         manifest="pilot.csv" if pilot else "results.csv",
                         baseline_manifest="pilot_baseline.csv" if pilot else "baselines.csv",
                         reference=reference, feedback_bases=feedback):
                raise SystemExit("Some long-window cases are missing. Re-run this stage to resume or retry.")
