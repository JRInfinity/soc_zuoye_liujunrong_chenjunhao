"""Audit crossover replay, export source timing, and measure one-interval pulses."""

import argparse
import re
from collections import defaultdict
from configparser import ConfigParser
from pathlib import Path

from media_boundary import atomic_csv, csv_rows, successful
from media_crossover import INTERVALS, LOSS_FIELDS, ORIGINAL, create_plan, first_loss, info, replays
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, audit, check

SOURCE_EVENTS = re.compile(rb"^(simTicks|system\.stream[01]\.(?:newRequests|issuedBytes|responseBytes))\s+(\d+)")


def configuration(path):
    cfg = ConfigParser(interpolation=None)
    cfg.read(path / "config.ini", encoding="utf-8")
    return cfg


def verify_configuration(run, replay, plan):
    measured, reference = info(run), info(replay.paired_run)
    keys = ("mode", "cpu_count", "npu_count", "memory_channels", "binaries", "workbegin_ticks",
            "roi_start", "roi_end", "roi_slices", "clock_period_ticks", "budget_period",
            "npu_start_ticks", "stream_types", "dma_policy", "stream_start")
    check(all(measured[k] == reference[k] for k in keys), f"Changed actual-rate configuration or warmup state: {run}")
    check(measured["budget_period"] == 24 and not measured["feedback"] and
          measured["replay_periods"] == [row["period_cycles"] for row in plan],
          f"Wrong executed schedule or feedback mode: {run}")
    current_cfg, reference_cfg = configuration(run), configuration(replay.paired_run)
    exceptions = {
        "system.dma_budget": {"media_guard_tail"},
        "system.stream0": {"trace_first", "trace_count", "trace_losses"},
        "system.stream1": {"trace_first", "trace_count", "trace_losses"},
        "system.npu0": {"input_file"}, "system.npu1": {"input_file"},
    }
    for section in ("system.clk_domain", "system.l2cache", "system.membus", "system.mem_ctrl",
                    "system.mem_ctrl.dram", *exceptions):
        ignore = exceptions.get(section, set())
        check({k: v for k, v in current_cfg[section].items() if k not in ignore} ==
              {k: v for k, v in reference_cfg[section].items() if k not in ignore},
              f"Unexpected configuration difference in {section}: {run}")
    check(all(cfg["system.dma_budget"].getint("media_guard_tail", fallback=0) == 0
              for cfg in (current_cfg, reference_cfg)), f"The media guard must be disabled: {run}")
    for section in ("system.npu0", "system.npu1"):
        check(Path(current_cfg[section]["input_file"]).read_bytes() ==
              Path(reference_cfg[section]["input_file"]).read_bytes(), f"NPU inputs changed: {run}")
    return measured, current_cfg


def source_counters(run):
    cumulative = {}
    with (run / "stats.txt").open("rb") as raw:
        for line in raw:
            match = SOURCE_EVENTS.match(line)
            if not match:
                continue
            name, value = match.groups()
            if name == b"simTicks":
                values = {}
                cumulative[int(value)] = values
            else:
                values[name.decode()] = int(value)
    return cumulative


def intervals(run, measured, baseline, plan):
    counters = source_counters(run)
    rows = csv_rows(run / "slices.csv")
    cpu_ref = csv_rows(baseline / "slices.csv")
    check(len(rows) == len(cpu_ref) == len(plan) == INTERVALS, f"Incomplete slice history: {run}")
    previous = {}
    backlog = measured["stream_start"][0][SNAP.index("queued")]
    for row, base, target in zip(rows, cpu_ref, plan):
        index = int(row["slice"])
        check(index == target["slice"] and row["elapsed_us"] == base["elapsed_us"] and
              int(row["slots"]) == target["expected_slots"] and int(row["grants"]) <= int(row["slots"]),
              f"Interval windows, opportunities or grants differ: {run}, slice {index}")
        row.update(period_cycles=target["period_cycles"], expected_slots=target["expected_slots"],
                   isp_begin_pending=backlog)
        backlog += int(row["stream0.rasterLines"]) - int(row[LOSS_FIELDS[0]]) - int(row["stream0.deliveredLines"])
        row["isp_end_pending"] = backlog
        current = counters[target["end_tick"] - measured["roi_start"]]
        for i in range(4):
            key = f"cpu{i}_ipc"
            row[f"cpu{i}_normalized_ipc"] = float(row[key]) / float(base[key])
        for source, label in enumerate(("isp", "display")):
            for stat, field in (("newRequests", "grants"), ("issuedBytes", "accepted_bytes"),
                                ("responseBytes", "responded_bytes")):
                name = f"system.stream{source}.{stat}"
                row[f"{label}_{field}"] = current[name] - previous.get(name, 0)
        previous = current
    return rows


def first_range(rows, field):
    index = first_loss(rows, (field,))
    return f"{(index-1)*100}–{index*100}" if index else ""


def inspect(root, replay, baselines):
    run = root / replay.name
    check(successful(run), f"Simulation did not finish: {run}")
    plan = create_plan(replay)
    check(plan == [{key: int(value) for key, value in row.items()}
                   for row in csv_rows(root / "plans" / (replay.name + ".csv"))], f"Saved plan changed: {run}")
    measured, cfg = verify_configuration(run, replay, plan)
    base = baselines[replay.actual_fps]
    summary = audit(run, base)
    check(csv_rows(run / "dma_regions.csv") == csv_rows(replay.paired_run / "dma_regions.csv") ==
          csv_rows(base / "dma_regions.csv"), f"Changed allocation or DMA IDs: {run}")
    rows = intervals(run, measured, base, plan)
    losses = miss_rows(run, replay.name, cfg, measured, rows, measured["replay_periods"])
    check(all(sum(int(row[key]) for row in rows) == int(summary[key]) for key in ("slots", "grants")),
          f"Interval and ROI DMA totals differ: {run}")
    streams = csv_rows(run / "streams.csv")
    for i, stream in enumerate(streams):
        name = stream["kind"]
        for field in ("granted", "accepted_bytes", "responded_bytes"):
            suffix = "grants" if field == "granted" else field
            check(sum(row[f"{name}_{suffix}"] for row in rows) == int(stream[field]),
                  f"Per-source totals differ: {run} {name} {field}")
        check(int(stream["overflow"]) + int(stream["underflow"]) ==
              sum(int(row[LOSS_FIELDS[i]]) for row in rows), f"Media totals differ: {run} {name}")
    atomic_csv(run / "crossover_intervals.csv", rows)
    progress = csv_rows(run / "npu.csv")
    display_bytes = int(streams[1]["bytes_per_line"])
    display_waiting_for_response = sum(
        loss["source"] == "display" and int(loss["granted_bytes"]) == display_bytes for loss in losses
    )
    result = dict(case=replay.name, actual_fps=replay.actual_fps, track_fps=replay.track_fps,
                  policy=replay.policy, changed_slice=replay.changed_slice, baseline=str(base),
                  min_ipc=summary["min_ipc"], worst_core=summary["worst_core"],
                  worst_100us_ipc=min(row[f"cpu{i}_normalized_ipc"] for row in rows for i in range(4)),
                  npu0_tiles=int(progress[0]["tiles"]), npu1_tiles=int(progress[1]["tiles"]),
                  combined_tiles_s=sum(float(row["tiles_per_second"]) for row in progress),
                  isp_due=int(streams[0]["raster_lines"]), display_due=int(streams[1]["raster_lines"]),
                  isp_delivered=int(streams[0]["delivered_lines"]), display_delivered=int(streams[1]["delivered_lines"]),
                  isp_losses=summary["overflow"], display_losses=summary["underflow"],
                  display_all_granted_at_miss=display_waiting_for_response,
                  isp_first_loss_us=first_range(rows, LOSS_FIELDS[0]),
                  display_first_loss_us=first_range(rows, LOSS_FIELDS[1]),
                  slots=summary["slots"], grants=summary["grants"],
                  max_period=max(measured["replay_periods"]),
                  isp_final_pending=measured["stream_end"][0][SNAP.index("queued")],
                  display_final_pending=measured["stream_end"][1][SNAP.index("queued")],
                  display_final_ready=measured["stream_end"][1][SNAP.index("ready")])
    print(f"{replay.name}: audited, ISP/Display losses {summary['overflow']}/{summary['underflow']}", flush=True)
    return result, rows, losses, measured


def assert_matches(got, reference, case):
    fields = list(reference[0])
    for i, (a, b) in enumerate(zip(got, reference), 1):
        mismatches = [f"{k}={a[k]} vs {b[k]}" for k in fields if float(a[k]) != float(b[k])]
        check(not mismatches, f"{case}, slice {i}: {', '.join(mismatches)}")


def audit_cross(root, baselines):
    results, all_losses, matches = [], [], []
    for replay in replays(False):
        result, rows, losses, measured = inspect(root, replay, baselines)
        results.append(result)
        all_losses.extend(losses)
        if replay.actual_fps == replay.track_fps:
            original_rows = csv_rows(replay.paired_run / "boundary_intervals.csv")
            fields = [key for key in original_rows[0] if key not in ("next_period_cycles", "max_wait_ratio")]
            assert_matches(rows, [{key: row[key] for key in fields} for row in original_rows], replay.name)
            check(measured["stream_end"] == info(replay.paired_run)["stream_end"],
                  f"Diagonal end-state mismatch: {replay.name}")
            matches.append(dict(case=replay.name, intervals=len(rows), fields_per_interval=len(fields),
                                warmup_snapshot_match=True, end_snapshot_match=True, match=True))
    for policy in {row["policy"] for row in results}:
        for rate in {row["track_fps"] for row in results}:
            matching = [row for row in results if row["policy"] == policy and row["track_fps"] == rate]
            slots = {tuple(int(row["slots"]) for row in csv_rows(root / m["case"] / "crossover_intervals.csv"))
                     for m in matching}
            check(len(matching) == 2 and len(slots) == 1, f"Same-track slot mismatch: {policy}/{rate}")
    atomic_csv(root / "cross_results.csv", results)
    atomic_csv(root / "cross_losses.csv", all_losses)
    atomic_csv(root / "diagonal_checks.csv", matches)


def focus_line(run, line, name, start):
    events = defaultdict(list)
    with (run / "simulation.log").open(encoding="utf-8") as raw:
        for record in raw:
            if not record.startswith(f"STREAM_LINE source=system.stream1 line={line} "):
                continue
            row = dict(token.split("=", 1) for token in record.split()[1:])
            events[row["event"]].append(row)
    raster = [*events["underflow"], *events["consume"]]
    check(len(raster) == 1, f"Untraceable display line {line}: {run}")
    cutoff = int(raster[0]["tick"])
    result = dict(case=name, display_line_index=line, deadline_us=(cutoff - start) / 1e6,
                  outcome=raster[0]["event"], deadline_granted_bytes=raster[0]["issued"],
                  deadline_received_bytes=raster[0]["received"], deadline_queue=raster[0]["queue"])
    for action in ("prefetch", "first_eligible", "grant", "accept", "response"):
        ticks = [int(e["tick"]) for e in events[action]]
        ready = [tick for tick in ticks if tick <= cutoff]
        result[f"{action}_before_deadline"] = len(ready)
        result[f"first_{action}_us"] = (min(ticks) - start) / 1e6 if ticks else None
        result[f"last_{action}_us"] = (max(ticks) - start) / 1e6 if ticks else None
    return result


def audit_pulse(root, baselines):
    results, effects, focus = [], [], []
    fields = (*LOSS_FIELDS, "stream0.rasterLines", "stream0.deliveredLines",
              "stream1.rasterLines", "stream1.deliveredLines", "slots", "grants", "isp_grants", "display_grants",
              "display_accepted_bytes", "display_responded_bytes", "npu0_tiles", "npu1_tiles")
    diagonals = csv_rows(root / "diagonal_checks.csv")
    check(len(diagonals) == 4 and all(row["match"] == "True" for row in diagonals), "Missing diagonal audit")
    for replay in replays(True):
        result, rows, _, measured = inspect(root, replay, baselines)
        unchanged = root / f"f75-{replay.policy}-track75"
        base_rows = csv_rows(unchanged / "crossover_intervals.csv")
        index = replay.changed_slice - 1
        assert_matches(rows[:index], base_rows[:index], replay.name)
        check([i for i, (a, b) in enumerate(zip(rows, base_rows)) if int(a["period_cycles"]) != int(b["period_cycles"])]
              == [index], f"The intervention changed multiple periods: {replay.name}")
        result["matched_prefix_slices"] = index
        results.append(result)
        for label, first, end in (("intervention", index, index + 1),
                                  ("following_1ms", index + 1, index + 11),
                                  ("full_roi", 0, INTERVALS)):
            data = dict(policy=replay.policy, scope=label, start_us=first * 100, end_us=end * 100)
            for key in fields:
                b = sum(int(row[key]) for row in base_rows[first:end])
                a = sum(int(row[key]) for row in rows[first:end])
                data.update({f"{key}_original": b, f"{key}_pulse": a, f"{key}_delta": a - b})
            effects.append(data)
        original_event = next(row for row in csv_rows(root / "cross_losses.csv")
                              if row["case"] == unchanged.name and row["source"] == "display")
        line = int(original_event["index"])
        for run in (unchanged, root / replay.name):
            focus.append(focus_line(run, line, run.name, measured["roi_start"]))
    atomic_csv(root / "pulse_results.csv", results)
    atomic_csv(root / "pulse_effects.csv", effects)
    atomic_csv(root / "focus_lines.csv", focus)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("stage", choices=("cross", "pulse"))
    args = parser.parse_args()
    refs = {int(row["fps"]): Path(row["run"]) for row in csv_rows(ORIGINAL / "baselines.csv")
            if row["status"] == "complete"}
    (audit_cross if args.stage == "cross" else audit_pulse)(args.batch.resolve(), refs)
