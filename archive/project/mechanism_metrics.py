import argparse
import json
from pathlib import Path

from check_run import read_stats, require
from control_metrics import phase_measurement
from diagnose import write_csv
from multicore_metrics import integer, measure


def tagged_events(path, tags):
    with path.open() as file:
        for line in file:
            # Older buffered logs can have the Python exit summary splice a C++ line.
            if "FINAL_ROI " in line:
                prefix = line.partition("FINAL_ROI ")[0]
                if not prefix:
                    continue
                line = prefix + next(file)
            parts = line.split()
            if not parts or parts[0] not in tags:
                continue
            label = parts[2] if "=" not in parts[2] else ""
            attrs = dict(field.split("=", 1) for field in parts[3 if label else 2:])
            yield parts[0], parts[1].removeprefix("system."), label, attrs


def write_lifecycle(run, info):
    ready, transactions = {}, {}
    read_candidates = {}
    span = (info["roi_end"] - info["roi_start"]) // info["roi_slices"]
    for tag, npu, event, attrs in tagged_events(run / "simulation.log", {"TILE_DETAIL", "WRITE_DETAIL", "READ_DETAIL"}):
        tile = int(attrs["tile"])
        tick = int(attrs["tick"])
        if tag == "READ_DETAIL":
            offset = tick - info["roi_start"]
            if 0 < offset <= span * info["roi_slices"] and attrs["output_blocked"] == "1":
                key = npu, (offset - 1) // span + 1
                count = read_candidates.setdefault(key, dict(eligible=0, selected=0, first_tick=tick,
                                                             first_tile=tile, first_next_compute=int(attrs["next_compute"]),
                                                             first_use_tick=int(attrs["use_tick"])))
                count["eligible"] += 1
                count["selected"] += attrs["selected"] == "1"
            continue
        if tag == "TILE_DETAIL":
            if event == "output_ready":
                ready[npu, tile] = (tick, int(attrs["slot"]))
            continue
        key = npu, tile, int(attrs["line"])
        state = transactions.setdefault(key, {})
        if event == "eligible":
            state.setdefault("first_eligible", tick)
            state["eligible_losses"] = state.get("eligible_losses", 0) + (attrs["selected"] == "0")
        elif event == "rejected":
            state["rejections"] = state.get("rejections", 0) + 1
        else:
            require(event not in state, f"Duplicate {event} for {key}")
            state[event] = tick

    rows = []
    for (npu, tile), (ready_tick, slot) in sorted(ready.items()):
        for line in range(16):
            state = transactions.get((npu, tile, line), {})
            stamps = [state.get(event) for event in ("first_eligible", "selected", "accepted", "response")]
            observed = [ready_tick] + [tick for tick in stamps if tick is not None]
            require(observed == sorted(observed), f"Out-of-order write trace for {npu} tile {tile} line {line}")
            first, selected, accepted, response = stamps
            rows.append(dict(npu=npu, tile=tile, output_slot=slot, line=line, ready_tick=ready_tick,
                             first_eligible_tick=first, selected_tick=selected, accepted_tick=accepted,
                             response_tick=response, eligible_losses=state.get("eligible_losses", 0),
                             rejections=state.get("rejections", 0),
                             ready_to_grant_ns=(selected - ready_tick) / 1000 if selected is not None else None,
                             eligible_to_grant_ns=(selected - first) / 1000 if selected is not None and first is not None else None,
                             grant_to_accept_ns=(accepted - selected) / 1000 if accepted is not None else None,
                             accept_to_response_ns=(response - accepted) / 1000 if response is not None else None,
                             response_in_roi=response is not None and info["roi_start"] < response <= info["roi_end"]))
    require(rows, f"Missing lifecycle for requested trace in {run.name}")
    write_csv(run / "write_lifecycle.csv", rows)
    if read_candidates:
        write_csv(run / "output_blocked_read_candidates.csv",
                  [dict(npu=npu, roi_slice=slice_index, **counts)
                   for (npu, slice_index), counts in sorted(read_candidates.items())])


def collect(batch, calibration=None, replay=None):
    baseline = Path((batch / "baseline.txt").read_text().strip())
    base, base_slices = measure(baseline)
    rows, slices, segments, snapshots = [], [], [], []
    info_by_case = {}
    for run in sorted(batch.iterdir()):
        status = run / "status.txt"
        if not status.is_file() or status.read_text().strip() != "exit_code=0":
            continue
        row, samples, groups = phase_measurement(run, base, base_slices)
        info = json.loads((run / "run.json").read_text())
        info_by_case[run.name] = info
        stats = read_stats(run / "stats.txt")
        row["periods"] = ",".join(str(s["period_cycles"]) for s in samples)
        row["accepted_total"] = sum(row[f"npu{i}_{direction}_requests"]
                                    for i in range(2) for direction in ("read", "write"))
        if info["mode"] != "cpu-only":
            require(abs(row["accepted_total"] - row["budget_grants"]) <= 2,
                    f"New grant and timing acceptance accounting diverge in {run.name}")
        for i in range(2):
            prefix = f"system.npu{i}."
            for key in ("writeEligibleSlots", "blockingWriteEligibleSlots", "blockingWriteLostSlots", "selectedWrites"):
                row[f"npu{i}_{key}"] = integer(stats, prefix + key) if prefix + key in stats else None
            for name, denominator in (("ReadyToGrant", "selectedWrites"),
                                      ("EligibleToGrant", "writesWithEligibleTime"),
                                      ("GrantToAccept", "writeRequests"),
                                      ("AcceptToResponse", "writeResponses")):
                count = integer(stats, prefix + denominator)
                key = f"{prefix}write{name}Ticks"
                row[f"npu{i}_mean_write_{name}_ns"] = integer(stats, key) / (count * 1000) if count and key in stats else None
        for tag, npu, _, attrs in tagged_events(run / "simulation.log", {"DMA_SLOT", "DMA_STATE"}):
            snapshots.append(dict(case=run.name, npu=npu, type=tag, **attrs))
        with (run / "simulation.log").open() as logfile:
            if any(line.startswith("WRITE_DETAIL ") for line in logfile):
                write_lifecycle(run, info)
        rows.append(row)
        slices.extend(samples)
        segments.extend(groups)

    require(rows, f"No completed runs in {batch}")
    by_case = {row["case"]: row for row in rows}
    external = {}
    if calibration and replay:
        import csv

        for policy, target in (("rr", calibration), ("earliest", replay)):
            with (target / "metrics.csv").open(newline="") as file:
                external[policy] = {row["case"]: row for row in csv.DictReader(file)}
    replay_slots = {}
    for row in rows:
        mix, _, policy = row["case"].rpartition("-")
        ratios = []
        for index in range(2):
            reference = external.get(policy, by_case).get(f"{mix}-solo{index}") if policy in ("rr", "earliest") else None
            key = f"npu{index}_tiles_per_s"
            value = row[key] / float(reference[key]) if reference else None
            row[f"npu{index}_relative_solo"] = value
            if value is not None:
                ratios.append(value)
        row["minimum_relative_solo"] = min(ratios) if len(ratios) == 2 else None
        row["total_tiles_per_s"] = row["npu0_tiles_per_s"] + row["npu1_tiles_per_s"]
        info = info_by_case[row["case"]]
        if info.get("replay_periods"):
            per_slice = [sample["slots"] for sample in slices if sample["case"] == row["case"]]
            same_track = tuple(info["replay_periods"])
            require(per_slice == replay_slots.setdefault(same_track, per_slice),
                    f"Unequal replay opportunities in {row['case']}")
    write_csv(batch / "metrics.csv", rows)
    write_csv(batch / "slices.csv", slices)
    write_csv(batch / "segments.csv", segments)
    if snapshots:
        columns = list(dict.fromkeys(key for snapshot in snapshots for key in snapshot))
        write_csv(batch / "snapshots.csv", [{key: record.get(key) for key in columns} for record in snapshots])
    print(f"{len(rows)} runs and {len(slices)} slices verified in {batch}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    collect(args.batch, args.calibration, args.replay)
