"""Validate guard counters, replay slots, live feedback, and paired outcomes."""

import argparse
import re
import shlex
from itertools import groupby
from pathlib import Path

from check_run import l1d_read_sample, read_stats
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_crossover import INTERVALS, info, opportunities
from media_crossover_report import configuration
from media_guard import REFERENCE, baseline, boundary_row, compare_disabled, feedback_baseline, new_cases, old_cases, old_path
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, audit, check, integer

GUARD = ("Triggers", "Overrides", "FromNpu", "OverAging")
CORES = tuple(f"cpu{i}" for i in range(4))
FIELDS = re.compile(rb"^(simTicks|system\.dma_budget\.mediaGuard\w+|"
                    rb"system\.cpu[0-3]\.dcache\.ReadReq\.(?:missLatency|misses)::cpu[0-3]\.data)\s+(\d+)")


def counter_blocks(run):
    blocks = {}
    with (run / "stats.txt").open("rb") as raw:
        for line in raw:
            match = FIELDS.match(line)
            if not match:
                continue
            key, value = match.groups()
            if key == b"simTicks":
                state = {}
                blocks[int(value)] = state
            else:
                state[key.decode()] = int(value)
    return blocks


def setup(case, run, new):
    cfg, data = configuration(run), info(run)
    hardware = Path(boundary_row(case.fps, "slack")["run"])
    ref, reference_cfg = info(hardware), configuration(hardware)
    check(all(data[key] == ref[key] for key in ("mode", "binaries", "cpu_count", "npu_count", "memory_channels",
                                               "workbegin", "workbegin_ticks", "roi_start", "roi_end", "roi_slices",
                                               "npu_start_ticks", "clock_period_ticks", "ticks_per_second", "stream_types")),
          f"Changed system or ROI: {run}")
    check(cfg.sections() == reference_cfg.sections(), f"Changed SimObjects: {run}")
    ignore = {"system.stream0": {"phase", "trace_first", "trace_count", "trace_losses"},
              "system.stream1": {"trace_first", "trace_count", "trace_losses"},
              "system.dma_budget": {"dynamic", "real_time", "service", "media_guard_tail"},
              "system.npu0": {"input_file"}, "system.npu1": {"input_file"}}
    for section in cfg.sections():
        excluded = ignore.get(section, ())
        check({k: v for k, v in cfg[section].items() if k not in excluded} ==
              {k: v for k, v in reference_cfg[section].items() if k not in excluded}, f"Different {section}: {run}")
    for i, phase in enumerate((case.isp_delay, 0)):
        stream = cfg[f"system.stream{i}"]
        check(stream.getint("phase") == phase and stream.getint("fps") == case.fps,
              f"Incorrect media clock parameters: {run}")
        epoch = data["workbegin"] + phase + (stream.getint("prefill") if i else 0)
        check(all(data[s][i][SNAP.index("epoch")] == epoch for s in ("stream_start", "stream_end")),
              f"Incorrect media epoch: {run}")
        npu = f"system.npu{i}"
        check(cfg[npu].getint("compute_cycles") == 16 and Path(cfg[npu]["input_file"]).read_bytes() ==
              Path(reference_cfg[npu]["input_file"]).read_bytes(), f"Changed NPU workload: {run}")
    dma = cfg["system.dma_budget"]
    rt = case.variant == "rt"
    check(data["dma_policy"] == ("rt" if rt else "slack") and dma.getboolean("real_time") == rt and
          dma.getboolean("dynamic") != rt and data["budget_period"] == 24 and
          dma.getint("media_guard_tail", fallback=0) == case.guard * 1000 and
          (rt or dma.getint("service") == case.service * 10**6), f"Wrong policy or guard setting: {run}")
    if new or case.loop == "closed":
        args = shlex.split((run / "command.txt").read_text())
        if case.loop == "closed":
            check(args[args.index("--feedback-baseline") + 1] == str(feedback_baseline(case.fps)) and
                  args[args.index("--feedback-max-period") + 1] == "96" and "--budget-track" not in args,
                  f"Wrong live feedback arguments: {run}")
        else:
            check("--feedback-baseline" not in args and "--budget-track" in args, f"Replay was not requested: {run}")
    return cfg, data, hardware


def feedback_track(case, run, data, blocks):
    check(not data["replay_periods"] and len(data["feedback"]) == INTERVALS, f"Missing real feedback: {run}")
    cpu_stats = read_stats(feedback_baseline(case.fps))
    reference = [total / count for total, count in (l1d_read_sample(cpu_stats, core) for core in CORES)]
    last = [(0, 0)] * len(CORES)
    period = 24
    sample = []
    for entry, elapsed in zip(data["feedback"], sorted(blocks)):
        current = [l1d_read_sample(blocks[elapsed], core) for core in CORES]
        ratios = [(a[0] - b[0]) / (a[1] - b[1]) / r for a, b, r in zip(current, last, reference)]
        maximum = max(ratios)
        following = min(96, period + 4) if maximum > 1.12 else max(8, period - 4) if maximum < 1.05 else period
        check(entry["tick"] == data["roi_start"] + elapsed and entry["period_cycles"] == period and
              entry["next_period_cycles"] == following and entry["core_wait_ratios"] == ratios,
              f"Incorrect live feedback arithmetic or clock: {run} at {elapsed}")
        sample.append(period)
        last, period = current, following
    return list(opportunities(sample, data))


def interval_data(case, run, data, open_plan, denom):
    blocks = counter_blocks(run)
    measured, ref = csv_rows(run / "slices.csv"), csv_rows(denom / "slices.csv")
    check(len(blocks) == len(measured) == len(ref) == INTERVALS, f"Incomplete 100 μs data: {run}")
    if case.loop == "open":
        check(not data["feedback"] and data["replay_periods"] == [row["period_cycles"] for row in open_plan],
              f"Used the wrong open track: {run}")
        plan = open_plan
    else:
        plan = feedback_track(case, run, data, blocks)
    previous = [0] * len(GUARD)
    for actual, expected, base in zip(measured, plan, ref):
        i = expected["slice"]
        elapsed = expected["end_tick"] - data["roi_start"]
        check(int(actual["slice"]) == i and float(actual["elapsed_us"]) == elapsed / 1e6 and
              actual["elapsed_us"] == base["elapsed_us"] and int(actual["slots"]) == expected["expected_slots"],
              f"Gate mismatch at {run} slice {i}")
        actual["period_cycles"] = expected["period_cycles"]
        actual["expected_slots"] = expected["expected_slots"]
        for core in CORES:
            key = f"{core}_ipc"
            actual[f"{core}_ratio"] = float(actual[key]) / float(base[key])
        total = [integer(blocks[elapsed], f"system.dma_budget.mediaGuard{suffix}") for suffix in GUARD]
        delta = [a - b for a, b in zip(total, previous)]
        triggers, overrides, from_npu, over_age = delta
        check(0 <= from_npu <= overrides <= triggers <= int(actual["grants"]) <= int(actual["slots"]) and
              0 <= over_age <= overrides and (case.guard or not triggers), f"Inconsistent guard counts at {run} slice {i}")
        actual.update({f"guard_{suffix}": value for suffix, value in zip(GUARD, delta)})
        previous = total
    return measured, previous


def collect(root, case, run, new, open_plan):
    cfg, data, hardware = setup(case, run, new)
    denom = baseline(case.fps)
    if new:
        summary = audit(run, denom)
        check(csv_rows(run / "dma_regions.csv") == csv_rows(hardware / "dma_regions.csv"), f"Changed DMA buffers: {run}")
        if case.variant == "disabled-regression":
            cols = compare_disabled(run, INTERVALS, open_plan)
            atomic_csv(root / "disabled_full.csv", [dict(match=True, intervals=INTERVALS, fields=cols, original=str(REFERENCE))])
    else:
        summary = csv_rows(run / "summary.csv")[0]
    rows, guard = interval_data(case, run, data, open_plan, denom)
    slots, grants = (sum(int(row[key]) for row in rows) for key in ("slots", "grants"))
    check((slots, grants) == (int(summary["slots"]), int(summary["grants"])), f"Gate totals differ: {run}")
    if new:
        losses = miss_rows(run, case.name, cfg, data, rows, [row["period_cycles"] for row in rows])
        atomic_csv(run / "guard_intervals.csv", rows)
        atomic_csv(run / "guard_losses.csv", losses,
                   fields=list(losses[0]) if losses else ("case", "source", "raster_tick"))
    cores = csv_rows(run / "cpu.csv")
    npus = csv_rows(run / "npu.csv")
    ips, displays = int(summary["overflow"]), int(summary["underflow"])
    minimum = min(float(cpu["normalized_ipc"]) for cpu in cores)
    total = sum(int(npu["tiles"]) for npu in npus)
    result = dict(case=case.name, origin="new" if new else "reused", fps=case.fps, phase=case.phase,
                  isp_phase_ticks=case.isp_delay,
                  variant=case.variant, guard_ns=case.guard, service_us="" if case.variant == "rt" else case.service,
                  min_ipc=minimum, worst_100us_ipc=min(row[f"{core}_ratio"] for row in rows for core in CORES))
    for core, row in zip(CORES, cores):
        result.update({f"{core}_ipc": row["ipc"], f"{core}_ratio": row["normalized_ipc"]})
    result.update(isp_loss=ips, display_loss=displays, npu0_tiles=npus[0]["tiles"], npu1_tiles=npus[1]["tiles"],
                  tiles_s=total * data["ticks_per_second"] / (data["roi_end"] - data["roi_start"]))
    for i, npu in enumerate(npus):
        longest = max((sum(1 for _ in group) for empty, group in groupby(rows, lambda r: int(r[f"npu{i}_tiles"]) == 0)
                       if empty), default=0)
        result.update({f"npu{i}_empty_100us": longest, f"npu{i}_max_gap_us": npu["longest_no_progress_us"]})
    result.update(slots=slots, grants=grants, max_period=max(row["period_cycles"] for row in rows),
                  **{f"guard_{suffix}": count for suffix, count in zip(GUARD, guard)},
                  passes=int(minimum >= .9 and not (ips or displays)), run=str(run.relative_to(PROJECT / "runs")))
    print(f"{case.name}: {ips}/{displays} lines lost; {total} NPU tiles; guard {guard}", flush=True)
    return result


def report(root, partial):
    manifest = {row["case"]: row for row in csv_rows(root / "manifest.csv")}
    common = [{key: int(value) for key, value in row.items()} for row in csv_rows(root / "open_track.csv")]
    for loop in ("open", "closed"):
        results = []
        cases = sorted((c for c in old_cases() + new_cases() if c.loop == loop),
                       key=lambda c: (c.fps, c.phase != "original", c.variant))
        for case in cases:
            new = case.name in manifest
            if new and manifest[case.name]["status"] != "complete":
                check(partial, f"Incomplete {case.name}: see manifest.csv")
                continue
            run = Path(manifest[case.name]["run"]) if new else old_path(case)
            check(successful(run), f"Missing completed run: {run}")
            results.append(collect(root, case, run, new, common))
        atomic_csv(root / f"{loop}_results.csv", results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    report(args.batch.resolve(), args.partial)
