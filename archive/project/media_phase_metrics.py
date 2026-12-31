"""Verify actual raster phases and summarize the matched fixed-track experiments."""

import argparse
from pathlib import Path

from media_boundary import atomic_csv, csv_rows, successful
from media_crossover import INTERVALS, LOSS_FIELDS, ORIGINAL, info
from media_crossover_report import configuration, intervals
from media_phase import CROSS, HEIGHT, POLICIES, PREFILL, RATES, TICKS_S, Case, cases, confirm_previous
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, audit, check

ONE_MS = TICKS_S // 1000
LINE_BYTES = 5760
SNAP_COLS = ("raster", "admitted", "delivered", "overflow", "underflow", "queued", "ready", "buffered",
             "inflight", "retained", "grants", "accepted", "responded", "discarded", "rejected", "retries")


def validate_config(case, run, plan):
    data, ref = info(run), info(case.ref)
    shared = ("workbegin", "workbegin_ticks", "binaries", "cpu_count", "npu_count", "memory_channels", "mode",
              "stream_types", "npu_start_ticks", "dma_policy", "roi_start", "roi_end", "roi_slices",
              "budget_period", "clock_period_ticks", "ticks_per_second")
    check(all(data[key] == ref[key] for key in shared) and data["roi_start"] - data["workbegin"] == PREFILL,
          f"Mismatched run/warmup setup: {run}")
    check(not data["feedback"] and data["budget_period"] == 24 and data["roi_slices"] == INTERVALS and
          data["replay_periods"] == [row["period_cycles"] for row in plan], f"Changed budget track: {run}")
    cfg, ref_cfg = configuration(run), configuration(case.ref)
    exceptions = {"system.stream0": {"phase", "trace_first", "trace_count", "trace_losses"},
                  "system.stream1": {"trace_first", "trace_count", "trace_losses"},
                  "system.dma_budget": {"service", "media_guard_tail"},
                  "system.npu0": {"input_file"}, "system.npu1": {"input_file"}}
    check(cfg.sections() == ref_cfg.sections(), f"Different system objects: {run}")
    for section in cfg.sections():
        excluded = exceptions.get(section, set())
        check({k: v for k, v in cfg[section].items() if k not in excluded} ==
              {k: v for k, v in ref_cfg[section].items() if k not in excluded}, f"Unexpected {section} change: {run}")
    check(cfg["system.dma_budget"].getint("service") == case.service_us * 10**6, f"Bad service parameter: {run}")
    check(all(settings["system.dma_budget"].getint("media_guard_tail", fallback=0) == 0
              for settings in (cfg, ref_cfg)), f"The media guard must be disabled: {run}")
    for i, phase in enumerate((case.phase, 0)):
        npu, media = f"system.npu{i}", f"system.stream{i}"
        check(Path(cfg[npu]["input_file"]).read_bytes() == Path(ref_cfg[npu]["input_file"]).read_bytes(),
              f"Different NPU inputs: {run}")
        check(cfg[media].getint("phase") == phase and cfg[media].getint("prefill") == PREFILL and
              cfg[media].getint("fps") == case.fps and cfg[media].getint("buffer_lines") == 3 and
              cfg[media].getboolean("trace_losses"), f"Bad stream parameters: {run}")
    return data, cfg


def line_tick(epoch, ordinal, rate):
    return epoch + (ordinal * TICKS_S + rate - 1) // rate


def actual_rasters(case, run, data, rows, traced):
    rate = case.fps * HEIGHT
    start, end = data["roi_start"], data["roi_end"]
    epochs = [data["workbegin"] + case.phase, data["workbegin"] + PREFILL]
    starts = [dict(zip(SNAP, row)) for row in data["stream_start"]]
    ends = [dict(zip(SNAP, row)) for row in data["stream_end"]]
    states = []
    for i, (epoch, initial, final) in enumerate(zip(epochs, starts, ends)):
        check(initial["epoch"] == final["epoch"] == epoch, f"Bad effective stream epoch: {run}")
        check(all(0 <= snap["ready"] <= snap["queued"] <= 3 and 0 <= snap["inflight"] <= 8 * 64
                  for snap in (initial, final)), f"Unexpected initial or final buffer state: {run}")
        previous = max(0, start - epoch) * rate // TICKS_S
        check(previous == initial["raster"], f"Bad prefill raster count: {run}")
        for index, row in enumerate(rows, 1):
            tick = start + (end - start) * index // INTERVALS
            through = max(0, tick - epoch) * rate // TICKS_S
            check(int(row[f"stream{i}.rasterLines"]) == through - previous, f"Wrong raster count: {run}, slot {index}")
            previous = through
        check(previous == final["raster"], f"Bad final raster count: {run}")
        states.append(dict(case=case.name, source=data["stream_types"][i], epoch_tick=epoch,
                           first_raster_tick=line_tick(epoch, 1, rate), last_raster_tick=line_tick(epoch, previous, rate),
                           roi_raster=final["raster"] - initial["raster"],
                           roi_raster_after_1ms=final["raster"] - (start + ONE_MS - epoch) * rate // TICKS_S,
                           **{f"{stage}_{key}": snap[key] for stage, snap in (("start", initial), ("end", final))
                              for key in SNAP_COLS}))
    if traced:
        found = set()
        with (run / "simulation.log").open(encoding="utf-8") as log:
            for record in log:
                if not record.startswith("STREAM_LINE "):
                    continue
                fields = dict(token.split("=", 1) for token in record.split()[1:])
                i, index = int(fields["source"][-1]), int(fields["line"])
                raster_events = ({"admit", "overflow"}, {"consume", "underflow"})
                if index < 7 and fields["event"] in raster_events[i]:
                    check((i, index) not in found and int(fields["tick"]) == line_tick(epochs[i], index + 1, rate),
                          f"Trace disagrees with effective raster clock: {run}")
                    found.add((i, index))
        check(len(found) == 14, f"Incomplete start-of-run trace: {run}")

    first = (start + ONE_MS - epochs[0]) * rate // TICKS_S + 1
    gaps = []
    for ordinal in range(first, ends[0]["raster"] + 1):
        tick = line_tick(epochs[0], ordinal, rate)
        near = (tick - epochs[1]) * rate // TICKS_S
        gaps.append(min(abs(line_tick(epochs[1], k, rate) - tick) for k in (near, near + 1)))
    return min(gaps), max(gaps), states


def collect(case, run, baseline, plan, reference_result, reference_losses):
    new = case.treatment != "original"
    data, cfg = validate_config(case, run, plan)
    if new:
        summary = audit(run, baseline)
        check(csv_rows(run / "dma_regions.csv") == csv_rows(case.ref / "dma_regions.csv"), f"DMA sources moved: {run}")
        rows = intervals(run, data, baseline, plan)
        losses = miss_rows(run, case.name, cfg, data, rows, data["replay_periods"])
        atomic_csv(run / "phase_intervals.csv", rows)
    else:
        summary = reference_result
        rows = csv_rows(run / "crossover_intervals.csv")
        losses = [dict(row, case=case.name) for row in reference_losses if row["case"] == run.name]
    check(len(rows) == INTERVALS and [int(row["slots"]) for row in rows] == [r["expected_slots"] for r in plan],
          f"Different per-interval opportunities: {run}")
    gap_min, gap_max, states = actual_rasters(case, run, data, rows, new)
    cpu = [float(row["normalized_ipc"]) for row in csv_rows(run / "cpu.csv")]
    worst_slice = min(float(row[f"cpu{i}_normalized_ipc"]) for row in rows for i in range(4))
    tiles = [int(npu["tiles"]) for npu in csv_rows(run / "npu.csv")]
    streams = csv_rows(run / "streams.csv")
    start = data["roi_start"]
    result = dict(case=case.name, fps=case.fps, policy=case.policy, treatment=case.treatment,
                  isp_delay_ticks=case.phase, service_us=case.service_us, gap_min_ticks=gap_min, gap_max_ticks=gap_max,
                  isp_epoch_tick=states[0]["epoch_tick"], display_epoch_tick=states[1]["epoch_tick"],
                  isp_start_queued=states[0]["start_queued"], display_start_queued=states[1]["start_queued"],
                  display_start_ready=states[1]["start_ready"],
                  min_ipc_pct=f"{min(cpu)*100:.4f}", worst_100us_pct=f"{worst_slice*100:.4f}",
                  npu0_tiles=tiles[0], npu1_tiles=tiles[1],
                  combined_tiles_s=f"{sum(tiles)*TICKS_S/(data['roi_end']-start):.2f}")
    for i, (label, stream) in enumerate(zip(("isp", "display"), streams)):
        source_losses = [loss for loss in losses if loss["source"] == label]
        check(len(source_losses) == int(stream["overflow"]) + int(stream["underflow"]) ==
              sum(int(row[LOSS_FIELDS[i]]) for row in rows), f"Incomplete loss trace: {run}")
        check(all(sum(int(row[f"{label}_{metric}"]) for row in rows) == int(stream[key])
                  for metric, key in (("grants", "granted"), ("accepted_bytes", "accepted_bytes"),
                                      ("responded_bytes", "responded_bytes"))), f"Bad transaction totals: {run}")
        result.update({f"{label}_due": int(stream["raster_lines"]), f"{label}_loss": len(source_losses),
                       f"{label}_loss_after_1ms": sum(int(row["raster_tick"]) > start + ONE_MS for row in source_losses)})
    result.update(display_all90_at_miss=sum(row["source"] == "display" and int(row["granted_bytes"]) == LINE_BYTES
                                           for row in losses),
                  display_grants=int(streams[1]["granted"]), display_accept_B=int(streams[1]["accepted_bytes"]),
                  display_response_B=int(streams[1]["responded_bytes"]), slots=int(summary["slots"]),
                  grants=int(summary["grants"]), reference=str(case.ref.relative_to(CROSS.parent)))
    for key in ("slots", "grants"):
        check(result[key] == sum(int(row[key]) for row in rows), f"Bad ROI {key}: {run}")
    return result, states, losses


def report(root, partial):
    confirm_previous()
    notes = {row["case"]: row for row in csv_rows(root / "manifest.csv")}
    refs = {row["case"]: row for row in csv_rows(CROSS / "cross_results.csv")}
    ref_losses = csv_rows(CROSS / "cross_losses.csv")
    baselines = {int(row["fps"]): Path(row["run"]) for row in csv_rows(ORIGINAL / "baselines.csv")
                 if row["status"] == "complete"}
    records, states, losses = [], [], []
    for policy in POLICIES:
        plan = [{k: int(v) for k, v in row.items()} for row in csv_rows(root / f"{policy}-track75.csv")]
        for fps in RATES:
            group = [Case(fps, policy, "original"), *(c for c in cases() if c.policy == policy and c.fps == fps)]
            for case in group:
                if case.treatment == "original":
                    path = case.ref
                elif notes[case.name]["status"] == "complete":
                    path = Path(notes[case.name]["run"])
                else:
                    check(partial, f"Unfinished {case.name}, see manifest.csv")
                    continue
                check(successful(path), f"Unsuccessful run: {path}")
                record, snaps, misses = collect(case, path, baselines[fps], plan, refs[case.ref.name], ref_losses)
                records.append(record)
                states.extend(snaps)
                losses.extend(misses)
                print(f"{case.name} audited: ISP/Display {record['isp_loss']}/{record['display_loss']}", flush=True)
    atomic_csv(root / "results.csv", records)
    atomic_csv(root / "phase_state.csv", states)
    atomic_csv(root / "losses.csv", losses)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    report(args.batch.resolve(), args.partial)
