"""Audit a scale run and export per-source and boundary-aware metrics."""

import argparse
import csv
import json
import math
import re
from configparser import ConfigParser
from pathlib import Path

from check_run import read_stat_blocks


SNAP = ("raster", "admitted", "delivered", "overflow", "underflow", "accepted", "responded",
        "discarded", "buffered", "queued", "ready", "inflight", "retained", "grants",
        "rejected", "retries", "epoch")
REGION = re.compile(r"(?:NPU|STREAM)_DMA_REGION base=(\d+) bytes=(\d+) name=(\S+) requestor=(\d+)")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def write_csv(path, rows):
    if rows:
        with path.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def stats_at(run, info):
    blocks = {int(block["simTicks"]): block for block in read_stat_blocks(run / "stats.txt")}
    duration = info["roi_end"] - info["roi_start"]
    step = duration // info["roi_slices"]
    check(sorted(blocks) == list(range(step, duration + 1, step)), f"Incomplete ROI: {run}")
    return [blocks[tick] for tick in sorted(blocks)]


def integer(stats, key):
    return int(stats.get(key, 0))


def percentile(stats, prefix, quantile):
    buckets = []
    for key, value in stats.items():
        if not key.startswith(prefix):
            continue
        label = key[len(prefix):]
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", label)
        if match:
            buckets.append((int(match[1]), label, int(value)))
        elif label in ("underflows", "overflows"):
            buckets.append((-1 if label == "underflows" else math.inf, label, int(value)))
    target = math.ceil(sum(count for _, _, count in buckets) * quantile)
    if target == 0:
        return ""
    for _, label, count in sorted(buckets):
        target -= count
        if target <= 0:
            return label
    raise AssertionError("Missing histogram bucket")


def physical_bytes(stats, source, direction):
    name = "Read" if direction == "read" else "Write"
    return ctrl_sum(stats, f"requestor{name}Bytes::{source}")


def controller_names(stats):
    return sorted(key.removesuffix(".dram.dramBytesRead") for key in stats
                  if re.fullmatch(r"system\.mem_ctrl\d*\.dram\.dramBytesRead", key))


def ctrl_sum(stats, suffix):
    return sum(integer(stats, f"{ctrl}.{suffix}") for ctrl in controller_names(stats))


def queue_p95(stats, controllers, kind):
    merged = {}
    suffix = f".{kind}QLenPdf::"
    for key, count in stats.items():
        if suffix in key:
            ctrl, value = key.split(suffix, 1)
            if ctrl in controllers and value.isdecimal():
                merged[value] = merged.get(value, 0) + int(count)
    return percentile(merged, "", .95)


def normalized_basis(baseline, info, config):
    if not baseline:
        return {}
    old = json.loads((baseline / "run.json").read_text())
    check(old["mode"] == "cpu-only" and old["binaries"] == info["binaries"] and
          (old["roi_start"], old["roi_end"]) == (info["roi_start"], info["roi_end"]),
          f"Baseline and workload ROI differ: {baseline}")
    cfg = ConfigParser(interpolation=None)
    cfg.read(baseline / "config.ini", encoding="utf-8")
    sections = ["system.clk_domain", "system.l2cache"] + [section for section in cfg.sections()
                if re.fullmatch(r"system\.mem_ctrl\d*(?:\.dram)?", section)]
    for name in sections:
        check(dict(cfg[name]) == dict(config[name]), f"Different baseline section: {name}")
    return stats_at(baseline, old)[-1]


def audit(run, baseline):
    info = json.loads((run / "run.json").read_text())
    config = ConfigParser(interpolation=None)
    config.read(run / "config.ini", encoding="utf-8")
    seconds = (info["roi_end"] - info["roi_start"]) / info["ticks_per_second"]
    blocks = stats_at(run, info)
    final = blocks[-1]
    base = normalized_basis(baseline, info, config)
    cores, tiles, streams, slices = [], [], [], []
    cpu_count, npu_count = info["cpu_count"], info["npu_count"]
    check(len(info["workbegin_ticks"]) == cpu_count and max(info["workbegin_ticks"]) < info["roi_start"],
          "Missing CPU workbegin or warmup")
    regions = sorted((int(base), int(size), name, int(source)) for base, size, name, source in
                     REGION.findall((run / "simulation.log").read_text(encoding="utf-8")))
    check(len(regions) == npu_count + len(info.get("stream_types", [])), "Missing DMA address records")
    check(all(a[0] + a[1] <= b[0] for a, b in zip(regions, regions[1:])) and
          len({r[3] for r in regions}) == len(regions), "Overlapping DMA buffers or duplicate requestor IDs")
    write_csv(run / "dma_regions.csv", [dict(base=a, bytes=b, name=c, requestor=d) for a, b, c, d in regions])

    for i in range(cpu_count):
        name = f"cpu{i}" if cpu_count > 1 else "cpu"
        key = f"system.{name}"
        inst_key = f"{key}.commitStats0.numInsts"
        cycles_key = f"{key}.numCycles"
        prev = 0
        for block in blocks:
            now = integer(block, inst_key)
            check(now > prev and integer(block, cycles_key) == integer(block, "simTicks") // info["clock_period_ticks"],
                  f"{name} not active throughout the ROI")
            prev = now
        ipc = integer(final, inst_key) / integer(final, cycles_key)
        ratio = ipc / (integer(base, inst_key) / integer(base, cycles_key)) if baseline else None
        hist = f"{key}.lsq0.loadToUse::"
        miss_ticks = integer(final, f"{key}.dcache.ReadReq.missLatency::{name}.data")
        misses = integer(final, f"{key}.dcache.ReadReq.misses::{name}.data")
        cores.append(dict(core=name, program=Path(info["binaries"][i]).name,
                          pid=config[f"{key}.workload"]["pid"],
                          retired_instructions=integer(final, inst_key), cycles=integer(final, cycles_key),
                          ipc=ipc, normalized_ipc=ratio, l1d_read_misses=misses,
                          mean_l1d_read_miss_ns=miss_ticks * 1e9 / info["ticks_per_second"] / misses
                          if misses else None,
                          p95_load_to_use_cycles=percentile(final, hist, .95),
                          p99_load_to_use_cycles=percentile(final, hist, .99),
                          max_load_to_use_cycles=final.get(hist + "max_value", ""),
                          dram_read_MBps=physical_bytes(final, name + ".data", "read") / seconds / 1e6))
    check(len({c["pid"] for c in cores}) == cpu_count, "Per-core SE processes must be distinct")

    for i in range(npu_count):
        source = f"npu{i}" if npu_count > 1 else "npu"
        pre = f"system.{source}."
        completed = integer(final, pre + "completedTiles")
        active = info["npu_start_ticks"][i] is not None
        check(active or not completed, f"Disabled {source} retired work")
        tiles.append(dict(source=source, active=active, tiles=completed, tiles_per_second=completed / seconds,
                          longest_no_progress_us=integer(final, pre + "longestNoProgress") / 1e6
                          if active and pre + "longestNoProgress" in final else None,
                          output_wait_us=(integer(final, pre + "outputWaitTicks") +
                                          integer(final, pre + "bothWaitTicks")) / 1e6,
                          grants=integer(final, pre + "newRequests"),
                          dram_read_MBps=physical_bytes(final, source, "read") / seconds / 1e6,
                          dram_write_MBps=physical_bytes(final, source, "write") / seconds / 1e6))

    for i, kind in enumerate(info.get("stream_types", [])):
        source = f"stream{i}" if len(info["stream_types"]) > 1 else "stream"
        key = f"system.{source}"
        cfg = config[key]
        bytes_line = cfg.getint("width") * cfg.getint("pixel_bytes")
        line_rate = cfg.getint("height") * cfg.getint("fps")
        a, b = (dict(zip(SNAP, state[i])) for state in (info["stream_start"], info["stream_end"]))
        for t, snap in ((info["roi_start"], a), (info["roi_end"], b)):
            check(snap["accepted"] - snap["responded"] == snap["inflight"], f"{kind} DMA bytes not conserved")
            check(snap["rejected"] - snap["retries"] == bool(snap["retained"]), f"{kind} retry mismatch")
            if snap["epoch"]:
                expected = max(0, t - snap["epoch"]) * line_rate // info["ticks_per_second"]
                check(snap["raster"] == expected, f"{kind} raster clock mismatch {snap['raster']} vs {expected}")
            check(snap["responded"] == bytes_line * snap["delivered"] + snap["discarded"] + snap["buffered"],
                  f"{kind} response bytes not conserved")
            if kind == "display":
                check(snap["raster"] == snap["delivered"] + snap["underflow"], "Display consumption not conserved")
            else:
                check(snap["raster"] == snap["admitted"] + snap["overflow"] and
                      snap["admitted"] == snap["delivered"] + snap["queued"], f"{kind} lines not conserved")
        delta = {k: b[k] - a[k] for k in SNAP}
        for stat, column in (("rasterLines", "raster"), ("deliveredLines", "delivered"),
                             ("issuedBytes", "accepted"), ("responseBytes", "responded")):
            check(delta[column] == integer(final, f"{key}.{stat}"), f"{kind} ROI counter mismatch: {stat}")
        streams.append(dict(source=source, kind=kind, bytes_per_line=bytes_line,
                            offered_MBps=bytes_line * line_rate / 1e6 if b["epoch"] else 0,
                            raster_lines=delta["raster"], delivered_lines=delta["delivered"],
                            overflow=delta["overflow"], underflow=delta["underflow"],
                            delivered_bytes=delta["delivered"] * bytes_line, accepted_bytes=delta["accepted"],
                            responded_bytes=delta["responded"], granted=delta["grants"], rejected=delta["rejected"],
                            retries=delta["retries"], initial_ready=a["ready"], final_ready=b["ready"],
                            initial_pending=a["queued"], final_pending=b["queued"],
                            dram_read_MBps=physical_bytes(final, source, "read") / seconds / 1e6,
                            dram_write_MBps=physical_bytes(final, source, "write") / seconds / 1e6))

    grants = integer(final, "system.dma_budget.grants")
    slots = integer(final, "system.dma_budget.slots")
    check(grants <= slots and grants == sum(n["grants"] for n in tiles) + sum(s["granted"] for s in streams),
          "DMA per-source grants differ from shared grants")
    last = {}
    for index, block in enumerate(blocks):
        row = dict(slice=index + 1, elapsed_us=integer(block, "simTicks") / 1e6)
        for path, label in (("system.dma_budget.slots", "slots"), ("system.dma_budget.grants", "grants")):
            row[label] = integer(block, path) - integer(last, path)
        for record in cores:
            name = record["core"]
            path = f"system.{name}."
            insts = path + "commitStats0.numInsts"
            cycles = path + "numCycles"
            miss_latency = path + f"dcache.ReadReq.missLatency::{name}.data"
            misses = path + f"dcache.ReadReq.misses::{name}.data"
            retired = integer(block, insts) - integer(last, insts)
            elapsed_cycles = integer(block, cycles) - integer(last, cycles)
            miss_count = integer(block, misses) - integer(last, misses)
            row[name + "_ipc"] = retired / elapsed_cycles
            row[name + "_mean_l1d_read_miss_ns"] = (
                (integer(block, miss_latency) - integer(last, miss_latency)) * 1e9 /
                info["ticks_per_second"] / miss_count if miss_count else None
            )
        for record in tiles:
            path = f"system.{record['source']}.completedTiles"
            row[record["source"] + "_tiles"] = integer(block, path) - integer(last, path)
        for record in streams:
            for stat in ("rasterLines", "deliveredLines", "overflowLines", "underflowLines"):
                name = record["source"] + "." + stat
                path = "system." + name
                row[name] = integer(block, path) - integer(last, path)
        slices.append(row)
        last = block
    ratios = [c["normalized_ipc"] for c in cores] if baseline else []
    controllers = controller_names(final)
    check(len(controllers) == info.get("memory_channels", 1), "Missing DRAM channel statistics")
    write_csv(run / "controllers.csv", [dict(controller=name,
              read_MBps=integer(final, f"{name}.dram.dramBytesRead") / seconds / 1e6,
              write_MBps=integer(final, f"{name}.dram.dramBytesWritten") / seconds / 1e6,
              read_q_p95=queue_p95(final, [name], "rd"), write_q_p95=queue_p95(final, [name], "wr"))
              for name in controllers])
    summary = dict(case=run.name, cpu_count=cpu_count, npu_count=npu_count, policy=info["dma_policy"],
                   initial_period=info["budget_period"], roi_us=seconds * 1e6,
                   min_ipc=min(ratios) if ratios else None,
                   worst_core=cores[ratios.index(min(ratios))]["core"] if ratios else None,
                   all_cpu_ge_90=all(v >= .9 for v in ratios) if ratios else None,
                   slots=slots, grants=grants, aged_grants=integer(final, "system.dma_budget.agedGrants"),
                   npu_reassignments=integer(final, "system.dma_budget.npuRoundRobinReassignments"),
                   npu_tiles=sum(t["tiles"] for t in tiles),
                   dram_read_MBps=ctrl_sum(final, "dram.dramBytesRead") / seconds / 1e6,
                   dram_write_MBps=ctrl_sum(final, "dram.dramBytesWritten") / seconds / 1e6,
                   read_q_p95=queue_p95(final, controllers, "rd"),
                   write_q_p95=queue_p95(final, controllers, "wr"),
                   read_retry=ctrl_sum(final, "numRdRetry"),
                   write_retry=ctrl_sum(final, "numWrRetry"),
                   overflow=sum(s["overflow"] for s in streams), underflow=sum(s["underflow"] for s in streams))
    for filename, data in (("cpu.csv", cores), ("npu.csv", tiles), ("streams.csv", streams),
                           ("summary.csv", [summary]), ("slices.csv", slices)):
        write_csv(run / filename, data)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.run, args.baseline)))
