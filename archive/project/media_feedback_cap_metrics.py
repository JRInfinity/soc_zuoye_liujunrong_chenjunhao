"""Audit raw snapshots, replay the controller arithmetic, and export the raster demand."""

import argparse
import re
from collections import defaultdict
from functools import lru_cache
from mmap import ACCESS_READ, mmap
from pathlib import Path

from check_run import l1d_read_sample
from dram_forensics import command_from
from media_boundary import Case, SLICE_TICKS, atomic_csv, configuration as archive_config, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap import CLOCK_HZ, LINES_PER_FRAME, ORIGINAL_CAP, POLICIES, RATES, REQUESTS_PER_LINE, SLICES, capacity_cap, label
from media_generalization_metrics import CORES, ratio, wait_reference
from media_order_cross_metrics import FIELDS as ORDER_FIELDS, same_cpu_pair, snapshots
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, check

GAPS = tuple(f"system.npu{i}.longestNoProgress" for i in range(2))
FIELDS = (*ORDER_FIELDS, *GAPS)
MATCH = re.compile(rb"(?:\A|\n)(" + b"|".join(re.escape(key.encode()) for key in FIELDS) + rb")[ \t]+(\d+)")
SOURCES = ("stream0", "stream1", "npu0", "npu1")
STEP_US = 100
HALF = SLICES // 2
ENCODED_FIELDS = ("slots", "isp_raster_lines", "display_raster_lines")


@lru_cache(maxsize=None)
def blocks(path, baseline=False):
    counts = {}
    with (path / "stats.txt").open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        for raw, number in MATCH.findall(data):
            key, value = raw.decode(), int(number)
            if key == "simTicks":
                block = counts[value] = {}
            block[key] = value
    check(list(counts) == list(range(SLICE_TICKS, (SLICES + 1) * SLICE_TICKS, SLICE_TICKS)), f"Invalid raw snapshots: {path}")
    if not baseline:
        check(all(set(block) == set(FIELDS) for block in counts.values()), f"Missing audit counters: {path}")
    return list(counts.values())


def remove_options(argv, split=()):
    options = set(split)
    return [arg for i, arg in enumerate(argv) if not arg.startswith("--outdir=") and
            arg not in options and (i == 0 or argv[i - 1] not in options)]


def validate(entry, path, base):
    fps, policy, cap = int(entry["fps"]), entry["policy"], int(entry["cap"])
    data, b = info(path), info(base)
    cfg, base_cfg = configuration(path), configuration(base)
    archive_config(base, Case(fps, 0, "", SLICES))
    check(same_cpu_pair(data, b) and data["roi_end"] == b["roi_end"] and data["roi_slices"] == SLICES and
          data["roi_end"] - data["roi_start"] == SLICES * SLICE_TICKS and data["cause"] == "simulate() limit reached" and
          data["stream_types"] == ["isp", "display"] and data["mode"] == "performance" and data["cpu_count"] == 4 and
          data["npu_count"] == 2 and data["memory_channels"] == 1 and data["wait_stats"] and
          data["clock_period_ticks"] == 1000 and data["ticks_per_second"] == 10**12 and
          data["roi_start"] - data["workbegin"] == 50_000_000 and data["npu_start_ticks"] == [data["workbegin"]] * 2 and
          [s[-1] for s in data["stream_start"]] == [data["workbegin"], data["roi_start"]], f"Configuration or ROI drift: {path}")
    for section in ("system.l2cache", "system.mem_ctrl", "system.mem_ctrl.dram", "system.clk_domain"):
        check(dict(cfg[section]) == dict(base_cfg[section]), f"Hardware differs from CPU-only: {path} {section}")
    for index in range(2):
        stream = cfg[f"system.stream{index}"]
        check(tuple(stream.getint(k) for k in ("fps", "width", "height", "pixel_bytes", "buffer_lines", "phase", "prefill", "processing",
                                               "max_in_flight", "ring_lines")) == (fps, 1920, 1080, 3, 3, 0, 50_000_000, 2_000_000, 8, 64) and
              stream.getboolean("read") == bool(index) and not stream.getboolean("paced") and stream.getboolean("trace_losses"),
              f"Wrong media geometry or line clock: {path}")
        npu = cfg[f"system.npu{index}"]
        check(tuple(npu.getint(k) for k in ("compute_cycles", "max_in_flight", "output_ring_tiles", "reserved_pages", "pair_limit",
                                            "delay_x1_cycles")) == (16, 8, 64, 17, 0, 0), f"NPU profile changed: {path}")
    gate = cfg["system.dma_budget"]
    check((gate.getboolean("real_time"), gate.getboolean("dynamic")) == (policy == "rt", policy != "rt") and
          not any(gate.getboolean(flag) for flag in ("borrow", "npu_round_robin")) and gate.getint("age_slots") == 32 and
          (policy == "rt" or gate.getint("service") == 4_000_000) and
          gate.getint("media_guard_tail") == (1_024_000 if policy == "guard1024" else 0), f"Wrong arbitration policy: {path}")
    command = command_from(path)
    archive = command_from(Path(entry["source"]))
    ignored = ("--feedback-max-period",) if fps < 120 else ("--feedback-max-period", "--feedback-baseline", "--stream-fps")
    check(remove_options(command, ignored) == remove_options(archive, ignored) and
          command[command.index("--feedback-baseline") + 1] == str(Path(entry["calibration"]) / "stats.txt") and
          command[command.index("--feedback-max-period") + 1] == str(cap) and command[command.index("--stream-fps") + 1] == str(fps) and
          data["budget_period"] == 24 and len(data["feedback"]) == SLICES and not data["replay_periods"], f"Wrong CLI or controller: {path}")
    return data, cfg


def delta(a, b, field):
    return a[field] - b.get(field, 0)


def trace_slices(entry, path, data, raw, denominator):
    fps, cap = int(entry["fps"]), int(entry["cap"])
    demand_per_second = 2 * REQUESTS_PER_LINE * LINES_PER_FRAME * fps
    calibration = wait_reference(fps)
    periods = [log["period_cycles"] for log in data["feedback"]]
    epochs = [source[-1] for source in data["stream_start"]]
    previous, previous_base, last_wait = {}, {}, [(0, 0)] * 4
    period, last_tick = 24, data["roi_start"]
    result = []
    for i, (a, b, log, plan) in enumerate(zip(raw, denominator, data["feedback"], opportunities(periods, data), strict=True), 1):
        read_counts = [l1d_read_sample(a, core) for core in CORES]
        waits = [(now[0] - old[0]) / (now[1] - old[1]) / ref
                 for now, old, ref in zip(read_counts, last_wait, calibration, strict=True)]
        max_wait = max(waits)
        unbounded = period + 4 if max_wait > 1.12 else max(8, period - 4) if max_wait < 1.05 else period
        next_period = min(cap, unbounded)
        clipped = next_period < unbounded
        tick = data["roi_start"] + a["simTicks"]
        check(log == dict(period_cycles=period, next_period_cycles=next_period, core_wait_ratios=waits, tick=tick),
              f"Feedback arithmetic differs: {path} slice {i}")

        counts = {field.removeprefix("system."): delta(a, previous, field) for field in ORDER_FIELDS[1:]}
        slots, grants = (counts[f"dma_budget.{name}"] for name in ("slots", "grants"))
        check(all(value >= 0 for value in counts.values()) and slots == plan["expected_slots"] and 0 <= grants <= slots and
              grants == sum(counts[f"{source}.newRequests"] for source in SOURCES), f"Slot/request count mismatch: {path} slice {i}")
        guard = [counts[f"dma_budget.mediaGuard{x}"] for x in ("Triggers", "Overrides", "FromNpu", "OverAging")]
        check(0 <= guard[2] <= guard[1] <= guard[0] <= grants and 0 <= guard[3] <= guard[1] and
              (entry["policy"] == "guard1024" or guard[0] == 0), f"Invalid guard counts: {path} slice {i}")

        raster = [counts[f"stream{j}.rasterLines"] for j in range(2)]
        for j, observed in enumerate(raster):
            media = f"stream{j}"
            # The exported series above is always from the original counters. The raster clock is an independent check.
            expected = ((tick - epochs[j]) * LINES_PER_FRAME * fps // data["ticks_per_second"] -
                        (last_tick - epochs[j]) * LINES_PER_FRAME * fps // data["ticks_per_second"])
            check(observed == expected and 0 <= observed < 16 and all(counts[f"{media}.{kind}"] % 64 == 0
                  for kind in ("issuedBytes", "responseBytes")), f"Raster or 64-byte counter mismatch: {path} slice {i} source {j}")
        result.append(dict(slice=i, start_us=(i-1)*STEP_US, end_us=i*STEP_US, start_tick=last_tick, end_tick=tick,
                           period_cycles=period, next_period_cycles=next_period, cap_clipped=int(clipped),
                           ideal_capacity_overload=int(period * demand_per_second > CLOCK_HZ),
                           max_wait_ratio=max_wait, max_wait_core=CORES[waits.index(max_wait)],
                           slots=slots, grants=grants, isp_raster_lines=raster[0], display_raster_lines=raster[1],
                           **{f"{core}_wait_ratio": wait for core, wait in zip(CORES, waits, strict=True)}, **counts,
                           **{f"{core}_ratio": ratio(a, b, core, previous, previous_base) for core in CORES}))
        period, previous, previous_base, last_wait, last_tick = next_period, a, b, read_counts, tick
    for j, stream in enumerate(("isp", "display")):
        before, after = (dict(zip(SNAP, data[f"stream_{timing}"][j], strict=True)) for timing in ("start", "end"))
        check(sum(row[f"{stream}_raster_lines"] for row in result) == after["raster"] - before["raster"] and
              sum(row[f"stream{j}.newRequests"] for row in result) == after["grants"] - before["grants"],
              f"Raw stream counters disagree with endpoint snapshots: {path} {stream}")
    return result, periods


def window_metrics(raw, denominator, intervals, start, end):
    a, b = raw[end-1], denominator[end-1]
    before, b_before = (raw[start-1], denominator[start-1]) if start else ({}, {})
    ratios = {f"{core}_ratio": ratio(a, b, core, before, b_before) for core in CORES}
    metrics = dict(slots=delta(a, before, "system.dma_budget.slots"), grants=delta(a, before, "system.dma_budget.grants"),
                   **ratios, min_ipc=min(ratios.values()),
                   worst_slice_ipc=min(interval[k] for interval in intervals[start:end] for k in ratios),
                   npu0_tiles=delta(a, before, "system.npu0.completedTiles"), npu1_tiles=delta(a, before, "system.npu1.completedTiles"),
                   isp_loss=delta(a, before, "system.stream0.overflowLines"), display_loss=delta(a, before, "system.stream1.underflowLines"),
                   isp_raster_lines=delta(a, before, "system.stream0.rasterLines"), display_raster_lines=delta(a, before, "system.stream1.rasterLines"),
                   guard_overrides=delta(a, before, "system.dma_budget.mediaGuardOverrides"))
    metrics["passes"] = int(metrics["min_ipc"] >= .9 and not (metrics["isp_loss"] or metrics["display_loss"]))
    return metrics


def evaluate(entry, path, base, output):
    data, cfg = validate(entry, path, base)
    raw, denominator = blocks(path), blocks(base, baseline=True)
    intervals, periods = trace_slices(entry, path, data, raw, denominator)
    anchors = {key: int(entry[key]) if key in ("fps", "cap") else entry[key]
               for key in ("case", "fps", "policy", "cap", "origin")}
    full = window_metrics(raw, denominator, intervals, 0, SLICES)
    first_cap = next((r["slice"] for r in intervals if r["cap_clipped"]), None)
    main = dict(**anchors, peak_period=max(periods), overload_slices=sum(row["ideal_capacity_overload"] for row in intervals),
                first_cap_slice=first_cap or "")
    main.update({key: full[key] for key in ("slots", "grants", *(f"{core}_ratio" for core in CORES),
                                          "min_ipc", "worst_slice_ipc", "npu0_tiles", "npu1_tiles")})
    main.update({f"max_gap{i}_us": raw[-1][field] / 1e6 for i, field in enumerate(GAPS)})
    main.update({key: full[key] for key in ("isp_loss", "display_loss", "passes")})
    losses = miss_rows(path, entry["case"], cfg, data, intervals, periods)
    check(len(losses) == full["isp_loss"] + full["display_loss"], f"Loss events disagree with totals: {path}")
    end = dict(**anchors, window_us=SLICES * STEP_US, run=str(path), baseline=str(base),
               capacity_period_unrounded=CLOCK_HZ / (2 * REQUESTS_PER_LINE * LINES_PER_FRAME * int(entry["fps"])),
               first_cap_decision_us=first_cap * STEP_US if first_cap else "",
               first_cap_effective_slice=first_cap+1 if first_cap and first_cap < SLICES else "")
    for j, stream in enumerate(("isp", "display")):
        first_loss = next((r for r in losses if r["source"] == stream), None)
        end.update({f"{stream}_first_loss_us": first_loss["roi_elapsed_us"] if first_loss else "",
                    f"{stream}_first_loss_period": first_loss["issue_period_cycles"] if first_loss else ""})
        for edge in ("start", "end"):
            profile = dict(zip(SNAP, data[f"stream_{edge}"][j], strict=True))
            end.update({f"{stream}_{edge}_{key}": profile[key] for key in ("epoch", "queued", "ready", "buffered", "inflight", "retained")})

    halves = []
    for side, start, stop in (("first17", 0, HALF), ("last17", HALF, SLICES)):
        row = dict(**anchors, half=side, first_slice=start+1, last_slice=stop,
                   peak_period=max(periods[start:stop]), overload_slices=sum(r["ideal_capacity_overload"] for r in intervals[start:stop]))
        half = window_metrics(raw, denominator, intervals, start, stop)
        for core in CORES:
            for field, short in (("commitStats0.numInsts", "insts"), ("numCycles", "cycles")):
                key = f"system.{core}.{field}"
                row[f"{core}_{short}"] = delta(raw[stop-1], raw[start-1] if start else {}, key)
                row[f"{core}_base_{short}"] = delta(denominator[stop-1], denominator[start-1] if start else {}, key)
        halves.append(row | half)
    for metric in ("slots", "grants", "npu0_tiles", "npu1_tiles", "isp_loss", "display_loss", "isp_raster_lines", "display_raster_lines"):
        check(sum(row[metric] for row in halves) == full[metric], f"Halves do not sum to whole: {path} {metric}")
    atomic_csv(output / f"{entry['case']}_increments.csv", intervals)
    atomic_csv(output / f"{entry['case']}_absolute.csv", [dict(slice=i, absolute_tick=data["roi_start"]+r["simTicks"], **r)
                for i, r in enumerate(raw, 1)])
    print(f"{entry['case']}: max={main['peak_period']}, tiles={full['npu0_tiles']+full['npu1_tiles']}, "
          f"loss={full['isp_loss']}/{full['display_loss']}, pass={full['passes']}", flush=True)
    return main, end, halves, intervals, losses


def paired(fps, policy, original, capped):
    cap = capacity_cap(fps)
    original_path, capped_path = Path(original[1]["run"]), Path(capped[1]["run"])
    before, after = info(original_path), info(capped_path)
    old_cfg, new_cfg = configuration(original_path), configuration(capped_path)
    check(old_cfg.sections() == new_cfg.sections(), f"Cap pair changed SimObject sections: {fps}, {policy}")
    differences = {(section, field) for section in old_cfg.sections() for field in old_cfg[section].keys() | new_cfg[section].keys()
                   if old_cfg[section].get(field) != new_cfg[section].get(field)}
    # The two freestanding CPU binaries have only the exit syscall and never inspect the working directory.
    check(differences <= {(f"system.{core}.workload", "cwd") for core in CORES} and
          remove_options(command_from(original_path), ("--feedback-max-period",)) ==
          remove_options(command_from(capped_path), ("--feedback-max-period",)) and
          before["stream_start"] == after["stream_start"], f"Cap pair changed input/hardware: {fps}, {policy}, {differences}")
    for source in ("npu0", "npu1"):
        start = (source, before["roi_start"])
        check(snapshots(original_path)[start] == snapshots(capped_path)[start], f"Cap pair changed NPU warmup: {fps} {policy}")

    first_unbounded_decision = next((i for i, log in enumerate(before["feedback"], 1) if log["next_period_cycles"] > cap), None)
    first_effective = next((i for i, (a, b) in enumerate(zip(before["feedback"], after["feedback"], strict=True), 1)
                            if a["period_cycles"] != b["period_cycles"]), None)
    expected_effective = first_unbounded_decision+1 if first_unbounded_decision and first_unbounded_decision < SLICES else None
    check(first_effective == expected_effective and (capped[0]["first_cap_slice"] or None) == first_unbounded_decision,
          f"Unexpected first effective cap: {fps}, {policy}")
    prefix = first_effective-1 if first_effective else SLICES
    for i, (a, b, a_log, b_log) in enumerate(zip(blocks(original_path)[:prefix], blocks(capped_path)[:prefix],
                                                before["feedback"][:prefix], after["feedback"][:prefix], strict=True), 1):
        check(a == b and a_log["core_wait_ratios"] == b_log["core_wait_ratios"] and
              (a_log["next_period_cycles"] == b_log["next_period_cycles"] or i == first_unbounded_decision),
              f"Cap changed raw counters or feedback before it could take effect: {fps}, {policy}, slice {i}")
    if first_effective is None:
        check(before["stream_end"] == after["stream_end"] and snapshots(original_path) == snapshots(capped_path),
              f"Cap changed endpoints despite matching period sequences: {fps}, {policy}")
    reference = before["feedback"][first_unbounded_decision-1] if first_unbounded_decision else None
    modified = after["feedback"][first_unbounded_decision-1] if first_unbounded_decision else None
    base, limited = original[0], capped[0]
    return dict(fps=fps, policy=policy, cap=cap, reference_peak=base["peak_period"], capped_peak=limited["peak_period"],
                first_clip_decision_slice=first_unbounded_decision or "",
                first_clip_decision_us=first_unbounded_decision*STEP_US if first_unbounded_decision else "",
                first_changed_active_slice=first_effective or "", matched_raw_slices=prefix, raw_fields=len(FIELDS),
                workload_cwd_differences=len(differences),
                reference_next_period=reference["next_period_cycles"] if reference else "",
                capped_next_period=modified["next_period_cycles"] if modified else "",
                matching_input_max_wait_ratio=max(reference["core_wait_ratios"]) if reference else "",
                exact_full_window=int(first_effective is None), original_pass=base["passes"], capped_pass=limited["passes"],
                delta_slots=limited["slots"]-base["slots"], delta_grants=limited["grants"]-base["grants"],
                delta_npu_tiles=sum(limited[k]-base[k] for k in ("npu0_tiles", "npu1_tiles")),
                delta_isp_loss=limited["isp_loss"]-base["isp_loss"], delta_display_loss=limited["display_loss"]-base["display_loss"])


def compact(fps, evaluated):
    series = {}
    for policy in POLICIES:
        for cap in (ORIGINAL_CAP, capacity_cap(fps)):
            key = fps, policy, cap
            if key in evaluated:
                series[key] = tuple(tuple(row[field] for row in evaluated[key][3]) for field in ENCODED_FIELDS)
    rows = []
    canonical = next(iter(series.values()), None)
    for (_, policy, cap), streams in series.items():
        slots, isp, display = streams
        check(len(slots) == len(isp) == len(display) == SLICES and streams[1:] == canonical[1:],
              f"Raster sequences differ by policy or cap: {fps}, {policy}, {cap}")
        rows.append(dict(fps=fps, policy=policy, cap=cap, slot_counts="|".join(map(str, slots)),
                         isp_raster_deltas="".join(f"{n:x}" for n in isp), display_raster_deltas="".join(f"{n:x}" for n in display)))
    audit = (dict(fps=fps, checked_cases=len(rows), matched_slices_per_source=SLICES,
                  isp_total=sum(canonical[1]), display_total=sum(canonical[2]), exact_match=1) if rows else None)
    return rows, audit


def key_rt(evaluated):
    original = evaluated.get((75, "rt", ORIGINAL_CAP))
    capped = evaluated.get((75, "rt", capacity_cap(75)))
    if not original or not capped:
        return []
    first = min(event["interval"] for event in original[4])
    rows = []
    for i in range(max(first-8, 1), min(first+8, SLICES)+1):
        for limit in (original, capped):
            r = limit[3][i-1]
            rows.append(dict(case=limit[0]["case"], cap=limit[0]["cap"], **{key: r[key] for key in
                             ("slice", "start_us", "end_us", "period_cycles", "next_period_cycles", "cap_clipped",
                              "max_wait_ratio", "max_wait_core", "slots", "grants", "isp_raster_lines", "display_raster_lines")},
                             isp_requests=r["stream0.newRequests"], display_requests=r["stream1.newRequests"],
                             npu0_tiles=r["npu0.completedTiles"], npu1_tiles=r["npu1.completedTiles"],
                             isp_loss=r["stream0.overflowLines"], display_loss=r["stream1.underflowLines"]))
    return rows


def audit(batch, partial):
    plan = csv_rows(batch / "pairing.csv")
    records = {row["case"]: row for row in csv_rows(batch / "cases_manifest.csv")}
    found = {name: Path(row["run"]) for name, row in records.items() if row["status"] == "complete"}
    check(len(plan) == 31 and len(records) == 19 and all(successful(path) for path in found.values()), "Invalid batch or completed runs")
    base120 = found.get(label(120, "cpu-only", ""))
    if base120:
        check(not info(base120)["feedback"] and info(base120)["mode"] == "cpu-only" and
              not info(base120)["replay_periods"], "120 Hz CPU-only baseline is active")
    output = batch / "intervals"
    output.mkdir(exist_ok=True)
    evaluated = {}
    for entry in sorted((r for r in plan if r["policy"] in POLICIES), key=lambda r:
                        (int(r["fps"]), POLICIES.index(r["policy"]), int(r["cap"]) != ORIGINAL_CAP)):
        fps, policy, cap = int(entry["fps"]), entry["policy"], int(entry["cap"])
        path = Path(entry["source"]) if entry["origin"] == "reused" else found.get(entry["case"])
        base = Path(entry["baseline"]) if fps != 120 else base120
        if not path or not base:
            check(partial, f"Incomplete case or baseline: {entry['case']}")
            continue
        check(successful(path) and successful(base), f"Run failed: {path}")
        evaluated[fps, policy, cap] = evaluate(entry, path, base, output)
    pairs = [paired(fps, p, evaluated[fps, p, ORIGINAL_CAP], evaluated[fps, p, capacity_cap(fps)]) for fps in RATES for p in POLICIES
             if (fps, p, ORIGINAL_CAP) in evaluated and (fps, p, capacity_cap(fps)) in evaluated]
    suffix = ".partial" if partial else ""
    raster_audit = []
    for fps in RATES:
        compact_rows, comparison = compact(fps, evaluated)
        if compact_rows:
            atomic_csv(batch / f"raster_slots_f{fps}{suffix}.csv", compact_rows)
            raster_audit.append(comparison)
    for name, rows in (("results", [item[0] for item in evaluated.values()]), ("endpoint_details", [x[1] for x in evaluated.values()]),
                       ("halves", [y for x in evaluated.values() for y in x[2]]),
                       ("loss_events", [y for x in evaluated.values() for y in x[4]]), ("precap_pair_audit", pairs),
                       ("raster_audit", raster_audit), ("f75_rt_key_slices", key_rt(evaluated))):
        if rows:
            atomic_csv(batch / f"{name}{suffix}.csv", rows)
    if not partial:
        check(len(evaluated) == 30 and len(pairs) == 15 and len(found) == 19 and
              all(row["checked_cases"] == 6 for row in raster_audit), "Incomplete ablation results")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    audit(args.batch.resolve(), args.partial)
