"""Align CPU IPC, line misses and NPU progress across the QoS experiments."""

import argparse
import csv
import json
from collections import Counter
from configparser import ConfigParser
from pathlib import Path

from scale_metrics import SNAP, check, write_csv


def csv_rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def configuration(run):
    cfg = ConfigParser(interpolation=None)
    cfg.read(run / "config.ini", encoding="utf-8")
    return cfg


def details(run):
    return json.loads((run / "run.json").read_text(encoding="utf-8"))


def timing_id(info):
    return info["roi_start"], info["roi_end"], info["roi_slices"]


def plan(info):
    return ([f["period_cycles"] for f in info["feedback"]] or info["replay_periods"]
            or [info["budget_period"]] * info["roi_slices"])


def phases(cfg):
    return tuple(cfg[f"system.stream{i}"].getint("phase") for i in range(2))


def reference_rates(batches):
    rates = {}
    for batch in batches:
        for path in sorted(batch.glob("*-solo*/npu.csv")):
            run = path.parent
            cfg = configuration(run)
            info = details(run)
            for npu in csv_rows(path):
                if npu["active"] != "True":
                    continue
                clocks = cfg["system." + npu["source"]].getint("compute_cycles")
                key = (timing_id(info), cfg["system.stream0"].getint("fps"), clocks)
                check(key not in rates, f"Ambiguous solo reference {key}")
                rates[key] = (float(npu["tiles_per_second"]), run.name, tuple(plan(info)), phases(cfg))
    return rates


def matching_base(baselines, info):
    window = timing_id(info)
    for candidate in baselines:
        old = details(candidate)
        if timing_id(old) == window:
            check(old["mode"] == "cpu-only" and old["binaries"] == info["binaries"],
                  f"Wrong CPU-only program or mode for {candidate}")
            return candidate
    raise ValueError(f"No CPU-only matching both window and intervals {window}")


def miss_rows(run, label, cfg, info, slices, parts):
    if not cfg["system.stream0"].getboolean("trace_losses", fallback=False):
        return []
    counts = Counter()
    seen = set()
    misses = []
    start = info["roi_start"]
    step = (info["roi_end"] - start) // len(parts)
    frequency = info["ticks_per_second"]
    with (run / "simulation.log").open(encoding="utf-8") as log:
        for line in log:
            if not line.startswith("STREAM_LINE "):
                continue
            record = dict(token.split("=", 1) for token in line.split()[1:])
            when = int(record["tick"])
            if not start < when <= info["roi_end"]:
                continue
            kind = record["event"]
            if kind not in ("overflow", "underflow"):
                continue
            index = int(record["source"][-1])
            raster = int(record["line"])
            identity = index, raster
            check(identity not in seen, f"Duplicate media loss: {label} {identity}")
            seen.add(identity)
            epoch = info["stream_end"][index][-1]
            source = cfg[record["source"]]
            hz = source.getint("height") * source.getint("fps")
            expected = epoch + ((raster + 1) * frequency + hz - 1) // hz
            check(when == expected, f"Wrong raster tick: {label} {identity}")
            segment = (when - start - 1) // step
            segment_start = start + segment * step
            counts[(segment, index, kind)] += 1
            misses.append(dict(
                case=label, source=info["stream_types"][index], index=raster,
                event=kind, raster_tick=when, raster_epoch_tick=epoch,
                roi_elapsed_us=(when - start) / 1e6,
                motif_phase_us=(when - start) % (step * 5) / 1e6,
                interval=segment + 1, interval_start_tick=segment_start,
                interval_phase_us=(when - segment_start) / 1e6, issue_period_cycles=parts[segment],
                queue_at_raster=record["queue"], candidate_ready_tick=record["ready"],
                granted_bytes=record["issued"], received_bytes=record["received"],
            ))
    for i, interval in enumerate(slices):
        for index, kind, stat in ((0, "overflow", "overflowLines"), (1, "underflow", "underflowLines")):
            check(counts[i, index, kind] == int(interval[f"stream{index}.{stat}"]),
                  f"Miss trace does not match gem5 stats: {label}, interval {i + 1}")
    return misses


def collect(label, run, baselines, references):
    info = details(run)
    cfg = configuration(run)
    baseline = matching_base(baselines, info)
    summary = csv_rows(run / "summary.csv")[0]
    measured = csv_rows(run / "slices.csv")
    denominators = csv_rows(baseline / "slices.csv")
    cores = csv_rows(run / "cpu.csv")
    core_base = {row["core"]: float(row["ipc"]) for row in csv_rows(baseline / "cpu.csv")}
    parts = plan(info)
    check(len(parts) == len(measured) == len(denominators), f"Unpaired subwindows: {label}")
    row = dict(case=label, run=str(run), baseline=str(baseline), roi_us=summary["roi_us"],
               interval_us=float(summary["roi_us"]) / len(parts),
               fps=cfg["system.stream0"].getint("fps"),
               isp_phase_ticks=phases(cfg)[0], display_phase_ticks=phases(cfg)[1],
               mode="feedback" if info["feedback"] else "replay",
               periods_cycles="/".join(map(str, parts)),
               opportunities=summary["slots"], grants=summary["grants"],
               aged_grants=summary["aged_grants"], npu_reassignments=summary.get("npu_reassignments", "0"),
               npu_total_tiles=summary["npu_tiles"])
    intervals = []
    for i, (meas, denom, period) in enumerate(zip(measured, denominators, parts)):
        check(meas["elapsed_us"] == denom["elapsed_us"], "Different subwindow end")
        record = dict(case=label, interval=i + 1, end_us=meas["elapsed_us"], period_cycles=period,
                      opportunities=meas["slots"], grants=meas["grants"],
                      isp_lost=meas["stream0.overflowLines"], display_lost=meas["stream1.underflowLines"],
                      isp_due=meas["stream0.rasterLines"], display_due=meas["stream1.rasterLines"],
                      npu0_tiles=meas["npu0_tiles"], npu1_tiles=meas["npu1_tiles"])
        for core in cores:
            name = core["core"]
            record[name + "_relative_ipc"] = float(meas[name + "_ipc"]) / float(denom[name + "_ipc"])
        if info["feedback"]:
            record["max_wait_ratio"] = max(info["feedback"][i]["core_wait_ratios"])
        else:
            record["max_wait_ratio"] = ""
        intervals.append(record)
    for core in cores:
        name = core["core"]
        full_ipc = float(core["ipc"]) / core_base[name]
        minimum = min(intervals, key=lambda interval: interval[name + "_relative_ipc"])
        row[name + "_relative_ipc"] = full_ipc
        row[name + "_worst_interval_ipc"] = minimum[name + "_relative_ipc"]
        row[name + "_worst_interval"] = minimum["interval"]
    row["min_ipc"] = min(row[core["core"] + "_relative_ipc"] for core in cores)
    row["min_interval_ipc"] = min(row[core["core"] + "_worst_interval_ipc"] for core in cores)
    for i, stream in enumerate(csv_rows(run / "streams.csv")):
        kind = stream["kind"]
        start, end = (dict(zip(SNAP, info["stream_" + bound][i])) for bound in ("start", "end"))
        for field in ("raster_lines", "delivered_lines", "initial_pending", "final_pending",
                      "initial_ready", "final_ready", "granted", "delivered_bytes", "responded_bytes"):
            row[kind + "_" + field] = stream[field]
        row[kind + "_lost"] = int(stream["overflow"]) + int(stream["underflow"])
        row[kind + "_initial_buffered_bytes"] = start["buffered"]
        row[kind + "_final_buffered_bytes"] = end["buffered"]
        row[kind + "_final_inflight_bytes"] = end["inflight"]
        row[kind + "_first_raster"] = start["raster"]
        row[kind + "_last_raster"] = end["raster"] - 1
    norm = []
    for npu in csv_rows(run / "npu.csv"):
        name = npu["source"]
        clocks = cfg["system." + name].getint("compute_cycles")
        row[name + "_compute_cycles"] = clocks
        for field in ("tiles", "tiles_per_second", "longest_no_progress_us", "output_wait_us", "grants"):
            row[name + "_" + field] = npu[field]
        reference = references.get((timing_id(info), row["fps"], clocks))
        ratio, description = None, ""
        if reference and npu["active"] == "True":
            rate, source, solo_plan, solo_phases = reference
            ratio = float(npu["tiles_per_second"]) / rate
            description = source
            if tuple(parts) != solo_plan:
                description += " (fixed-budget reference; different trajectory)"
            if phases(cfg) != solo_phases:
                description += " (unshifted reference)"
            norm.append(ratio)
        row[name + "_solo_ratio"] = ratio
        row[name + "_solo_reference"] = description
    row["min_solo_ratio"] = min(norm) if norm else None
    row["passes_cpu_media"] = row["min_ipc"] >= 0.9 and not (row["isp_lost"] or row["display_lost"])
    return row, intervals, miss_rows(run, label, cfg, info, measured, parts)


def export(output, baselines, reference_batches, batches):
    references = reference_rates(reference_batches)
    table, intervals, losses = [], [], []
    for value in batches:
        prefix, separator, batch = value.partition("=")
        check(bool(separator), "Use a descriptive prefix before each batch path")
        for path in sorted(Path(batch).glob("*/summary.csv")):
            if not (path.parent / "streams.csv").is_file() or details(path.parent)["mode"] == "cpu-only":
                continue
            row, period_rows, events = collect(f"{prefix}-{path.parent.name}", path.parent, baselines, references)
            table.append(row)
            intervals.extend(period_rows)
            losses.extend(events)
    check(bool(table), "No completed cases to compare")
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "comparison.csv", table)
    write_csv(output / "intervals.csv", intervals)
    write_csv(output / "loss_events.csv", losses)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline", type=Path, action="append", required=True)
    parser.add_argument("--reference", type=Path, action="append", default=[])
    parser.add_argument("--batch", action="append", required=True)
    args = parser.parse_args()
    export(args.output, args.baseline, args.reference, args.batch)
