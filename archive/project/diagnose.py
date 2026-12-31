import argparse
import configparser
import csv
import json
from pathlib import Path

from check_run import read_stat_blocks, require

CTRL = "system.mem_ctrl."
L1D_READ = "system.cpu.dcache.ReadReq.avgMissLatency::cpu.data"


def queue_histogram(stats, queue):
    prefix = f"{CTRL}{queue}QLenPdf::"
    counts = [(int(key.removeprefix(prefix)), int(value))
              for key, value in stats.items()
              if key.startswith(prefix) and key.removeprefix(prefix).isdigit()]
    count = sum(size for _, size in counts)
    if not count:
        return None, None, 0
    cumulative = 0
    for depth, size in sorted(counts):
        cumulative += size
        if 100 * cumulative >= 95 * count:
            return sum(depth * size for depth, size in counts) / count, depth, count


def measure(run, checked):
    blocks = list(read_stat_blocks(run / "stats.txt"))
    config = configparser.ConfigParser(interpolation=None)
    config.read(run / "config.ini")
    model = config["system.npu"]
    tail = blocks[-1]
    ticks = checked["roi_end"] - checked["roi_start"]
    stats_seconds = ticks / checked["ticks_per_second"]
    mb_per_byte = 1 / (stats_seconds * 1_000_000)
    ns_per_tick = 10**9 / checked["ticks_per_second"]
    line = int(config["system"]["cache_line_size"])
    read_mean, read_p95, read_samples = queue_histogram(tail, "rd")
    write_mean, write_p95, write_samples = queue_histogram(tail, "wr")
    case = checked["case"]

    results = dict(
        case=case, run=run.name, roi_start=checked["roi_start"], roi_end=checked["roi_end"],
        compute_cycles=int(model["compute_cycles"]), ring_tiles=int(model["output_ring_tiles"]),
        max_in_flight=int(model["max_in_flight"]), cpu_ipc=checked["cpu_ipc"],
        cpu_instructions=checked["cpu_instructions"], tiles=checked["completedTiles"],
        tiles_per_second=checked["npu_tiles_per_second"],
        dma_read_MBps=checked["readRequests"] * line * mb_per_byte,
        dma_write_MBps=checked["writeRequests"] * line * mb_per_byte,
        npu_dram_read_MBps=int(tail.get(f"{CTRL}requestorReadBytes::npu", 0)) * mb_per_byte,
        npu_dram_write_MBps=int(tail.get(f"{CTRL}requestorWriteBytes::npu", 0)) * mb_per_byte,
        cpu_writeback_dram_MBps=int(tail.get(f"{CTRL}requestorWriteBytes::writebacks", 0)) * mb_per_byte,
        total_dram_read_MBps=int(tail[f"{CTRL}dram.dramBytesRead"]) * mb_per_byte,
        total_dram_write_MBps=int(tail[f"{CTRL}dram.dramBytesWritten"]) * mb_per_byte,
        ctrl_cpu_read_ns=float(tail[f"{CTRL}requestorReadAvgLat::cpu.data"]) * ns_per_tick,
        l1d_cpu_read_miss_ns=float(tail[L1D_READ]) * ns_per_tick,
        read_queue_mean=read_mean, read_queue_p95=read_p95, read_queue_samples=read_samples,
        write_queue_mean=write_mean, write_queue_p95=write_p95, write_queue_samples=write_samples,
        ctrl_write_bursts=int(tail[f"{CTRL}writeBursts"]),
        ctrl_merged_write_bursts=int(tail[f"{CTRL}mergedWrBursts"]),
        dram_write_bursts=int(tail[f"{CTRL}dram.writeBursts"]),
        reads_forwarded_by_write_queue=int(tail[f"{CTRL}servicedByWrQ"]),
        ctrl_read_retries=int(tail[f"{CTRL}numRdRetry"]),
        ctrl_write_retries=int(tail[f"{CTRL}numWrRetry"]),
    )
    slices = []
    previous = dict.fromkeys(("simTicks", "simInsts", "system.cpu.numCycles",
                              "system.npu.completedTiles"), 0)
    for block in blocks:
        counters = {key: int(block[key]) for key in previous}
        delta = {key: value - previous[key] for key, value in counters.items()}
        previous = counters
        if delta["simTicks"] == 0:
            continue
        require(delta["system.cpu.numCycles"] > 0 and delta["simInsts"] > 0,
                f"CPU inactive in {case} slice ending at {counters['simTicks']}")
        if checked["mode"] == "performance":
            require(delta["system.npu.completedTiles"] > 0,
                    f"NPU inactive in {case} slice ending at {counters['simTicks']}")
        slices.append(dict(case=case, run=run.name, roi_elapsed_ticks=counters["simTicks"],
                           cpu_ipc=delta["simInsts"] / delta["system.cpu.numCycles"],
                           completed_tiles=delta["system.npu.completedTiles"]))
    require([sample["roi_elapsed_ticks"] for sample in slices] ==
            [ticks * index // 5 for index in range(1, 6)], f"Unexpected ROI slices in {case}")
    return results, slices


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        table = csv.DictWriter(file, fieldnames=rows[0].keys())
        table.writeheader()
        table.writerows(rows)


def summarize(batch):
    rows, slices = [], []
    for checks in sorted(batch.glob("*/checks.json")):
        checked = json.loads(checks.read_text())
        row, samples = measure(checks.parent, checked)
        rows.append(row)
        slices.extend(samples)
    baselines = {row["case"].split("-")[0]: row for row in rows if row["case"].endswith("-base")}
    for row in rows:
        base = baselines[row["case"].split("-")[0]]
        require((row["roi_start"], row["roi_end"]) == (base["roi_start"], base["roi_end"]),
                f"{row['case']} and its baseline have different measurement windows")
        row["cpu_normalized_ipc"] = row["cpu_ipc"] / base["cpu_ipc"]
    write_csv(batch / "metrics.csv", rows)
    write_csv(batch / "slices.csv", slices)
    print(f"Summarized {len(rows)} runs and {len(slices)} active slices in {batch}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    summarize(parser.parse_args().batch)
