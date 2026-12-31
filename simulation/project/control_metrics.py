import argparse
import configparser
import json
from pathlib import Path

from check_run import read_stat_blocks, require
from diagnose import CTRL, write_csv
from multicore_metrics import integer, measure

WAIT_CLASSES = ("compute", "inputWait", "outputWait", "bothWait", "drain")


def phase_measurement(run, baseline, baseline_slices):
    row, samples = measure(run, require_tile_progress=False)
    info = json.loads((run / "run.json").read_text())
    config = configparser.ConfigParser(interpolation=None)
    config.read(run / "config.ini")
    start, end = info["roi_start"], info["roi_end"]
    require((start, end) == (baseline["roi_start"], baseline["roi_end"]),
            f"Different baseline ROI in {run.name}")
    budget = config["system.dma_budget"]
    row.update(initial_period=int(budget["period_cycles"]),
               policy="earliest" if budget.getboolean("earliest_use") else
               ("rr" if budget.getboolean("borrow", fallback=False) else "fixed"),
               feedback=bool(info.get("feedback")),
               npu0_compute_cycles=int(config["system.npu0"]["compute_cycles"]),
               npu1_compute_cycles=int(config["system.npu1"]["compute_cycles"]))
    for i in range(2):
        core = f"cpu{i}"
        row[f"{core}_normalized_ipc"] = row[f"{core}_ipc"] / baseline[f"{core}_ipc"]
        if row["policy"] == "fixed":
            require(row[f"npu{i}_granted_requests"] <= (row["budget_slots"] + 1) // 2,
                    f"NPU{i} exceeded its assigned half in {run.name}")
    row["both_ge_90pct"] = min(row[f"cpu{i}_normalized_ipc"] for i in range(2)) >= .9

    blocks = {int(block["simTicks"]): block for block in read_stat_blocks(run / "stats.txt")}
    previous = {}
    last = 0
    for sample, base_sample in zip(samples, baseline_slices):
        elapsed = sample["elapsed_ticks"]
        block = blocks[elapsed]
        sample["duration_ticks"] = elapsed - last
        used_grants = sum(sample[f"npu{i}_granted_requests"] for i in range(2))
        require(used_grants == sample["grants"], f"Per-source slot mismatch in {run.name}")
        for i in range(2):
            core = f"cpu{i}"
            sample[f"{core}_normalized_ipc"] = sample[f"{core}_ipc"] / base_sample[f"{core}_ipc"]
            start_tick = info["npu_start_ticks"][i]
            active_ticks = max(0, start + elapsed - max(start + last, start_tick)) if start_tick is not None else 0
            sample[f"npu{i}_active_ticks"] = active_ticks
            waits = {}
            for kind in WAIT_CLASSES:
                key = f"system.npu{i}.{kind}Ticks"
                waits[kind] = integer(block, key) - integer(previous, key)
                sample[f"npu{i}_{kind}_ticks"] = waits[kind] if info.get("wait_stats") else None
            if info.get("wait_stats"):
                require(sum(waits.values()) == active_ticks,
                        f"NPU{i} state time differs from its active interval in {run.name}")
            for kind in ("Read", "Write"):
                key = f"{CTRL}requestor{kind}Bytes::npu{i}"
                sample[f"npu{i}_dram_{kind.lower()}_bytes"] = integer(block, key) - integer(previous, key)
        previous, last = block, elapsed

    both = [s for s in samples if all(s[f"npu{i}_active_ticks"] == s["duration_ticks"] for i in range(2))]
    lead = [s for s in samples if s[f"npu0_active_ticks"] and not s[f"npu1_active_ticks"]]
    segments = [summarize_segment(run.name, "whole", samples, baseline_slices)]
    if both:
        segments.append(summarize_segment(run.name, "both-active", both, baseline_slices))
    if lead and both:
        segments.append(summarize_segment(run.name, "first-only", lead, baseline_slices))
    return row, samples, segments


def summarize_segment(case, label, samples, baseline_slices):
    duration = sum(s["duration_ticks"] for s in samples)
    matches = {s["elapsed_ticks"] for s in samples}
    segment = {"case": case, "segment": label, "duration_us": duration / 10**6,
               "slots": sum(s["slots"] for s in samples), "grants": sum(s["grants"] for s in samples)}
    for i in range(2):
        cpu = f"cpu{i}"
        npu = f"npu{i}"
        ipc_sum = sum(s[f"{cpu}_ipc"] for s in samples)
        base = sum(s[f"{cpu}_ipc"] for s in baseline_slices if s["elapsed_ticks"] in matches)
        active = sum(s[f"{npu}_active_ticks"] for s in samples)
        tiles = sum(s[f"{npu}_tiles"] for s in samples)
        segment.update({f"{cpu}_normalized_ipc": ipc_sum / base,
                        f"{npu}_active_us": active / 10**6,
                        f"{npu}_tiles": tiles, f"{npu}_tiles_per_second": tiles * 10**12 / duration,
                        f"{npu}_active_tiles_per_second": tiles * 10**12 / active if active else 0,
                        f"{npu}_grants": sum(s[f"{npu}_granted_requests"] for s in samples)})
        for kind in WAIT_CLASSES:
            values = [s[f"{npu}_{kind}_ticks"] for s in samples]
            segment[f"{npu}_{kind}_us"] = None if values[0] is None else sum(values) / 10**6
        for kind in ("read", "write"):
            byte_count = sum(s[f"{npu}_dram_{kind}_bytes"] for s in samples)
            segment[f"{npu}_dram_{kind}_GBps"] = byte_count * 1000 / duration
    return segment


def analyze(batch):
    base_path = Path((batch / "baseline.txt").read_text().strip())
    baseline, slices_base = measure(base_path)
    rows, slices, segments = [], [], []
    for run in sorted(batch.iterdir()):
        status = run / "status.txt"
        if status.is_file() and status.read_text().strip() == "exit_code=0":
            row, samples, groups = phase_measurement(run, baseline, slices_base)
            rows.append(row)
            slices.extend(samples)
            segments.extend(groups)
    require(rows, f"No completed cases in {batch}")
    fixed_slots = {}
    for row in rows:
        if not row["feedback"]:
            initial = row["initial_period"]
            require(row["budget_slots"] == fixed_slots.setdefault(initial, row["budget_slots"]),
                    f"Different total budgets at the fixed period {initial}")
    by_case = {row["case"]: row for row in rows}
    for row in rows:
        for index in range(2):
            combo, _, policy = row["case"].rpartition("-")
            solo = by_case.get(f"{combo}-solo{index}") if policy in ("earliest", "rr") else None
            name = f"npu{index}_tiles_per_s"
            row[f"npu{index}_normalized_solo"] = row[name] / solo[name] if solo else None
    write_csv(batch / "metrics.csv", rows)
    write_csv(batch / "slices.csv", slices)
    write_csv(batch / "segments.csv", segments)
    if batch.name.startswith("controls-scan."):
        feasible = sorted(row["initial_period"] for row in rows if row["both_ge_90pct"])
        (batch / "scan_choice.json").write_text(json.dumps({
            "passing_presets": feasible,
            "fastest_passing_tested": feasible[0] if feasible else None}, indent=2) + "\n")
    print(f"{len(rows)} completed runs, {len(slices)} slices and {len(segments)} measured segments")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    analyze(parser.parse_args().batch)
