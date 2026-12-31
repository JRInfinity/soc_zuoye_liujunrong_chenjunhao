"""Reconstruct the live bandwidth decisions for each physical core and workload."""

import argparse
from collections import Counter
from fractions import Fraction
from itertools import groupby, product
from pathlib import Path

from check_run import l1d_read_sample, read_stats
from dram_forensics import command_from
from media_boundary import Case, SLICE_TICKS, atomic_csv, configuration as archive_config, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import GAPS, blocks, remove_options, window_metrics
from media_generalization_metrics import CORES, CORE_FIELDS
from media_order_cross_metrics import PER_TILE, SOURCES, point_metrics, same_cpu_pair
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_stage1 import BASE, CALIBRATION, PHASES, POLICIES, option, original
from phase_reversal_stage1_metrics import COMMON_CONFIG, WINDOWS, endpoints, longest_empty_slices, progress, region_lines, transport_slices
from phase_reversal_stage2 import BASE_CASE, CAL_CASE, audit_stage1
from scale_metrics import SNAP, check


LAYOUTS = ("original", "swapped")
LINE = 5760
SLICES = 340
STEP = 100
TIMELINE = ("slice", "period", "wait0", "wait1", "wait2", "wait3", "slots", "isp_new", "display_new", "tiles0", "tiles1")


def identity(r):
    return {key: r[key] for key in ("case", "layout", "phase", "policy")}


def validate_hardware(a, b):
    sections = (*COMMON_CONFIG, "system.l2bus", *(f"system.{c}{tail}" for c in CORES for tail in ("", ".dcache", ".icache", ".isa")))
    check(all(dict(a[key]) == dict(b[key]) for key in sections), "Changed CPU/cache/DRAM parameters")


def workload_rows(label, run):
    data, cfg = info(run), configuration(run)
    rows = []
    for i, elf in enumerate(data["binaries"]):
        c = cfg[f"system.cpu{i}.workload"]
        name = Path(elf).name
        check(c["cmd"] == elf and int(c["pid"]) == 100+i and name in ("pointer_chase", "streaming"), f"Wrong process assignment: {run}")
        rows.append(dict(case=label, cpu=i, workload=name, pid=100+i, binary=elf, pointer_ring_bytes=4*2**20 if name == "pointer_chase" else 0,
                         stream_sweep_working_set_bytes=6*2**20 if name == "streaming" else 0, auxiliary_init_bytes=2**18 if name == "pointer_chase" else 0))
    return rows


def baselines(layout, cal, base):
    a, b = (archive_config(r, Case(75, 0, "", n)) for r, n in ((cal, 20), (base, SLICES)))
    expected = ["pointer_chase", "streaming"] if layout == "original" else ["streaming", "pointer_chase"]
    check(successful(cal) and successful(base) and same_cpu_pair(a, b) and a["workbegin"] == b["workbegin"] and
          [Path(s).name for s in a["binaries"]] == expected*2 and len(a["workbegin_ticks"]) == 4 and
          a["workbegin_ticks"][-1] == a["workbegin"] and a["roi_end"] - a["roi_start"] == 20*SLICE_TICKS,
          f"Unpaired baseline: {layout}")
    validate_hardware(configuration(cal), configuration(base))
    sample = read_stats(cal/"stats.txt")
    raw = blocks(base, baseline=True)
    short = [{k: int(v) for k, v in counter.items() if k in CORE_FIELDS or k == "simTicks"}
             for counter in iter_short(cal)]
    core_subset = lambda rows: [{k: r[k] for k in ("simTicks", *CORE_FIELDS)} for r in rows]
    check(len(short) == 20 and core_subset(short) == core_subset(raw[:20]), f"2 ms / 34 ms CPU-only prefix differs: {layout}")
    result = []
    for i, core in enumerate(CORES):
        total, count = l1d_read_sample(sample, core)
        check(total > 0 and count > 0, f"Missing wait calibration: {cal}, {core}")
        row = dict(layout=layout, cpu=i, workload=expected[i%2], workbegin=a["workbegin"], roi_start=a["roi_start"],
                   wait_ticks_2ms=total, read_misses_2ms=count, wait_per_miss_ticks=total/count,
                   ipc_34ms=raw[-1][f"system.{core}.commitStats0.numInsts"]/raw[-1][f"system.{core}.numCycles"],
                   prefix_slices_verified=len(short), calibration_source=str(cal), ipc_source=str(base))
        result.append(row)
    return raw, [row["wait_per_miss_ticks"] for row in result], result


def iter_short(cal):
    from check_run import read_stat_blocks

    for block in read_stat_blocks(cal/"stats.txt"):
        if "simTicks" in block and int(block["simTicks"]) in range(SLICE_TICKS, 21*SLICE_TICKS, SLICE_TICKS):
            yield block


def reconstruct(data, raw, increments, calibration, plan, run, programs):
    previous_wait = [(0, 0)]*4
    period, next_gate = 24, data["workbegin"] + (50_000_000//24_000+1)*24_000
    for i, (entry, stats, row, schedule) in enumerate(zip(data["feedback"], raw, increments, plan, strict=True), 1):
        current = [l1d_read_sample(stats, core) for core in CORES]
        delta = [(x[0]-y[0], x[1]-y[1]) for x, y in zip(current, previous_wait, strict=True)]
        ratios = [total/misses/ref for (total, misses), ref in zip(delta, calibration, strict=True)]
        worst = ratios.index(max(ratios))
        request = "U" if ratios[worst] > 1.12 else "D" if ratios[worst] < 1.05 else "H"
        proposed = period + {"U": 4, "D": -4, "H": 0}[request]
        decided = max(8, min(proposed, 68))
        tick = data["roi_start"] + i*SLICE_TICKS
        applied = i < len(increments)
        check(entry == dict(tick=tick, period_cycles=period, core_wait_ratios=ratios, next_period_cycles=decided) and
              period == row["period_cycles"] == schedule["period_cycles"] and
              (not applied or increments[i]["period_cycles"] == decided), f"Controller arithmetic differs: {run}, slice {i}")
        count = row["dma_budget.slots"]
        next_after = next_gate + period*data["clock_period_ticks"]*count
        check(schedule["expected_slots"] == count > 0 and tick-SLICE_TICKS < next_gate <= tick < next_after and
              (next_after-period*data["clock_period_ticks"]) <= tick, f"Gate event not carried: {run}, slice {i}")
        row.update(start_us=(i-1)*STEP, end_us=i*STEP, feedback=request, worst_core=worst, trigger_program=programs[worst],
                   proposed_period=proposed, next_period_cycles=decided, decision_applied=int(applied),
                   applied_next_period=decided if applied else "", cap_clipped=int(request == "U" and decided < proposed),
                   floor_clipped=int(request == "D" and decided > proposed), applied_up=int(applied and decided == period+4),
                   applied_down=int(applied and decided == period-4), next_carry_tick=next_after, first_slot_tick=next_gate,
                   slots=count, grants=row["dma_budget.grants"],
                   max_wait_ratio=ratios[worst], isp_raster_lines=row["stream0.rasterLines"], display_raster_lines=row["stream1.rasterLines"],
                   **{f"wait{i}": ratio for i, ratio in enumerate(ratios)},
                   **{f"wait_ticks{i}": x[0] for i, x in enumerate(delta)}, **{f"wait_misses{i}": x[1] for i, x in enumerate(delta)})
        period, previous_wait, next_gate = decided, current, next_after


def media_occupancy(data, increments, run):
    start = [dict(zip(SNAP, edge, strict=True)) for edge in data["stream_start"]]
    stop = [dict(zip(SNAP, edge, strict=True)) for edge in data["stream_end"]]
    isp_queue, isp_bytes = (start[0][k] for k in ("queued", "buffered"))
    disp_bytes = start[1]["buffered"]
    disp_zero_loss = not start[1]["underflow"]
    check(start[1]["queued"] == 3, f"Unexpected initial Display queue: {run}")
    for row in increments:
        isp_queue += row["isp_raster_lines"]-row["stream0.overflowLines"]-row["stream0.deliveredLines"]
        isp_bytes += row["stream0.responseBytes"]-LINE*row["stream0.deliveredLines"]
        disp_zero_loss = disp_zero_loss and not row["stream1.underflowLines"]
        disp_bytes += row["stream1.responseBytes"]-LINE*row["stream1.deliveredLines"]
        check(0 <= isp_queue <= 3 and 0 <= isp_bytes <= isp_queue*LINE and
              (not disp_zero_loss or 0 <= disp_bytes <= 3*LINE), f"Video buffering conservation differs: {run}")
        row.update(isp_queued=isp_queue, isp_buffered_bytes=isp_bytes,
                   display_queued=3 if disp_zero_loss else "", display_buffered_bytes=disp_bytes if disp_zero_loss else "",
                   display_buffer_exact=int(disp_zero_loss))
    check((isp_queue, isp_bytes) == (stop[0]["queued"], stop[0]["buffered"]) and
          (not disp_zero_loss or (3, disp_bytes) == (stop[1]["queued"], stop[1]["buffered"])), f"Video endpoint buffering differs: {run}")
    for i in range(2):
        for raw, state in (("rasterLines", "raster"), ("deliveredLines", "delivered"), ("overflowLines", "overflow"), ("underflowLines", "underflow")):
            check(sum(row[f"stream{i}.{raw}"] for row in increments) == stop[i][state]-start[i][state], f"Video count mismatch: {run}, {raw}")


def request_summary(intervals):
    applied = Counter(row["worst_core"] for row in intervals if row["applied_up"])
    bursts = [len(list(group)) for key, group in groupby(row["feedback"] for row in intervals) if key == "U"]
    return dict(up_requests=sum(bursts), applied_up=sum(applied.values()), **{f"up{i}": applied[i] for i in range(4)},
                up_bursts=len(bursts), isolated_bursts=bursts.count(1),
                stream_up=sum(row["applied_up"] for row in intervals if row["trigger_program"] == "streaming"))


def rounded_million(value):
    # Match half-up decimal rounding, independent of Python's tie-to-even round().
    return int(Fraction(str(value))*1_000_000 + Fraction(1, 2))


def validate_mixed(entry, run, base, cal):
    old = original(entry["phase"], entry["policy"])
    data, ref = info(run), info(old)
    a, b = configuration(run), configuration(old)
    validate_hardware(a, b)
    validate_hardware(a, configuration(base))
    check(successful(run) and same_cpu_pair(data, info(base)) and same_cpu_pair(data, info(cal)) and
          data["roi_end"] == info(base)["roi_end"] and data["roi_slices"] == SLICES and data["cause"] == "simulate() limit reached" and
          data["roi_start"] - data["workbegin"] == 50_000_000 and data["npu_start_ticks"] == [data["workbegin"]]*2 and
          [x[-1] for x in data["stream_start"]] == [data["workbegin"]+PHASES[entry["phase"]], data["roi_start"]] and
          not data["replay_periods"] and len(data["feedback"]) == SLICES and len(region_lines(run)) == 4 and
          all(data[k] == ref[k] for k in ("mode", "cpu_count", "npu_count", "memory_channels", "clock_period_ticks",
                                          "ticks_per_second", "stream_types", "dma_policy", "budget_period", "wait_stats")),
          f"Run identity, live control or paired baseline differs: {run}")
    check(a.sections() == b.sections(), f"SimObjects differ: {run}")
    for section in a.sections():
        changed = {key for key in a[section] if a[section][key] != b[section].get(key)} | (b[section].keys()-a[section].keys())
        check(not changed or (section in tuple(f"system.{c}.workload" for c in CORES) and changed == {"cmd"}),
              f"Unexpected config difference: {run} {section} {changed}")
    cmd, template = command_from(run), command_from(old)
    skip = ("--binary", "--binary-second", "--feedback-baseline")
    check(cmd[0] == template[0] and remove_options(cmd, skip) == remove_options(template, skip) and
          option(cmd, "--feedback-baseline") == str(cal/"stats.txt") and option(cmd, "--feedback-max-period") == "68" and
          all(flag not in cmd for flag in ("--budget-track", "--replay-budget")), f"Actual command does not match locked live configuration: {run}")
    return data, a


def evaluate(batch, entry, run, base, cal, denominator, calibration):
    data, cfg = validate_mixed(entry, run, base, cal)
    raw = blocks(run)
    labels = identity(entry)
    paths = batch/"analysis"/entry["case"]
    paths.mkdir(parents=True, exist_ok=True)
    periods = [x["period_cycles"] for x in data["feedback"]]
    check(periods[0] == 24 and all(8 <= p <= 68 and p % 4 == 0 for p in periods), f"Applied period is out of bounds: {run}")
    meta = dict(**labels, fps=75, cycles=256, track="live", isp_phase_ticks=PHASES[entry["phase"]])
    plan = list(opportunities(periods, data))
    _, proof, increments = point_metrics(meta, run, {**data, "replay_periods": periods}, plan, SLICES, base)
    programs = [Path(p).name for p in data["binaries"]]
    reconstruct(data, raw, increments, calibration, plan, run, programs)
    transport_slices(increments, proof, run)
    media_occupancy(data, increments, run)
    raster, _ = rasters(meta, run, data, increments)
    losses = miss_rows(run, entry["case"], cfg, data, increments, periods)
    check(all(sum(row[f"{m}_raster_lines"] for row in increments) == 2754 for m in ("isp", "display")) and
          len(losses) == sum(r["stream0.overflowLines"]+r["stream1.underflowLines"] for r in increments),
          f"Missing video deadlines or loss events: {run}")
    for i, row in enumerate(increments):
        for j, media in enumerate(("isp", "display")):
            elapsed = row["absolute_end_tick"]-data["stream_start"][j][-1]
            check(row[f"{media}_raster_lines"] == elapsed*81_000//10**12-(elapsed-SLICE_TICKS)*81_000//10**12,
                  f"Incorrect per-slice raster count: {run}/{i+1}/{media}")
        t, o, n, a = (row[f"dma_budget.mediaGuard{k}"] for k in ("Triggers", "Overrides", "FromNpu", "OverAging"))
        check(0 <= n <= o <= t <= row["grants"] and 0 <= a <= o and (entry["policy"] == "guard1024" or t == 0),
              f"Wrong guard counts: {run}/{i+1}")
        row.update(max_gap0_us_to_here=raw[i][GAPS[0]]/1e6, max_gap1_us_to_here=raw[i][GAPS[1]]/1e6)
    states = endpoints(meta, run, data)
    windows = {}
    for window, begin, end in WINDOWS:
        part = increments[begin:end]
        row = dict(**labels, window=window, start_us=begin*STEP, end_us=end*STEP,
                   **window_metrics(raw, denominator, increments, begin, end), **progress(part), **request_summary(part))
        row.update(peak_period_cycles=max(p["period_cycles"] for p in part),
                   cap_requests=sum(p["cap_clipped"] for p in part), applied_cap_requests=sum(p["cap_clipped"] and p["decision_applied"] for p in part))
        for tag, obj in SOURCES.items():
            row[f"{tag}_requests"] = sum(p[f"{obj}.newRequests"] for p in part)
            if tag.startswith("npu"):
                row[f"{tag}_credit_delta"] = row[f"{tag}_requests"]-PER_TILE*row[f"{tag}_tiles"]
                row[f"{tag}_max_empty_slices"] = longest_empty_slices(part, f"{tag}.completedTiles")
            else:
                for edge, idx in (("start", begin), ("end", end)):
                    if idx in (0, SLICES):
                        actual = next(s for s in states if s["edge"] == edge and s["device"] == tag)
                        queued, buffered = actual["queued"], actual["buffered"]
                    else:
                        current = increments[idx-1]
                        queued, buffered = current[f"{tag}_queued"], current[f"{tag}_buffered_bytes"]
                    row[f"{tag}_{edge}_queued"] = queued
                    row[f"{tag}_{edge}_buffered_bytes"] = buffered
        windows[window] = row
    full, pre = windows["full"], windows["first17"]
    check(full["applied_up"] == full["up_requests"]-full["cap_requests"]-(increments[-1]["feedback"] == "U" and not increments[-1]["cap_clipped"]),
          f"Up requests and actual applications do not balance: {run}")
    summary = dict(case=entry["case"], phase=entry["phase"], track="live", policy=entry["policy"],
                   **{k: full[k] for k in ("slots", "grants", *(f"{c}_ratio" for c in CORES), "min_ipc", "worst_slice_ipc", "low_slices",
                                           "low_core_slices", "npu0_tiles", "npu1_tiles")},
                   max_gap0_us=raw[-1][GAPS[0]]/1e6, max_gap1_us=raw[-1][GAPS[1]]/1e6,
                   **{k: full[k] for k in ("isp_loss", "display_loss", "guard_overrides")},
                   pre_slots=pre["slots"], pre_npu0=pre["npu0_tiles"], pre_npu1=pre["npu1_tiles"], pre_isp_loss=pre["isp_loss"],
                   pre_display_loss=pre["display_loss"], passes=full["passes"], layout=entry["layout"], **request_summary(increments))
    notation = "".join(r["feedback"] for r in increments)
    track = dict(**labels, periods="|".join(map(str, periods)), feedback=notation, worst_cores="".join(str(r["worst_core"]) for r in increments))
    timing = []
    for r in increments:
        timing.append(dict(slice=r["slice"], period=r["period_cycles"], **{f"wait{i}": rounded_million(r[f"wait{i}"]) for i in range(4)},
                           slots=r["slots"], isp_new=r["stream0.newRequests"], display_new=r["stream1.newRequests"],
                           tiles0=r["npu0.completedTiles"], tiles1=r["npu1.completedTiles"]))
    if entry["layout"] == "original":
        for filename, part in (("timeline-first170.csv", timing[:170]), ("timeline-last170.csv", timing[170:])):
            check(tuple(part[0]) == TIMELINE, "Unexpected timing columns")
            atomic_csv(paths/filename, part)
    last = increments[-1]
    proof = dict(**labels, **{k: v for k, v in proof.items() if k not in labels}, deadlines_verified=2754,
                 slices_verified=SLICES, last_pending_request=last["feedback"], last_pending_next_period=last["next_period_cycles"],
                 last_actual_period=last["period_cycles"], cap_requests=full["cap_requests"], applied_cap_requests=full["applied_cap_requests"])
    atomic_csv(paths/"increments_100us.csv", increments)
    atomic_csv(paths/"absolute_100us.csv", [dict(slice=i, absolute_tick=data["roi_start"]+r["simTicks"], **r) for i, r in enumerate(raw, 1)])
    print(f"AUDIT {entry['case']}: {summary['slots']} slots, up {summary['applied_up']}/{summary['up_requests']}, pass={summary['passes']}", flush=True)
    return dict(summary=summary, track=track, proof=proof, windows=windows, states=states, raster=raster, losses=losses, rows=increments)


def divergence(results, layouts):
    summary, context = [], []
    for layout, phase in product(layouts, PHASES):
        r, g = (results[layout, phase, policy]["rows"] for policy in POLICIES)
        pairs = list(zip(r, g, strict=True))
        first_wait = next((i for i, (a, b) in enumerate(pairs, 1) if any(a[f"wait{k}"] != b[f"wait{k}"] for k in range(4))), None)
        first_decision = next((i for i, (a, b) in enumerate(pairs, 1) if a["next_period_cycles"] != b["next_period_cycles"]), None)
        first_active = next((i for i, (a, b) in enumerate(pairs, 1) if a["period_cycles"] != b["period_cycles"]), None)
        cumulative, tiles = [0], [0]
        for a, b in pairs:
            cumulative.append(cumulative[-1]+b["slots"]-a["slots"])
            tiles.append(tiles[-1]+sum(b[f"npu{k}.completedTiles"]-a[f"npu{k}.completedTiles"] for k in range(2)))
        crossing = next((i for i, total in enumerate(cumulative) if abs(total) >= 10_000), None)
        fastest = max(range(10, SLICES+1), key=lambda i: abs(cumulative[i]-cumulative[i-10]))
        distinct = dict(layout=layout, phase=phase, first_wait_slice=first_wait, first_decision_slice=first_decision,
                        first_active_slice=first_active, first_abs_10000_slots_slice=crossing, max_1ms_gap_change_end_slice=fastest,
                        max_1ms_gap_change_slots=cumulative[fastest]-cumulative[fastest-10],
                        first17_slot_delta=cumulative[170], second17_slot_delta=cumulative[340]-cumulative[170],
                        first17_tile_delta=tiles[170], second17_tile_delta=tiles[340]-tiles[170])
        a, b = pairs[first_decision-1] if first_decision else ({}, {})
        fields = ("period_cycles", "next_period_cycles", "worst_core", "trigger_program", "max_wait_ratio", "feedback", "cap_clipped", "applied_up")
        distinct.update({f"{policy}_{k}": row.get(k, "") for policy, row in zip(POLICIES, (a, b), strict=True) for k in fields})
        summary.append(distinct)
        for label, center in (("first_decision", first_decision), ("first_abs_10000_slots", crossing), ("largest_1ms_gap_change", fastest)):
            if center is None:
                continue
            for i in range(max(1, center-3), min(SLICES, center+3)+1):
                for policy, row in zip(POLICIES, pairs[i-1], strict=True):
                    context.append(dict(layout=layout, phase=phase, policy=policy, event=label, center_slice=center, relative_to_center=i-center,
                                        slice=i, start_us=row["start_us"], end_us=row["end_us"],
                                        **{k: row[k] for k in (*fields, "slots", "grants", "isp_queued", "isp_buffered_bytes",
                                                               "display_queued", "display_buffered_bytes", "display_buffer_exact",
                                                               "isp_inflight_end", "display_inflight_end", "stream0.newRequests",
                                                               "stream1.newRequests", "stream0.overflowLines", "stream1.underflowLines",
                                                               "npu0.completedTiles", "npu1.completedTiles", *(f"wait{j}" for j in range(4)))},
                                        cumulative_slots_G_minus_RT=cumulative[i], cumulative_tiles_G_minus_RT=tiles[i]))
    return summary, context


def starts(batch, sources, results, layouts):
    programs, epochs, regions = [], [], []
    for layout in layouts:
        cal, base = sources[layout]
        runs = [(f"{layout}-calibration-2ms", cal), (f"{layout}-baseline-34ms", base)]
        runs += [(f"{layout}-{phase}-{policy}", results[layout, phase, policy]["run"]) for phase, policy in product(PHASES, POLICIES)]
        for label, run in runs:
            data = info(run)
            programs += [dict(layout=layout, **row) for row in workload_rows(label, run)]
            epochs.append(dict(case=label, layout=layout, workbegin=data["workbegin"], roi_start=data["roi_start"], roi_end=data["roi_end"],
                               marker_ticks="|".join(map(str, data["workbegin_ticks"])), marker_core_order_recorded=0,
                               isp_epoch=data["stream_start"][0][-1], display_epoch=data["stream_start"][1][-1], run=str(run)))
            for row in region_lines(run):
                kind, *kv = row.split()
                regions.append(dict(case=label, layout=layout, kind=kind, **dict(t.split("=", 1) for t in kv)))
    atomic_csv(batch/"workloads.csv", programs)
    atomic_csv(batch/"startup.csv", epochs)
    atomic_csv(batch/"dma_regions.csv", regions)


def audit(batch, just_original):
    audit_stage1()
    layouts = LAYOUTS[:1] if just_original else LAYOUTS
    manifest = {r["case"]: r for r in csv_rows(batch/"manifest.csv")}
    check(len(manifest) == 6, "Wrong Stage 2 matrix")
    if not just_original:
        check(all(r["status"] == "complete" for r in manifest.values()), "Both controls and all four swapped runs must finish")
    sources = {"original": (CALIBRATION, BASE)}
    if not just_original:
        sources["swapped"] = tuple(Path(manifest[k]["run"]) for k in (CAL_CASE, BASE_CASE))
    results, controls = {}, []
    for layout in layouts:
        cal, base = sources[layout]
        base_raw, normalization, checks = baselines(layout, cal, base)
        controls += checks
        for phase, policy in product(PHASES, POLICIES):
            name = f"{layout}-{phase}-{policy}"
            run = original(phase, policy) if layout == "original" else Path(manifest[name]["run"])
            entry = dict(case=name, layout=layout, phase=phase, policy=policy)
            results[layout, phase, policy] = dict(run=run, **evaluate(batch, entry, run, base, cal, base_raw, normalization))
    selected = [value for (layout, _, _), value in results.items() if layout == "original"]
    counted = {k: sum(run["summary"][k] for run in selected) for k in
               ("applied_up", "stream_up", "up_bursts", "isolated_bursts", "up_requests")}
    check((counted["applied_up"], counted["stream_up"], counted["up_bursts"], counted["isolated_bursts"]) == (110, 109, 107, 102),
          f"Original feedback counts require investigation: {counted}")
    atomic_csv(batch/"original_feedback_totals.csv", [counted])
    for layout in layouts:
        track = [value["track"] for state, value in results.items() if state[0] == layout]
        atomic_csv(batch/f"tracks-{layout}.csv", track)
    if just_original:
        return
    first, context = divergence(results, layouts)
    for path, selector in (("results.csv", "summary"), ("conservation.csv", "proof"), ("raster_phase.csv", "raster")):
        atomic_csv(batch/path, [value[selector] for value in results.values()])
    atomic_csv(batch/"windows.csv", [row for value in results.values() for row in value["windows"].values()])
    atomic_csv(batch/"endpoint_states.csv", [dict(layout=value["summary"]["layout"], **row) for value in results.values() for row in value["states"]])
    atomic_csv(batch/"baselines.csv", controls)
    atomic_csv(batch/"first_divergence.csv", first)
    atomic_csv(batch/"divergence_context.csv", context)
    atomic_csv(batch/"tracks.csv", [value["track"] for value in results.values()])
    lost = [event for value in results.values() for event in value["losses"]]
    if lost:
        atomic_csv(batch/"loss_events.csv", lost)
    starts(batch, sources, results, layouts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--original-only", action="store_true")
    args = parser.parse_args()
    audit(args.batch.resolve(), args.original_only)
