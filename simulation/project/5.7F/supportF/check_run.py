import argparse
import json
import re
from pathlib import Path

from matrices import verify_outputs

EVENT = re.compile(r"^NPU_EVENT (\w+) tile=(\d+) tick=(\d+)$", re.MULTILINE)


def read_stat_blocks(path, offset=0):
    with path.open("rb") as stats:
        stats.seek(offset)
        contents = stats.read().decode("utf-8")
    for block in contents.split("Begin Simulation Statistics")[1:]:
        if "End Simulation Statistics" in block:
            yield dict(re.findall(r"^([\w.:]+)\s+([-+.\w]+)", block, re.MULTILINE))


def read_stats(path, offset=0):
    return list(read_stat_blocks(path, offset))[-1]


def l1d_read_sample(stats, core):
    cache = f"system.{core}.dcache.ReadReq"
    return (int(stats[f"{cache}.missLatency::{core}.data"]),
            int(stats[f"{cache}.misses::{core}.data"]))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_run(run, case):
    info = json.loads((run / "run.json").read_text())
    stats = read_stats(run / "stats.txt")

    def npu_counter(name):
        return int(stats[f"system.npu.{name}"])

    result = {"case": case, **info}
    for name in ("readRequests", "writeRequests", "readResponses", "writeResponses",
                 "rejected", "retries", "completedTiles"):
        result[name] = npu_counter(name)

    if info["mode"] == "functional":
        matrix_count = verify_outputs(run / "matrices.in.bin", run / "matrices.out.bin")
        events = {
            (name, int(tile)): int(tick)
            for name, tile, tick in EVENT.findall((run / "simulation.log").read_text())
        }
        for kind, expected in (("readRequests", 12), ("readResponses", 12),
                               ("writeRequests", 32), ("writeResponses", 32),
                               ("completedTiles", 2)):
            require(result[kind] == expected, f"{kind} = {result[kind]}, expected {expected}")
        require(result["rejected"] == result["retries"], "Unresolved DMA request retries")
        period = info["clock_period_ticks"]
        for tile in range(2):
            require(events["input_ready", tile] <= events["compute_start", tile] <
                    events["compute_done", tile] <= events["write_done", tile],
                    f"Invalid timing event order for tile {tile}")
        done = events["compute_done", 0]
        ready = events["input_ready", 1]
        start = events["compute_start", 1]
        gate = max(done, ready)
        expected_start = ((gate + period - 1) // period) * period
        require(start == expected_start, f"X1 started at {start}, expected {expected_start}")
        require((ready <= done) if case == "functional-normal" else (ready > done),
                f"Unexpected X1 readiness order in {case}")
        result.update(checked_int32_elements=matrix_count, y0_done_tick=done,
                      x1_ready_tick=ready, y1_start_tick=start,
                      y1_expected_start_tick=expected_start,
                      compute_idle_ticks=start - done)
    else:
        elapsed = info["roi_end"] - info["roi_start"]
        cycles = int(stats["system.cpu.numCycles"])
        instructions = int(stats["simInsts"])
        require(elapsed == int(stats["simTicks"]), "Stats differ from the fixed ROI")
        require(abs(cycles * info["clock_period_ticks"] - elapsed) <= info["clock_period_ticks"],
                "CPU cycle count differs from the fixed ROI")
        require(instructions > 0 and cycles > 0, "CPU did not execute in the ROI")
        if info["mode"] == "cpu-only":
            require(not result["completedTiles"] and not result["readRequests"] and
                    not result["writeRequests"], "Unexpected DMA in the CPU-only control")
        else:
            require(result["completedTiles"] >= 2, "Too few NPU tiles in the ROI")
        result.update(cpu_instructions=instructions, cpu_cycles=cycles,
                      cpu_ipc=instructions / cycles,
                      npu_tiles_per_second=result["completedTiles"] * info["ticks_per_second"] / elapsed)
    (run / "checks.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("case")
    args = parser.parse_args()
    check_run(args.run, args.case)
