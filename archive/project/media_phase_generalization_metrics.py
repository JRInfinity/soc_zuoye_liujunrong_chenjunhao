"""Score the locked phase matrix and verify raw feedback, raster clocks, and prefixes."""

import argparse
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from dram_forensics import command_from
from media_boundary import Case, SLICE_TICKS, atomic_csv, configuration as archive_config, csv_rows, successful
from media_crossover import info
from media_crossover_report import configuration
from media_feedback_cap import SLICES, capacity_cap, label
from media_feedback_cap_metrics import GAPS, blocks, remove_options, trace_slices, window_metrics
from media_generalization_metrics import CORES
from media_order_cross import references
from media_order_cross_metrics import FIELDS as PREFIX_FIELDS, blocks as prefix_blocks, compare_denominators, same_cpu_pair, snapshots
from media_phase import HEIGHT, PREFILL, TICKS_S
from media_phase_generalization import CAP_BATCH, LOADS, PHASES, POLICIES, phase_ticks
from media_phase_metrics import line_tick
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, check, integer

HALF = SLICES // 2
ONE_MS = 10**9


@lru_cache(maxsize=None)
def baseline_config(path, fps):
    data = archive_config(path, Case(fps, 0, "", SLICES))
    check(not any(x for timing in ("stream_start", "stream_end") for stream in data[timing] for x in stream) and
          not data["replay_periods"] and data["cause"] == "simulate() limit reached", f"Active media in CPU-only: {path}")
    return data, configuration(path)


def validate(entry, path, base):
    fps, cycles, cap = (int(entry[key]) for key in ("fps", "cycles", "cap"))
    delay, policy = int(entry["isp_phase_ticks"]), entry["policy"]
    data, cfg = info(path), configuration(path)
    b, base_cfg = baseline_config(base, fps)
    check(same_cpu_pair(data, b) and data["roi_end"] == b["roi_end"] and data["roi_slices"] == SLICES and
          data["roi_end"] - data["roi_start"] == SLICES * SLICE_TICKS and data["cause"] == "simulate() limit reached" and
          data["stream_types"] == ["isp", "display"] and data["mode"] == "performance" and data["cpu_count"] == 4 and
          data["npu_count"] == 2 and data["memory_channels"] == 1 and data["wait_stats"] and
          data["clock_period_ticks"] == 1000 and data["ticks_per_second"] == TICKS_S and
          data["roi_start"] - data["workbegin"] == PREFILL and data["npu_start_ticks"] == [data["workbegin"]] * 2 and
          [s[-1] for s in data["stream_start"]] == [data["workbegin"] + delay, data["roi_start"]] and
          delay == phase_ticks(fps, entry["phase"]) and cap == capacity_cap(fps), f"Changed workload, warmup, phase or clocks: {path}")
    for section in ("system.l2cache", "system.mem_ctrl", "system.mem_ctrl.dram", "system.clk_domain"):
        check(dict(cfg[section]) == dict(base_cfg[section]), f"Hardware differs from CPU-only: {path} {section}")
    for j in range(2):
        stream, npu = cfg[f"system.stream{j}"], cfg[f"system.npu{j}"]
        check(tuple(stream.getint(k) for k in ("fps", "width", "height", "pixel_bytes", "buffer_lines", "phase", "prefill", "processing",
                                               "max_in_flight", "ring_lines")) == (fps, 1920, 1080, 3, 3, delay if j == 0 else 0,
                                                                                    PREFILL, 2_000_000, 8, 64) and
              stream.getboolean("read") == bool(j) and not stream.getboolean("paced") and stream.getboolean("trace_losses"),
              f"Wrong stream geometry or timing: {path}")
        check(tuple(npu.getint(k) for k in ("compute_cycles", "max_in_flight", "output_ring_tiles", "reserved_pages", "pair_limit",
                                            "delay_x1_cycles")) == (cycles, 8, 64, 17, 0, 0), f"Wrong symmetric NPU profile: {path}")
    gate = cfg["system.dma_budget"]
    check((gate.getboolean("real_time"), gate.getboolean("dynamic")) == (policy == "rt", policy == "guard1024") and
          not any(gate.getboolean(flag) for flag in ("borrow", "npu_round_robin")) and gate.getint("age_slots") == 32 and
          (policy == "rt" or gate.getint("service") == 4_000_000) and
          gate.getint("media_guard_tail") == (1_024_000 if policy == "guard1024" else 0), f"Unexpected policy: {path}")
    command, source = command_from(path), command_from(Path(entry["source"]))
    ignored = ("--isp-phase",) + (("--roi-slices", "--roi-ticks", "--feedback-max-period") if cycles == 256 else ())
    check(remove_options(command, ignored) == remove_options(source, ignored) and
          command[command.index("--feedback-baseline") + 1] == str(Path(entry["calibration"]) / "stats.txt") and
          command[command.index("--feedback-max-period") + 1] == str(cap) and command[command.index("--stream-fps") + 1] == str(fps) and
          data["budget_period"] == 24 and len(data["feedback"]) == SLICES and not data["replay_periods"], f"Unexpected CLI or controller: {path}")

    reference = configuration(Path(entry["source"]))
    check(cfg.sections() == reference.sections(), f"SimObject configuration changed: {path}")
    different = {(section, key) for section in cfg.sections() for key in cfg[section].keys() | reference[section].keys()
                 if cfg[section].get(key) != reference[section].get(key)}
    allowed = {("system.stream0", "phase")} | ({(f"system.{core}.workload", "cwd") for core in CORES} if cycles == 256 else set())
    check(different <= allowed, f"Changed parameters beyond ISP phase and archived workload CWD: {path}: {different}")
    return data, cfg


def rasters(entry, path, data, rows):
    rate = HEIGHT * int(entry["fps"])
    start, end = data["roi_start"], data["roi_end"]
    states, epochs = [], []
    for j, stream in enumerate(("isp", "display")):
        initial, final = (dict(zip(SNAP, data[f"stream_{edge}"][j], strict=True)) for edge in ("start", "end"))
        epoch = initial["epoch"]
        epochs.append(epoch)
        check(epoch == final["epoch"] and all(0 <= s["ready"] <= s["queued"] <= 3 and
              0 <= s["inflight"] <= 8*64 and 0 <= s["buffered"] <= 3*5760 for s in (initial, final)),
              f"Invalid media endpoint state: {path} {stream}")
        raster0, raster1 = ((tick - epoch) * rate // TICKS_S for tick in (start, end))
        check(initial["raster"] == raster0 and final["raster"] == raster1 and
              sum(row[f"{stream}_raster_lines"] for row in rows) == raster1 - raster0,
              f"Endpoint counters disagree with the actual raster clocks: {path} {stream}")
        states.append(dict(case=entry["case"], fps=entry["fps"], cycles=entry["cycles"], phase=entry["phase"], policy=entry["policy"],
                           stream=stream, epoch_tick=epoch, first_raster_tick=line_tick(epoch, 1, rate),
                           first_roi_raster_tick=line_tick(epoch, raster0+1, rate), last_roi_raster_tick=line_tick(epoch, raster1, rate),
                           roi_raster_lines=raster1-raster0,
                           **{f"{edge}_{k}": state[k] for edge, state in (("start", initial), ("end", final)) for k in SNAP if k != "epoch"}))
    period = Fraction(TICKS_S, rate)
    modulo = (epochs[1] - epochs[0]) % period
    ideal = min(modulo, period - modulo)
    gaps = []
    for ordinal in range((start + ONE_MS - epochs[0]) * rate // TICKS_S + 1, (end - epochs[0]) * rate // TICKS_S + 1):
        tick = line_tick(epochs[0], ordinal, rate)
        nearest = (tick - epochs[1]) * rate // TICKS_S
        gaps.append(min(abs(line_tick(epochs[1], j, rate) - tick) for j in (nearest, nearest + 1)))
    check(gaps and all(abs(gap - ideal) <= 1 for gap in gaps) and
          (entry["phase"] != "align" or max(gaps) <= 1) and
          (entry["phase"] != "half" or abs(ideal - period/2) <= 1), f"Wrong effective nearest raster spacing: {path}")
    return dict(case=entry["case"], fps=entry["fps"], cycles=entry["cycles"], phase=entry["phase"], policy=entry["policy"],
                isp_epoch_tick=epochs[0], display_epoch_tick=epochs[1], line_period_ticks=float(period),
                nearest_min_ticks=min(gaps), nearest_max_ticks=max(gaps), measured_isp_lines=len(gaps)), states


def evaluate(entry, path, out):
    base = Path(entry["baseline"])
    check(successful(path) and successful(base), f"Unsuccessful workload or CPU-only baseline: {path}")
    data, cfg = validate(entry, path, base)
    raw, denominator = blocks(path), blocks(base, baseline=True)
    intervals, periods = trace_slices(entry, path, data, raw, denominator)
    check(max(periods) <= int(entry["cap"]) and all(period % 4 == 0 for period in periods), f"Effective cap violated: {path}")
    phases, states = rasters(entry, path, data, intervals)
    full = window_metrics(raw, denominator, intervals, 0, SLICES)
    result = {key: int(entry[key]) if key in ("fps", "cycles", "isp_phase_ticks", "cap") else entry[key]
              for key in ("case", "fps", "cycles", "phase", "isp_phase_ticks", "policy", "cap", "origin")}
    result.update(peak_period=max(periods), **{k: full[k] for k in ("slots", "grants", "min_ipc", "worst_slice_ipc", "npu0_tiles", "npu1_tiles")},
                  max_gap0_us=raw[-1][GAPS[0]]/1e6, max_gap1_us=raw[-1][GAPS[1]]/1e6,
                  **{k: full[k] for k in ("isp_loss", "display_loss", "guard_overrides", "passes")})
    losses = miss_rows(path, entry["case"], cfg, data, intervals, periods)
    check(len(losses) == full["isp_loss"] + full["display_loss"], f"Incomplete loss trace: {path}")
    halves = []
    for name, start, end in (("first17", 0, HALF), ("last17", HALF, SLICES)):
        row = dict(case=entry["case"], half=name, begin_us=start*100, end_us=end*100,
                   **window_metrics(raw, denominator, intervals, start, end))
        for obj, source in (("stream0", "isp"), ("stream1", "display"), ("npu0", "npu0"), ("npu1", "npu1")):
            row[f"{source}_new_requests"] = sum(r[f"{obj}.newRequests"] for r in intervals[start:end])
            if obj.startswith("stream"):
                row[f"{source}_delivered_lines"] = sum(r[f"{obj}.deliveredLines"] for r in intervals[start:end])
        halves.append(row)
    for metric in ("slots", "grants", "npu0_tiles", "npu1_tiles", "isp_loss", "display_loss", "isp_raster_lines", "display_raster_lines"):
        check(sum(row[metric] for row in halves) == full[metric], f"Half windows do not close: {path} {metric}")
    extra = dict(case=entry["case"], run=str(path), baseline=str(base), **{f"{core}_ratio": full[f"{core}_ratio"] for core in CORES},
                 isp_raster_lines=full["isp_raster_lines"], display_raster_lines=full["display_raster_lines"],
                 npu0_tiles_per_ms=full["npu0_tiles"]/34, npu1_tiles_per_ms=full["npu1_tiles"]/34,
                 guard_over_aging=raw[-1]["system.dma_budget.mediaGuardOverAging"])
    loss_summary = dict(case=entry["case"], fps=entry["fps"], cycles=entry["cycles"], phase=entry["phase"], policy=entry["policy"])
    for source, state in zip(("isp", "display"), states, strict=True):
        first = next((x for x in losses if x["source"] == source), None)
        loss_summary.update({f"{source}_start_queued": state["start_queued"], f"{source}_start_ready": state["start_ready"],
                             f"{source}_start_buffered_bytes": state["start_buffered"], f"{source}_loss": full[f"{source}_loss"],
                             f"{source}_first_loss_us": first["roi_elapsed_us"] if first else "",
                             f"{source}_first_loss_slice": first["interval"] if first else "",
                             f"{source}_first_loss_period": first["issue_period_cycles"] if first else "",
                             f"{source}_first_loss_queue": first["queue_at_raster"] if first else "",
                             f"{source}_first17_loss": halves[0][f"{source}_loss"], f"{source}_last17_loss": halves[1][f"{source}_loss"]})
    atomic_csv(out / f"{entry['case']}_increments.csv", intervals)
    atomic_csv(out / f"{entry['case']}_absolute.csv", [dict(slice=i, absolute_tick=data["roi_start"]+r["simTicks"], **r)
                for i, r in enumerate(raw, 1)])
    print(f"{entry['case']}: period={result['peak_period']}, NPU={full['npu0_tiles']}+{full['npu1_tiles']}, "
          f"loss={full['isp_loss']}/{full['display_loss']}, pass={full['passes']}", flush=True)
    return result, extra, phases, states, halves, losses, loss_summary, intervals


def audit_original_256(entry, path, base17):
    old = Path(entry["comparison17"])
    before, after = info(old), info(path)
    check(successful(old) and before["roi_slices"] == HALF and before["roi_start"] == after["roi_start"] and
          before["stream_start"] == after["stream_start"] and before["workbegin_ticks"] == after["workbegin_ticks"],
          f"Archived 17 ms input changed: {path}")
    for npu in ("npu0", "npu1"):
        key = npu, after["roi_start"]
        check(snapshots(old)[key] == snapshots(path)[key], f"Archived NPU warmup differs: {path}")
    cap = int(entry["cap"])
    first = next((i for i, row in enumerate(before["feedback"], 1) if row["next_period_cycles"] > cap), None)
    matched = first or HALF
    a, b = prefix_blocks(old), blocks(path)
    for idx, (earlier, longer) in enumerate(zip(a[:matched], b[:matched], strict=True), 1):
        old_fb, new_fb = before["feedback"][idx-1], after["feedback"][idx-1]
        check(all(integer(earlier, name) == integer(longer, name) for name in PREFIX_FIELDS) and
              old_fb["period_cycles"] == new_fb["period_cycles"] and old_fb["core_wait_ratios"] == new_fb["core_wait_ratios"] and
              (old_fb["next_period_cycles"] == new_fb["next_period_cycles"] or idx == first and new_fb["next_period_cycles"] == cap),
              f"Archived short prefix differs before the cap takes effect: {path}, slice {idx}")
    baseline = compare_denominators(int(entry["fps"]), Path(entry["baseline"]), base17)
    return dict(case=entry["case"], archive=str(old), reference_slices=HALF, matched_slices=matched, raw_fields=len(PREFIX_FIELDS),
                first_clip_decision_slice=first or "", first_possible_changed_slice=first+1 if first and first < HALF else "",
                identical_17ms_counts=int(matched == HALF), cpu_only_prefix_differences=baseline["different_values"])


def compare_policies(results):
    pairs = []
    for fps, cycles in LOADS:
        for phase in PHASES:
            rt, guard = (results.get((fps, cycles, phase, policy)) for policy in POLICIES)
            if not rt or not guard:
                continue
            a, b = rt[0], guard[0]
            check(all((x["isp_raster_lines"], x["display_raster_lines"]) == (y["isp_raster_lines"], y["display_raster_lines"])
                      for x, y in zip(rt[7], guard[7], strict=True)), f"Raster sequence changes by arbitration: {fps} {cycles} {phase}")
            both = a["passes"] and b["passes"]
            rt_tiles, guard_tiles = (row["npu0_tiles"]+row["npu1_tiles"] for row in (a, b))
            pairs.append(dict(fps=fps, cycles=cycles, phase=phase, cap=a["cap"], rt_pass=a["passes"], guard_pass=b["passes"],
                              rt_min_ipc=a["min_ipc"], guard_min_ipc=b["min_ipc"], rt_isp_loss=a["isp_loss"],
                              rt_display_loss=a["display_loss"], guard_isp_loss=b["isp_loss"], guard_display_loss=b["display_loss"],
                              rt_slots=a["slots"], guard_slots=b["slots"], rt_tiles=rt_tiles, guard_tiles=guard_tiles,
                              both_pass=int(both), guard_minus_rt_tiles=guard_tiles-rt_tiles if both else "",
                              guard_minus_rt_pct=100*(guard_tiles-rt_tiles)/rt_tiles if both and rt_tiles else ""))
    return pairs


def audit(batch, partial):
    entries = csv_rows(batch / "pairing.csv")
    runs = {row["case"]: row for row in csv_rows(batch / "cases_manifest.csv")}
    reused = {row["case"]: row for row in csv_rows(CAP_BATCH / "results.csv")}
    _, bases = references()
    out = batch / "intervals"
    out.mkdir(exist_ok=True)
    results, prefixes = {}, []
    for entry in entries:
        key = int(entry["fps"]), int(entry["cycles"]), entry["phase"], entry["policy"]
        if entry["origin"] == "new":
            record = runs[entry["case"]]
            if record["status"] != "complete":
                check(partial, f"Incomplete case: {entry['case']}")
                continue
            path = Path(record["run"])
        else:
            path = Path(entry["source"])
        case = evaluate(entry, path, out)
        if entry["origin"] == "reused":
            archived = reused[label(key[0], key[-1], int(entry["cap"]))]
            check(all(str(case[0][field]) == archived[field] for field in ("peak_period", "slots", "grants", "min_ipc", "worst_slice_ipc",
                      "npu0_tiles", "npu1_tiles", "max_gap0_us", "max_gap1_us", "isp_loss", "display_loss", "passes")),
                  f"Referenced original changed against prior cap analysis: {path}")
        if key[1:3] == (256, "original"):
            prefixes.append(audit_original_256(entry, path, bases[key[0], HALF]))
        check(key not in results, f"Duplicate phase point: {key}")
        results[key] = case

    cases = list(results.values())
    failures = [x[6] for x in cases if x[5]]
    losses = [row for x in cases for row in x[5]]
    loss_counts = Counter((row["case"], row["interval"], row["source"]) for row in losses)
    loss_slices = [dict(case=case, slice=i, begin_us=(i-1)*100, end_us=i*100, isp_loss=loss_counts[case, i, "isp"],
                        display_loss=loss_counts[case, i, "display"]) for case, i in sorted({(c, i) for c, i, _ in loss_counts})]
    paired = compare_policies(results)
    suffix = ".partial" if partial else ""
    for name, rows in (("results", [x[0] for x in cases]), ("endpoints", [x[1] for x in cases]), ("raster_spacing", [x[2] for x in cases]),
                       ("media_state", [row for x in cases for row in x[3]]), ("halves", [row for x in cases for row in x[4]]),
                       ("loss_events", losses), ("loss_summary", failures), ("loss_slices", loss_slices),
                       ("pairs", paired), ("archive_17ms_prefix", prefixes)):
        if rows:
            atomic_csv(batch / f"{name}{suffix}.csv", rows)
    if not partial:
        check(len(entries) == len(cases) == 24 and len(runs) == 18 and len(paired) == 12 and len(prefixes) == 2,
              "Incomplete final matrix")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    audit(args.batch.resolve(), args.partial)
