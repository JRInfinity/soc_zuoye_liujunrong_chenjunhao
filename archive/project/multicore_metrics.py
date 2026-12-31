import argparse
import configparser
import json
import re
from pathlib import Path

from check_run import l1d_read_sample, read_stat_blocks, require
from diagnose import CTRL, queue_histogram, write_csv
from matrices import verify_outputs

REGION = re.compile(r"NPU_DMA_REGION base=(\d+) bytes=(\d+)(?: name=(\S+) requestor=(\d+))?")
TRACE = re.compile(r"^NPU_TRACE (\S+) (\w+) tile=(\d+) tick=(\d+)$", re.MULTILINE)
GRANT = re.compile(r"^DMA_GRANT tick=(\d+) client=(\d+)$", re.MULTILINE)


def integer(stats, key):
    return int(stats.get(key, 0))


def read_cases(run):
    info = json.loads((run / "run.json").read_text())
    log = (run / "simulation.log").read_text()
    regions = sorted((int(base), int(size), name, requestor)
                     for base, size, name, requestor in REGION.findall(log))
    config = configparser.ConfigParser(interpolation=None)
    config.read(run / "config.ini")
    names = ("npu0", "npu1") if "system.npu1" in config else ("npu",)
    if len(names) == 1:
        info.setdefault("npu_start_ticks", [None if info["mode"] == "cpu-only" else info["workbegin"]])
    require(len(regions) == len(names), f"Unexpected count of physical NPU areas in {run.name}")
    require(all(a[0] + a[1] <= b[0] for a, b in zip(regions, regions[1:])), "Overlapping NPU areas")
    require(len(names) == 1 or (len({r[3] for r in regions}) == len(names) and
                               {r[2] for r in regions} == {f"system.{name}" for name in names}),
            "Dual NPU requestor labels or IDs are missing or duplicated")
    for name in names:
        require(config[f"system.{name}"]["dma"].startswith("system.membus.cpu_side_ports"),
                f"Unexpected DMA connectivity for {name}")
    require(config["system.mem_ctrl"]["port"].startswith("system.membus.mem_side_ports"),
            "Unexpected memory controller connectivity")
    return info, log, config, names, regions


def npu_metrics(tail, name, line, scale, max_in_flight):
    prefix = f"system.{name}."
    result = {}
    pending = 0
    for direction in ("read", "write"):
        label = direction.title()
        requests = integer(tail, prefix + direction + "Requests")
        responses = integer(tail, prefix + direction + "Responses")
        accesses = integer(tail, f"{CTRL}requestor{label}Accesses::{name}")
        physical_bytes = integer(tail, f"{CTRL}requestor{label}Bytes::{name}")
        require(requests == accesses, f"{name} {direction} acceptance mismatch at MemCtrl")
        require(abs(requests - responses) <= max_in_flight, f"{name} response accounting error")
        pending += requests - responses
        result.update({f"{direction}_requests": requests, f"{direction}_responses": responses,
                       f"memctrl_{direction}_bursts": accesses,
                       f"dma_{direction}_MBps": requests * line * scale,
                       f"memctrl_{direction}_MBps": accesses * line * scale,
                       f"dram_{direction}_MBps": physical_bytes * scale})
    require(abs(pending) <= max_in_flight, f"{name} combined in-flight accounting error")
    rejected = integer(tail, prefix + "rejected")
    retries = integer(tail, prefix + "retries")
    require(abs(rejected - retries) <= 1, f"{name} retry accounting error")
    result.update(tiles=integer(tail, prefix + "completedTiles"), rejected=rejected, retries=retries)
    return result


def check_functional(run):
    info, log, config, names, regions = read_cases(run)
    require(len(names) == 2 and info["cause"] == "NPU tile pairs completed", "Incomplete dual NPU run")
    tail = list(read_stat_blocks(run / "stats.txt"))[-1]
    events = {(name, event, int(tile)): int(tick) for name, event, tile, tick in TRACE.findall(log)}
    grants = [(int(tick), int(client)) for tick, client in GRANT.findall(log)]
    period = info["clock_period_ticks"]
    interval = period * int(config["system.dma_budget"]["period_cycles"])
    scale = info["ticks_per_second"] / ((info["roi_end"] - info["roi_start"]) * 10**6)
    require(len(grants) == integer(tail, "system.dma_budget.grants") == 88,
            "Functional run used an unexpected number of DMA grants")
    require(all(b[0] - a[0] >= interval for a, b in zip(grants, grants[1:])), "Budget overscheduled")
    result = {"grants": len(grants), "interval_ticks": interval, "regions": regions, "npus": {}}
    for index, name in enumerate(names):
        model = config[f"system.{name}"]
        counts = npu_metrics(tail, name, 64, scale, int(model["max_in_flight"]))
        require((counts["read_requests"], counts["write_requests"], counts["read_responses"],
                 counts["write_responses"], counts["tiles"]) == (12, 32, 12, 32, 2),
                f"Functional DMA accounting failed for {name}")
        require(counts["rejected"] == counts["retries"], f"Outstanding retry at exit for {name}")
        require(sum(client == index for _, client in grants) == 44, f"Missing grants for {name}")
        checked = verify_outputs(run / ("matrices.in.bin" if index == 0 else "matrices1.in.bin"),
                                 run / f"matrices{index}.out.bin")
        step = {label: [events[f"system.{name}", label, tile] for tile in range(2)]
                for label in ("input_ready", "compute_start", "compute_done", "write_done")}
        gate = max(step["input_ready"][1], step["compute_done"][0])
        expected = ((gate + period - 1) // period) * period
        require(step["compute_start"][1] == expected, f"Second compute edge mismatch in {name}")
        for tile in range(2):
            begin = step["compute_start"][tile]
            done = step["compute_done"][tile]
            require(step["input_ready"][tile] <= begin and done <= step["write_done"][tile] and
                    done - begin == int(model["compute_cycles"]) * period,
                    f"Invalid tile {tile} timeline in {name}")
        result["npus"][name] = {"checked_elements": checked, **counts, **step}
    (run / "functional.json").write_text(json.dumps(result, indent=2) + "\n")


def measure(run, require_tile_progress=True):
    info, _, config, names, regions = read_cases(run)
    start, end = info["roi_start"], info["roi_end"]
    duration = end - start
    frequency = info["ticks_per_second"]
    scale = frequency / (duration * 10**6)
    ns_per_tick = 10**9 / frequency
    line = int(config["system"]["cache_line_size"])
    blocks = {int(block["simTicks"]): block for block in read_stat_blocks(run / "stats.txt")}
    count = info.get("roi_slices", 5)
    require(sorted(blocks) == [duration * index // count for index in range(1, count + 1)],
            f"Unexpected ROI snapshots in {run.name}")
    tail = blocks[duration]
    require(len(info["workbegin_ticks"]) == 2 and max(info["workbegin_ticks"]) < start,
            f"Both CPUs must warm up before {run.name}")
    require(config["system.cpu0.workload"]["pid"] != config["system.cpu1.workload"]["pid"],
            "The SE processes must have distinct IDs")
    row = dict(case=run.name, roi_start=start, roi_end=end,
               writebacks_ctrl_bursts=integer(tail, f"{CTRL}requestorWriteAccesses::writebacks"),
               writebacks_dram_MBps=integer(tail, f"{CTRL}requestorWriteBytes::writebacks") * scale,
               total_dram_read_MBps=integer(tail, f"{CTRL}dram.dramBytesRead") * scale,
               total_dram_write_MBps=integer(tail, f"{CTRL}dram.dramBytesWritten") * scale,
               read_queue_mean=queue_histogram(tail, "rd")[0], write_queue_mean=queue_histogram(tail, "wr")[0],
               budget_slots=integer(tail, "system.dma_budget.slots"),
               budget_grants=integer(tail, "system.dma_budget.grants"))
    for index in range(2):
        cpu = f"cpu{index}"
        insts = integer(tail, f"system.{cpu}.commitStats0.numInsts")
        cycles = integer(tail, f"system.{cpu}.numCycles")
        require(cycles * info["clock_period_ticks"] == duration and insts > 0, f"Invalid {cpu} ROI")
        latency, misses = l1d_read_sample(tail, cpu)
        row.update({f"{cpu}_workload": Path(info["binaries"][index]).name,
                    f"{cpu}_insts": insts, f"{cpu}_cycles": cycles, f"{cpu}_ipc": insts / cycles,
                    f"{cpu}_l1d_read_ns": latency / misses * ns_per_tick,
                    f"{cpu}_ctrl_read_ns": float(tail[f"{CTRL}requestorReadAvgLat::{cpu}.data"]) * ns_per_tick,
                    f"{cpu}_ctrl_read_bursts": integer(tail, f"{CTRL}requestorReadAccesses::{cpu}.data"),
                    f"{cpu}_dram_read_MBps": integer(tail, f"{CTRL}requestorReadBytes::{cpu}.data") * scale})
    all_grants = 0
    for index, name in enumerate(names):
        model = config[f"system.{name}"]
        details = npu_metrics(tail, name, line, scale, int(model["max_in_flight"]))
        active_tick = info["npu_start_ticks"][index]
        active_ticks = end - max(start, active_tick) if active_tick is not None else 0
        granted = integer(tail, f"system.{name}.newRequests")
        all_grants += granted
        row.update({f"npu{index}_{key}": value for key, value in details.items()})
        row.update({f"npu{index}_tiles_per_s": details["tiles"] * frequency / duration,
                    f"npu{index}_active_tiles_per_s": details["tiles"] * frequency / active_ticks if active_ticks else 0,
                    f"npu{index}_active_us": active_ticks / 10**6,
                    f"npu{index}_cap": int(model["max_in_flight"]),
                    f"npu{index}_ring": int(model["output_ring_tiles"])})
        if len(names) == 2:
            row[f"npu{index}_granted_requests"] = granted
            if run.name.startswith("fixed-"):
                require(granted <= (row["budget_slots"] + 1) // 2,
                        f"{name} exceeded its fixed allocation in {run.name}")
    row["npu_total_dram_GBps"] = sum(row[f"npu{i}_dram_{direction}_MBps"]
                                    for i in range(len(names)) for direction in ("read", "write")) / 1000
    row["npu_regions"] = ";".join(f"0x{base:x}+0x{size:x}" for base, size, _, _ in regions)
    if len(names) == 2:
        require(all_grants == row["budget_grants"] <= row["budget_slots"], f"Shared budget mismatch in {run.name}")

    slices = []
    previous = {}
    start_delta = 0
    for index, (elapsed, block) in enumerate(sorted(blocks.items())):
        report = dict(case=run.name, elapsed_ticks=elapsed)
        for cpu in ("cpu0", "cpu1"):
            insts = integer(block, f"system.{cpu}.commitStats0.numInsts") - integer(previous, f"system.{cpu}.commitStats0.numInsts")
            cycles = integer(block, f"system.{cpu}.numCycles") - integer(previous, f"system.{cpu}.numCycles")
            require(insts > 0 and cycles * info["clock_period_ticks"] == elapsed - start_delta,
                    f"Inactive core in {run.name} at {elapsed}")
            report[f"{cpu}_ipc"] = insts / cycles
        for i, name in enumerate(names):
            key = f"system.{name}.completedTiles"
            tiles = integer(block, key) - integer(previous, key)
            activation = info["npu_start_ticks"][i]
            is_active = activation is not None and activation <= start + start_delta
            require((is_active and (tiles > 0 or not require_tile_progress)) or
                    (not is_active and tiles == 0),
                    f"Unexpected {name} activity in {run.name} at {elapsed}")
            report[f"npu{i}_tiles"] = tiles
            if len(names) == 2:
                key = f"system.{name}.newRequests"
                report[f"npu{i}_granted_requests"] = integer(block, key) - integer(previous, key)
        if len(names) == 2:
            slots = integer(block, "system.dma_budget.slots") - integer(previous, "system.dma_budget.slots")
            grants = integer(block, "system.dma_budget.grants") - integer(previous, "system.dma_budget.grants")
            if info["mode"] != "cpu-only":
                period = int(config["system.dma_budget"]["period_cycles"])
                if info["feedback"]:
                    period = info["feedback"][index]["period_cycles"]
                elif info.get("replay_periods"):
                    period = info["replay_periods"][index]
                expected = (elapsed - start_delta) / (period * info["clock_period_ticks"])
                require(abs(slots - expected) <= 2 and grants <= slots, f"DMA pacing changed in {run.name}")
                report["period_cycles"] = period
            else:
                report["period_cycles"] = None
            report.update(slots=slots, grants=grants)
        slices.append(report)
        previous, start_delta = block, elapsed
    return row, slices


def summarize(batch):
    rows, slices = [], []
    for run in sorted(batch.iterdir()):
        if not (run / "run.json").is_file():
            continue
        if run.name.startswith("functional-"):
            check_functional(run)
        else:
            row, samples = measure(run)
            rows.append(row)
            slices.extend(samples)
    by_name = {row["case"]: row for row in rows}
    for launch in ("sim", "stagger"):
        fixed, earliest = (by_name.get(f"{policy}-{launch}") for policy in ("fixed", "earliest"))
        if fixed and earliest:
            require(fixed["budget_slots"] == earliest["budget_slots"],
                    f"Different fixed DMA budgets for {launch} launch")
    for row in rows:
        base = by_name["swap-base" if row["case"].startswith("swap-") else "base"]
        require((base["roi_start"], base["roi_end"]) == (row["roi_start"], row["roi_end"]),
                f"Different ROI from baseline for {row['case']}")
        for cpu in ("cpu0", "cpu1"):
            row[f"{cpu}_normalized_ipc"] = row[f"{cpu}_ipc"] / base[f"{cpu}_ipc"]
        row["both_ge_90pct"] = min(row[f"cpu{i}_normalized_ipc"] for i in range(2)) >= .9
        if "npu1_tiles_per_s" in row:
            ref = by_name.get("fixed-" + row["case"].split("-")[-1])
            for i in range(2):
                rate = f"npu{i}_tiles_per_s"
                row[f"npu{i}_normalized_throughput"] = row[rate] / ref[rate] if ref else None
    write_csv(batch / "metrics.csv", rows)
    write_csv(batch / "slices.csv", slices)
    print(f"{len(rows)} measured cases and {len(slices)} ROI slices: {batch}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--functional", action="store_true")
    args = parser.parse_args()
    if args.functional:
        check_functional(args.path)
    else:
        summarize(args.path)
