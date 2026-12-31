"""Export paired policy summaries and per-line critical paths from gem5 logs."""

import argparse
import csv
import json
from collections import defaultdict
from configparser import ConfigParser
from pathlib import Path

from scale_metrics import SNAP, check, write_csv


def rows(path):
    with path.open(newline="", encoding="utf-8") as data:
        return list(csv.DictReader(data))


def traced_lines(run, line_bytes):
    events = []
    by_line = defaultdict(list)
    with (run / "simulation.log").open(encoding="utf-8") as log:
        prefix = ""
        for entry in log:
            # Older traced runs interleave the final Python print with buffered C++ stdout.
            if entry.startswith("STREAM_LINE ") and "FINAL_ROI " in entry:
                prefix = entry.split("FINAL_ROI ", 1)[0]
                continue
            if prefix:
                entry = prefix + entry
                prefix = ""
            if not entry.startswith("STREAM_LINE "):
                continue
            event = dict(item.split("=", 1) for item in entry.split()[1:])
            for field in event.keys() - {"source", "event"}:
                event[field] = int(event[field])
            events.append(event)
            by_line[(event["source"], event["line"])].append(event)
    timelines = []
    for (source, index), series in sorted(by_line.items()):
        grouped = defaultdict(list)
        for event in series:
            grouped[event["event"]].append(event)
        grants = grouped["grant"]
        responses = grouped["response"]
        accepted = {event["offset"]: event["tick"] for event in grouped["accept"]}
        grant_offsets = {event["offset"] for event in grants}
        response_offsets = {event["offset"] for event in responses}
        check(len(grant_offsets) == len(grants) and len(accepted) == len(grouped["accept"]) and
              len(response_offsets) == len(responses) and response_offsets <= accepted.keys() <= grant_offsets,
              f"Non-conserving fragment trace in {run.name}: {source} {index}")
        ready = grouped["prefetch"] + grouped["admit"]
        eligible = grouped["first_eligible"]
        terminal = grouped["underflow"] + grouped["consume"] + grouped["overflow"]
        released = grouped["consume"] + grouped["complete"] + grouped["release_expired"]
        full = [event for event in responses if event["received"] == line_bytes[source]]
        last_required_grant = [event for event in grants if event["issued"] == line_bytes[source]]
        check(len(terminal) <= 1 and len(released) <= 1 and len(full) <= 1,
              f"Repeated line event in {run.name}: {source} {index}")
        ready_tick = ready[0]["ready"] if ready else None
        limit = terminal[0]["deadline"] if terminal else ready[0]["deadline"] if ready else None
        first_grant = grants[0]["tick"] if grants else None
        full_tick = full[0]["tick"] if full else None
        relevant = terminal[0] if terminal else series[-1]
        timelines.append(dict(
            source=source, line=index, ready_tick=ready_tick,
            first_eligible_tick=eligible[0]["tick"] if eligible else None,
            deadline_at_first_eligible=eligible[0]["deadline"] if eligible else None, first_grant_tick=first_grant,
            deadline_at_first_grant=grants[0]["deadline"] if grants else None,
            last_grant_tick=grants[-1]["tick"] if grants else None,
            deadline_at_last_grant=grants[-1]["deadline"] if grants else None,
            last_required_grant_tick=last_required_grant[0]["tick"] if last_required_grant else None,
            last_observed_response_tick=responses[-1]["tick"] if responses else None,
            all_required_responses_tick=full_tick, limit_tick=limit,
            limit_basis="raster_outcome" if terminal else "admission_estimate" if ready else None,
            terminal_event=(terminal or released or [{}])[0].get("event"),
            terminal_tick=(terminal or released or [{}])[0].get("tick"),
            released_tick=released[0]["tick"] if released else None, total_grants=len(grants),
            eligible_slots=max(event["eligible_slots"] for event in series),
            received_at_terminal_or_last_byte=relevant["received"],
            ready_to_first_grant_ticks=first_grant - ready_tick if first_grant is not None else None,
            limit_minus_all_responses_ticks=limit - full_tick if full_tick is not None else None,
            max_accept_to_response_ticks=max((event["tick"] - accepted[event["offset"]]
                                              for event in responses), default=None),
        ))
    if events:
        write_csv(run / "line_events.csv", events)
        write_csv(run / "line_timing.csv", timelines)


def export(batch):
    results = []
    for run in sorted(batch.iterdir()):
        if not (run / "summary.csv").is_file() or run.name == "base":
            continue
        summary = rows(run / "summary.csv")[0]
        info = json.loads((run / "run.json").read_text())
        config = ConfigParser(interpolation=None)
        config.read(run / "config.ini", encoding="utf-8")
        duration = float(summary["roi_us"])
        capacity = int(summary["slots"]) * 64 / duration
        periods = [entry["period_cycles"] for entry in info["feedback"]] or info["replay_periods"]
        if not periods:
            periods = [info["budget_period"]] * info["roi_slices"]
        cpus = rows(run / "cpu.csv")
        npus = rows(run / "npu.csv")
        streams = rows(run / "streams.csv")
        scenario, label = run.name.split("-", 1)
        row = dict(case=run.name, scenario=scenario, policy_label=label, roi_us=duration,
                   control="feedback" if info["feedback"] else "replay",
                   configured_service_ticks=config["system.dma_budget"].getint("service"),
                   periods_cycles="/".join(map(str, periods)),
                   roi_start_tick=info["roi_start"], roi_end_tick=info["roi_end"],
                   slots=summary["slots"], total_grants=summary["grants"], aged_grants=summary["aged_grants"],
                   slot_capacity_MBps=capacity,
                   media_nominal_over_capacity=sum(float(s["offered_MBps"]) for s in streams) > capacity,
                   worst_core=summary["worst_core"], min_ipc=summary["min_ipc"],
                   cpu_protected=summary["all_cpu_ge_90"] == "True", npu_tiles=summary["npu_tiles"],
                   dram_read_MBps=summary["dram_read_MBps"], dram_write_MBps=summary["dram_write_MBps"])
        row.update({core["core"] + "_normalized_ipc": core["normalized_ipc"] for core in cpus})
        for npu in npus:
            for field in ("tiles", "tiles_per_second", "grants", "longest_no_progress_us"):
                row[npu["source"] + "_" + field] = npu[field]
        sizes = {}
        for i, media in enumerate(streams):
            kind = media["kind"]
            source = "system." + media["source"]
            sizes[source] = int(media["bytes_per_line"])
            for field in ("width", "height", "fps", "pixel_bytes", "buffer_lines", "phase", "prefill"):
                row[kind + "_" + field] = config[source].getint(field)
            start, end = (dict(zip(SNAP, info[f"stream_{boundary}"][i])) for boundary in ("start", "end"))
            summary_fields = ("offered_MBps", "raster_lines", "delivered_lines", "granted",
                              "accepted_bytes", "responded_bytes", "delivered_bytes",
                              "initial_pending", "initial_ready", "final_pending", "final_ready")
            row.update({kind + "_" + field: media[field] for field in summary_fields})
            row[kind + "_lost_lines"] = int(media["overflow"]) + int(media["underflow"])
            row[kind + "_raster_first_index"] = start["raster"]
            row[kind + "_raster_end_exclusive"] = end["raster"]
            row[kind + "_epoch_tick"] = end["epoch"]
            row[kind + "_discarded_response_bytes"] = end["discarded"] - start["discarded"]
            row[kind + "_final_buffered_bytes"] = end["buffered"]
            row[kind + "_final_inflight_bytes"] = end["inflight"]
        row["meets_cpu_and_media"] = row["cpu_protected"] and not (row["isp_lost_lines"] or row["display_lost_lines"])
        results.append(row)
        if config["system.stream0"].getint("trace_count"):
            traced_lines(run, sizes)
    check(bool(results), f"No completed runs in {batch}")
    for scenario in {row["scenario"] for row in results}:
        pool = [row for row in results if row["scenario"] == scenario]
        signatures = {(r["roi_start_tick"], r["roi_end_tick"], r["isp_epoch_tick"], r["display_epoch_tick"],
                       r["isp_raster_lines"], r["display_raster_lines"]) for r in pool}
        check(len(signatures) == 1, f"Different ROI or raster schedule in {scenario}")
        if pool[0]["control"] == "replay":
            check(len({(r["periods_cycles"], r["slots"]) for r in pool}) == 1,
                  f"Different total replay budget in {scenario}")
            opportunity_traces = {tuple(part["slots"] for part in rows(batch / r["case"] / "slices.csv"))
                                  for r in pool}
            check(len(opportunity_traces) == 1, f"Different replay opportunities per interval in {scenario}")
    write_csv(batch / "results.csv", results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    export(parser.parse_args().batch)
