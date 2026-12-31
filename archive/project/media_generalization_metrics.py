"""Audit the locked guard suite, including absolute-count prefix comparisons."""

import argparse
import re
import shlex
from functools import lru_cache
from pathlib import Path

from check_run import l1d_read_sample, read_stats
from media_boundary import SLICE_TICKS, Case as ArchiveCase
from media_boundary import atomic_csv, configuration as archive_configuration, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_generalization import archive_baselines
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, audit, check, integer

CORES = tuple(f"cpu{i}" for i in range(4))
CORE_FIELDS = tuple(f"system.{core}.{field}" for core in CORES for field in
                    ("commitStats0.numInsts", "numCycles", f"dcache.ReadReq.missLatency::{core}.data",
                     f"dcache.ReadReq.misses::{core}.data"))
MEDIA_FIELDS = ("rasterLines", "deliveredLines", "overflowLines", "underflowLines", "newRequests", "issuedBytes",
                "responseBytes", "rejected", "retries")
NPU_FIELDS = ("completedTiles", "readRequests", "writeRequests", "readResponses", "writeResponses", "newRequests",
              "rejected", "retries")
BUDGET_FIELDS = ("slots", "grants", "agedGrants", "npuRoundRobinReassignments", "mediaGuardTriggers",
                 "mediaGuardOverrides", "mediaGuardFromNpu", "mediaGuardOverAging")
COUNTERS = ("simTicks", *CORE_FIELDS, *(f"system.dma_budget.{field}" for field in BUDGET_FIELDS),
            *(f"system.npu{i}.{field}" for i in range(2) for field in NPU_FIELDS),
            *(f"system.stream{i}.{field}" for i in range(2) for field in MEDIA_FIELDS))
MATCH = re.compile(rb"^(" + b"|".join(re.escape(key.encode()) for key in COUNTERS) + rb")\s+(\d+)")
LOST = ("system.stream0.overflowLines", "system.stream1.underflowLines")
TILES = ("system.npu0.completedTiles", "system.npu1.completedTiles")
SHARED = ("workbegin_ticks", "binaries", "roi_start")
BLOCKS = {}


def counter_blocks(path, duration=None):
    data = info(path)
    full = data["roi_end"] - data["roi_start"]
    duration = full if duration is None else duration
    check(0 < duration <= full and duration % SLICE_TICKS == 0, f"Invalid counter duration: {path}")
    requested = duration // SLICE_TICKS
    cached = BLOCKS.get(path, [])
    if len(cached) >= requested:
        return cached[:requested]
    blocks = {}
    with (path / "stats.txt").open("rb") as stream:
        for line in stream:
            if match := MATCH.match(line):
                key, value = match.groups()
                if key == b"simTicks":
                    if int(value) > duration:
                        break
                    counts = {}
                    blocks[int(value)] = counts
                counts[key.decode()] = int(value)
    check(sorted(blocks) == list(range(SLICE_TICKS, duration + 1, SLICE_TICKS)),
          f"Incomplete absolute counters: {path}")
    result = [blocks[tick] for tick in sorted(blocks)]
    BLOCKS[path] = result
    return result


@lru_cache(maxsize=None)
def wait_reference(fps):
    stats = read_stats(archive_baselines(20)[fps] / "stats.txt")
    return [total / count for total, count in (l1d_read_sample(stats, core) for core in CORES)]


def ratio(a, b, core, past_a=None, past_b=None):
    k = f"system.{core}."
    num = k + "commitStats0.numInsts"
    cyc = k + "numCycles"
    past_a = past_a or {}
    past_b = past_b or {}
    delta = (a[num] - integer(past_a, num), a[cyc] - integer(past_a, cyc),
             b[num] - integer(past_b, num), b[cyc] - integer(past_b, cyc))
    check(all(value > 0 for value in delta) and delta[1] == delta[3], f"Invalid paired CPU activity: {core}")
    return (delta[0] / delta[1]) / (delta[2] / delta[3])


def validate_config(entry, path, data, base=None):
    fps, cycles, count = (int(entry[key]) for key in ("fps", "cycles", "slices"))
    policy = entry["policy"]
    mode = {"rt": "rt", "slack4": "slack", "slack6": "slack", "guard1024": "slack", "cpu-only": ""}[policy]
    cfg = configuration(path)
    if policy != "slack6":
        archive_configuration(path, ArchiveCase(fps, cycles, mode, count))
    guard = cfg["system.dma_budget"].getint("media_guard_tail", fallback=0)
    check(guard == (1_024_000 if policy == "guard1024" else 0), f"Changed locked guard parameter: {path}")
    if base is not None:
        b = info(base)
        check(all(data[key] == b[key] for key in (*SHARED, "roi_end", "cpu_count", "npu_count", "memory_channels")) and
              data["stream_types"] == b["stream_types"] == ["isp", "display"], f"Unpaired CPU-only run: {path}")
        ref = configuration(base)
        for section in ("system.l2cache", "system.mem_ctrl", "system.mem_ctrl.dram", "system.clk_domain"):
            check(dict(cfg[section]) == dict(ref[section]), f"Changed {section} against CPU-only: {path}")
        for i in range(2):
            stream = f"system.stream{i}"
            drop = {"trace_losses", "trace_count", "trace_first"}
            check({k: v for k, v in cfg[stream].items() if k not in drop} ==
                  {k: v for k, v in ref[stream].items() if k not in drop}, f"Changed media timing or geometry: {path}")
            npu = cfg[f"system.npu{i}"]
            check([npu.getint(k) for k in ("compute_cycles", "max_in_flight", "output_ring_tiles", "reserved_pages",
                                          "delay_x1_cycles")] == [cycles, 8, 64, 17, 0], f"Changed NPU settings: {path}")
        cmd = shlex.split((path / "command.txt").read_text())
        check(data["dma_policy"] == mode and not data["replay_periods"] and data["budget_period"] == 24 and
              len(data["feedback"]) == count and all(t == data["workbegin"] for t in data["npu_start_ticks"]) and
              cmd[cmd.index("--feedback-baseline") + 1] == str(archive_baselines(20)[fps] / "stats.txt") and
              cmd[cmd.index("--feedback-max-period") + 1] == "96", f"Changed CPU feedback setup: {path}")
        if policy == "slack6":
            gate = cfg["system.dma_budget"]
            check(gate.getint("service") == 6_000_000 and gate.getint("age_slots") == 32 and gate.getboolean("dynamic") and
                  not any(gate.getboolean(flag) for flag in ("real_time", "npu_round_robin", "borrow")),
                  f"Changed 6 μs control: {path}")
    return cfg


def intervals(entry, path, data, blocks, denominator):
    periods = [log["period_cycles"] for log in data["feedback"]]
    expected = list(opportunities(periods, data))
    refs = wait_reference(int(entry["fps"]))
    result = []
    previous, prev_base = {}, {}
    waiting = [(0, 0)] * 4
    period = 24
    for seq, (a, b, control, slot) in enumerate(zip(blocks, denominator, data["feedback"], expected, strict=True), 1):
        current = [l1d_read_sample(a, core) for core in CORES]
        waits = [(n[0] - p[0]) / (n[1] - p[1]) / ref for n, p, ref in zip(current, waiting, refs, strict=True)]
        maximum = max(waits)
        after = min(96, period + 4) if maximum > 1.12 else max(8, period - 4) if maximum < 1.05 else period
        issued = integer(a, "system.dma_budget.slots") - integer(previous, "system.dma_budget.slots")
        granted = integer(a, "system.dma_budget.grants") - integer(previous, "system.dma_budget.grants")
        check(waits == control["core_wait_ratios"] and period == control["period_cycles"] and after == control["next_period_cycles"]
              and control["tick"] == data["roi_start"] + a["simTicks"] and issued == slot["expected_slots"] and
              0 <= granted <= issued, f"Absolute feedback or counted slots differ: {path}, slice {seq}")
        counts = {key.removeprefix("system."): integer(a, key) - integer(previous, key) for key in COUNTERS[1:]}
        check(all(value >= 0 for value in counts.values()), f"Decreasing count: {path}, slice {seq}")
        triggers, overrides, from_npu, aging = (counts[f"dma_budget.mediaGuard{suffix}"] for suffix in
                                                ("Triggers", "Overrides", "FromNpu", "OverAging"))
        check(0 <= from_npu <= overrides <= triggers <= granted and 0 <= aging <= overrides and
              (entry["policy"] == "guard1024" or triggers == 0), f"Invalid guard counters: {path}, slice {seq}")
        result.append(dict(slice=seq, elapsed_us=seq * 100, period_cycles=period, next_period_cycles=after,
                           max_wait_ratio=maximum, slots=issued, grants=granted, **counts,
                           **{f"{core}_ratio": ratio(a, b, core, previous, prev_base) for core in CORES}))
        period, waiting, previous, prev_base = after, current, a, b
    return result, periods


def pair_losses(entry, path, cfg, data, slices, periods):
    losses = miss_rows(path, entry["case"], cfg, data, slices, periods)
    if losses and entry["origin"] == "new":
        atomic_csv(path / "raster_losses.csv", losses)
    before = {s: next((row for row in losses if row["source"] == s), None) for s in ("isp", "display")}
    return losses, before


def frame_coverage(data, source):
    start, end = [data[f"stream_{key}"][source][SNAP.index("raster")] for key in ("start", "end")]
    height = 1080
    return end - start, end // height - start // height, max(0, end // height - (start + height - 1) // height)


def measured(entry, run, base):
    data = info(run)
    cfg = validate_config(entry, run, data, base)
    new = entry["origin"] == "new"
    if new and not (run / "summary.csv").is_file():
        audit(run, base)
    check(csv_rows(run / "dma_regions.csv") == csv_rows(base / "dma_regions.csv"), f"DMA regions differ: {run}")
    raw, denom = counter_blocks(run), counter_blocks(base)
    slices, periods = intervals(entry, run, data, raw, denom)
    if new:
        atomic_csv(run / "verified_intervals.csv", slices)
    losses, first = pair_losses(entry, run, cfg, data, slices, periods)
    counts, num = raw[-1], len(raw)
    gap = [float(row["longest_no_progress_us"]) for row in csv_rows(run / "npu.csv")]
    ipc = [ratio(counts, denom[-1], core) for core in CORES]
    stored = {row["core"]: float(row["normalized_ipc"]) for row in csv_rows(run / "cpu.csv")}
    check(stored == dict(zip(CORES, ipc, strict=True)), f"The stored normalization differs from absolute counters: {run}")
    minimum = min(ipc)
    worst_sample = min(row[f"{core}_ratio"] for row in slices for core in CORES)
    lost = [integer(counts, key) for key in LOST]
    tiles = [integer(counts, key) for key in TILES]
    passes = int(minimum >= 0.9 and not any(lost))
    summary = dict(case=entry["case"], fps=entry["fps"], cycles=entry["cycles"], policy=entry["policy"],
                   window_us=entry["window_us"], min_ipc=minimum, worst_slice_ipc=worst_sample, npu0_tiles=tiles[0],
                   npu1_tiles=tiles[1], tiles_s=sum(tiles) * 1e6 / (num * 100), isp_lost_lines=lost[0],
                   display_lost_lines=lost[1], guard_overrides=integer(counts, "system.dma_budget.mediaGuardOverrides"),
                   guard_over_aging=integer(counts, "system.dma_budget.mediaGuardOverAging"), max_gap0_us=gap[0],
                   max_gap1_us=gap[1], passes=passes, origin=entry["origin"])
    extra = None
    if num == 340:
        boundary = raw[169]
        extra = dict(case=entry["case"], fps=entry["fps"], policy=entry["policy"],
                     slots=integer(counts, "system.dma_budget.slots"), grants=integer(counts, "system.dma_budget.grants"),
                     guard_triggers=integer(counts, "system.dma_budget.mediaGuardTriggers"),
                     guard_from_npu=integer(counts, "system.dma_budget.mediaGuardFromNpu"),
                     max_gap0_us=gap[0], max_gap1_us=gap[1], **{f"{core}_ratio": ipc[i] for i, core in enumerate(CORES)})
        for half, end, start, pre, post in (("pre17", boundary, {}, denom[169], {}),
                                           ("post17", counts, boundary, denom[-1], denom[169])):
            for key, label in zip((*LOST, *TILES, "system.dma_budget.slots", "system.dma_budget.mediaGuardTriggers",
                                   "system.dma_budget.mediaGuardOverrides", "system.dma_budget.mediaGuardOverAging"),
                                  ("isp_loss", "display_loss", "npu0", "npu1", "slots", "guard_triggers", "guard_overrides",
                                   "guard_over_aging"), strict=True):
                extra[f"{half}_{label}"] = integer(end, key) - integer(start, key)
            half_ratio = {f"{half}_{core}_ratio": ratio(end, pre, core, start, post) for core in CORES}
            extra.update(half_ratio)
            segment = slices[:170] if half == "pre17" else slices[170:]
            extra[f"{half}_min_ipc"] = min(half_ratio.values())
            extra[f"{half}_worst_slice_ipc"] = min(line[f"{core}_ratio"] for line in segment for core in CORES)
        for i, s in enumerate(("isp", "display")):
            lines, ends, whole = frame_coverage(data, i)
            check(lines >= 2160 and ends >= 2, f"Fewer than two frame-equivalents: {run}")
            phase = first[s]
            later = next((row for row in losses if row["source"] == s and row["interval"] > 170), None)
            extra.update({f"{s}_raster_lines": lines, f"{s}_frame_ends": ends, f"{s}_whole_frames": whole,
                          f"{s}_first_loss_us": phase["roi_elapsed_us"] if phase else "",
                          f"{s}_first_loss_period": phase["issue_period_cycles"] if phase else "",
                          f"{s}_first_loss_granted_bytes": phase["granted_bytes"] if phase else "",
                          f"{s}_first_loss_received_bytes": phase["received_bytes"] if phase else "",
                          f"{s}_post17_first_loss_us": later["roi_elapsed_us"] if later else "",
                          f"{s}_post17_first_loss_period": later["issue_period_cycles"] if later else ""})
    return summary, extra


def compare_prefix(short, long, label):
    a_path, b_path = (Path(entry["run"]) for entry in (short, long))
    a, b = (info(path) for path in (a_path, b_path))
    different = next((field for field in (*SHARED, "workbegin", "stream_start", "npu_start_ticks")
                      if a[field] != b[field]), "")
    index = 0
    lhs = counter_blocks(a_path)
    rhs = counter_blocks(b_path, lhs[-1]["simTicks"])
    if not different:
        for index, (m, n) in enumerate(zip(lhs, rhs), 1):
            different = next((key for key in COUNTERS if integer(m, key) != integer(n, key)), "")
            if not different and a["feedback"]:
                different = "feedback" if a["feedback"][index-1] != b["feedback"][index-1] else ""
            if different:
                break
    return dict(comparison=label, short=short["case"], long=long["case"], intervals=len(lhs), fields=len(COUNTERS),
                match=int(not different), first_different_slice=index if different else "", first_field=different)


def prefixes(entries):
    done = [row for row in entries if row["status"] == "complete"]
    paired = {(row["fps"], row["slices"]): row for row in done if row["stage"] == "baseline"}
    screen = {(r["fps"], r["cycles"], r["policy"]): r for r in done if r["stage"] == "screen"}
    long = {(r["fps"], r["cycles"], r["policy"]): r for r in done if r["stage"] == "long" and r["slices"] == "170"}
    comparisons = []
    for row in done:
        key = (row["fps"], row["cycles"], row["policy"])
        if row["stage"] == "long" and key in screen:
            comparisons.append(compare_prefix(screen[key], row, "2ms_to_long"))
        elif row["stage"] == "multi" and key in long:
            comparisons.append(compare_prefix(long[key], row, "17ms_to_34ms"))
        elif row["stage"] == "baseline" and row["slices"] != "20":
            intermediate = "170" if row["slices"] == "340" else "20"
            ref = paired.get((row["fps"], intermediate))
            if ref:
                comparisons.append(compare_prefix(ref, row, "cpu_only"))
    return comparisons


def report(batch, stage, partial=False):
    entries = csv_rows(batch / "manifest.csv")
    selected = [row for row in entries if row["stage"] == stage]
    paired = {(row["fps"], row["slices"]): row for row in entries if row["stage"] == "baseline"}
    results, details, pairing = [], [], []
    for row in selected:
        base = paired[row["fps"], row["slices"]]
        if row["status"] != "complete" or base["status"] != "complete":
            check(partial, f"Pending run or denominator: {row['case']}")
            continue
        path, denom = Path(row["run"]), Path(base["run"])
        check(successful(path) and successful(denom), f"Bad simulator exit: {path}")
        validate_config(base, denom, info(denom))
        if base["origin"] == "new" and not (denom / "summary.csv").is_file():
            audit(denom, None)
        data, extra = measured(row, path, denom)
        results.append(data)
        pairing.append(dict(case=row["case"], run=str(path), ipc_cpu_only=str(denom),
                            feedback_cpu_only=str(archive_baselines(20)[int(row["fps"])]), origin=row["origin"]))
        if extra:
            details.append(extra)
        print(f"{row['case']}: {data['min_ipc']:.6f}, {data['isp_lost_lines']}/{data['display_lost_lines']} loss, "
              f"{'pass' if data['passes'] else 'fail'}", flush=True)
    suffix = ".partial" if partial else ""
    atomic_csv(batch / f"{stage}{suffix}.csv", results)
    atomic_csv(batch / f"{stage}_pairing{suffix}.csv", pairing)
    if details:
        atomic_csv(batch / f"multi_detail{suffix}.csv", details)
    audit_results = prefixes(entries)
    if audit_results:
        atomic_csv(batch / "prefix_audit.csv", audit_results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("stage", choices=("screen", "long", "multi"))
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    report(args.batch.resolve(), args.stage, args.partial)
