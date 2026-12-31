"""Validate paired G and G+NPU-RR results on the four same-budget replays."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from dram_forensics import command_from
from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import GAPS, blocks
from media_generalization_metrics import CORES, CORE_FIELDS
from media_order_cross_metrics import SOURCES, cfg_equal, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_common_warmup_metrics import BOUNDARY, attempts, calibration, fields, replay_waits, windows_for
from phase_reversal_stage1 import BASE, CALIBRATION, EXPECTED, PHASES, SLICES, option
from phase_reversal_stage1_metrics import IDENTITY, endpoints, region_lines, same_track_balance, transport_slices
from phase_reversal_stage2_metrics import media_occupancy, validate_hardware
from phase_reversal_stage3_metrics import merge_controls
from phase_reversal_stage1c import CONFIG, POLICY, SOURCE
from scale_metrics import check


BUDGET = "system.dma_budget"
RR = "dma_budget.npuRoundRobinReassignments"
COUNTERS = (RR, "dma_budget.agedGrants", *(f"dma_budget.mediaGuard{k}" for k in ("Triggers", "Overrides", "FromNpu", "OverAging")))
RESULT_KEYS = tuple(csv_rows(SOURCE / "results.csv")[0])


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate(batch, entry, run, saved):
    current, old = configuration(run), configuration(saved)
    gate = current[BUDGET]
    check(gate.getboolean("npu_round_robin") and not old[BUDGET].getboolean("npu_round_robin") and
          gate.getboolean("dynamic") and gate.getint("service") == 4_000_000 and gate.getint("media_guard_tail") == 1_024_000,
          f"Wrong actual SimObject strategy: {run}")
    current[BUDGET]["npu_round_robin"] = "false"
    check(cfg_equal(current, old), f"Unexpected config.ini difference: {run}")
    current[BUDGET]["npu_round_robin"] = "true"
    config, source = (json_file(p / "config.json") for p in (run, saved))
    obj = config["system"]["dma_budget"]
    check(obj["cxx_class"] == "gem5::NpuDmaBudget" and obj["npu_round_robin"] is True and
          source["system"]["dma_budget"]["npu_round_robin"] is False, f"Wrong C++ SimObject/JSON state: {run}")
    obj["npu_round_robin"] = False
    check(config == source, f"Unexpected config.json difference: {run}")
    cmd, original = map(command_from, (run, saved))
    check(cmd[2] == str(batch / CONFIG) and cmd[0] == original[0] and cmd[3:] == original[3:] and
          cmd[1] != original[1] and all(a[1].startswith("--outdir=") for a in (cmd, original)) and
          (run / "cwd.txt").read_bytes() == (saved / "cwd.txt").read_bytes(), f"Extra argument or cwd difference: {run}")
    data, prior = map(info, (run, saved))
    epochs = [data["workbegin"] + PHASES[entry["phase"]], data["roi_start"]]
    check(successful(run) and all(data[k] == prior[k] for k in IDENTITY) and all(same_cpu_pair(data, info(p)) for p in (BASE, CALIBRATION)) and
          data["cause"] == "simulate() limit reached" and data["clock_period_ticks"] == 1000 and data["memory_channels"] == 1 and
          data["roi_start"] - data["workbegin"] == 50_000_000 and data["roi_end"] - data["roi_start"] == SLICES * SLICE_TICKS and
          [s[-1] for s in data["stream_start"]] == epochs and len(region_lines(run)) == 4 and region_lines(run) == region_lines(saved) and
          data["trace_warmup"] and data["unified_rt_warmup"] and not data["row_output"] and not data["phase4c_dma_trace"],
          f"Workloads, phase, ROI or DMA address layout changed: {run}")
    for base in (BASE, CALIBRATION):
        validate_hardware(current, configuration(base))
    track = batch / "tracks" / f"{entry['phase']}-{entry['track']}.txt"
    payload = track.read_bytes()
    check(hashlib.sha256(payload).hexdigest() == entry["periods_sha256"] and len(data["replay_periods"]) == SLICES and
          not (data["feedback"] or prior["feedback"]) and "--feedback-baseline" not in cmd and
          data["replay_periods"] == prior["replay_periods"] and
          payload.decode("ascii") == option(cmd, "--budget-track") == ",".join(map(str, data["replay_periods"])), f"Replay period drift: {run}")
    return data, prior, current


def boundary_records(run):
    with (run / "simulation.log").open(encoding="utf-8") as src:
        lines = [line.rstrip() for line in src if line.startswith(("BUDGET_BOUNDARY ", "BUDGET_ROI_SLOT ", "DMA_PIPE"))]
    boundary, = [fields(line) for line in lines if line.startswith("BUDGET_BOUNDARY ")]
    first, = [fields(line) for line in lines if line.startswith("BUDGET_ROI_SLOT ") and " first_slot=1 " in line]
    grant, = [fields(line) for line in lines if line.startswith("BUDGET_ROI_SLOT ") and " first_grant=1 " in line]
    devices = [line for line in lines if line.startswith("DMA_PIPE")]
    return boundary, first, grant, devices


def startup(entry, data, prior, run, saved):
    boundary, first, grant, devices = boundary_records(run)
    before, first_ref, grant_ref, ref_devices = boundary_records(saved)
    archived = next(row for row in csv_rows(SOURCE / "warmup_start.csv") if row["case"] == entry["source_case"])
    check(boundary["target_npu_rr"] == "1" and before["target_npu_rr"] == "0" and
          {k: v for k, v in boundary.items() if k != "target_npu_rr"} == {k: v for k, v in before.items() if k != "target_npu_rr"} and
          int(boundary["tick"]) == data["roi_start"] and int(boundary["previous"]) == data["roi_start"] - 8_000 and
          int(boundary["next"]) == data["roi_start"] + 16_000 and boundary["slots"] == "2084" and
          boundary["hash"] == archived["warmup_hash"] == archived["short_warmup_hash"] and devices == ref_devices and len(devices) == 6 and
          data["stream_start"] == prior["stream_start"], f"Shared RT warmup changed state: {run}")
    check(all(first[k] == first_ref[k] for k in ("tick", "rt", "dynamic", "guard", "turn")) and first["tick"] == boundary["next"] and
          first["rt"] == "0" and first["dynamic"] == "1" and first["guard"] == "1024000",
          f"First scheduled opportunity or target changed: {run}")
    a, b = snapshots(run), snapshots(saved)
    check(all(a[f"npu{i}", data["roi_start"]] == b[f"npu{i}", prior["roi_start"]] for i in range(2)), f"NPU start snapshots differ: {run}")
    state = dict(boundary=boundary, first_slot=first, first_grant=grant, npu=devices, media=data["stream_start"],
                 workbegin=data["workbegin"], workbegin_ticks=data["workbegin_ticks"])
    receipt = dict(warmup_hash=boundary["hash"], roi_start=boundary["tick"], previous_slot=boundary["previous"],
                   first_slot_tick=first["tick"], first_grant_tick=grant["tick"], source_first_grant_tick=grant_ref["tick"],
                   first_grant_source=grant["source_code"], source_first_grant_source=grant_ref["source_code"], same_first_opportunity=1,
                   same_initial_state=1, **{f"warmup_{k}": boundary[k] for k in BOUNDARY if k not in ("tick", "previous", "next", "hash")})
    return state, receipt


def measure(batch, entry, run, data, cfg):
    raw = blocks(run)
    denom, calibration_waits = calibration()
    control = replay_waits(data, raw, calibration_waits)
    periods = data["replay_periods"]
    plan = list(opportunities(periods, data))
    ideal = csv_rows(batch / "tracks" / f"{entry['phase']}-{entry['track']}.csv")
    check(sum(item["expected_slots"] for item in plan) == int(entry["expected_slots"]) == EXPECTED[entry["phase"], entry["track"]][1] and
          all(p["expected_slots"] == int(i["expected_slots"]) and p["period_cycles"] == int(i["period_cycles"])
              for p, i in zip(plan, ideal, strict=True)), f"Requested plan changed: {run}")
    meta = dict(entry, fps=75, cycles=256, isp_phase_ticks=PHASES[entry["phase"]])
    _, proof, rows = point_metrics(meta, run, data, plan, SLICES, BASE)
    merge_controls(dict(entry, policy="guard1024"), data, control, rows, raw, plan)
    transport_slices(rows, proof, run)
    media_occupancy(data, rows, run)
    for i, (stat, row) in enumerate(zip(raw, rows, strict=True)):
        start = raw[i - 1] if i else {}
        check(all(stat[k] > start.get(k, 0) for k in CORE_FIELDS) and
              all(stat[f"system.{core}.numCycles"] - start.get(f"system.{core}.numCycles", 0) == 100_000 for core in CORES) and
              0 <= row[RR] <= row["npu0.newRequests"] + row["npu1.newRequests"], f"CPU or RR conservation mismatch: {run}/{i+1}")
    raster, _ = rasters(meta, run, data, rows)
    losses = miss_rows(run, entry["case"], cfg, data, rows, periods)
    windows = windows_for(entry, raw, denom, rows, losses)
    full, pre = windows["full"], windows["first17"]
    metrics = dict(**full, max_gap0_us=raw[-1][GAPS[0]]/1e6, max_gap1_us=raw[-1][GAPS[1]]/1e6,
                   pre_slots=pre["slots"], pre_npu0=pre["npu0_tiles"], pre_npu1=pre["npu1_tiles"],
                   pre_isp_loss=pre["isp_loss"], pre_display_loss=pre["display_loss"])
    result = {k: metrics[k] for k in RESULT_KEYS}
    return result, rows, raw, proof, windows, raster, losses, endpoints(entry, run, data)


def paired_delta(old, new):
    def total(row):
        return row["npu0_tiles"] + row["npu1_tiles"]

    changed = total(new) - total(old)
    both_pass = int(old["passes"] and new["passes"])
    old_share = abs(old["npu0_tiles"] - old["npu1_tiles"]) / total(old)
    new_share = abs(new["npu0_tiles"] - new["npu1_tiles"]) / total(new)
    compare = ("npu0_tiles", "npu1_tiles", "max_gap0_us", "max_gap1_us", "cpu0_ratio", "cpu1_ratio", "cpu2_ratio", "cpu3_ratio",
               "min_ipc", "worst_slice_ipc", "low_slices", "low_core_slices", "isp_loss", "display_loss")
    return dict(source_total=total(old), new_total=total(new), delta_total=changed, source_imbalance=old_share, new_imbalance=new_share,
                delta_imbalance=new_share-old_share, source_pass=old["passes"], new_pass=new["passes"], both_pass=both_pass,
                pct_if_both_pass=100*changed/total(old) if both_pass else "",
                **{f"{prefix}_{key}": values[key] for prefix, values in (("source", old), ("new", new)) for key in compare},
                **{f"delta_{key}": new[key] - old[key] for key in compare})


def evaluate(batch, entry):
    run, saved = (Path(entry[k]) for k in ("run", "source"))
    data, prior, cfg = validate(batch, entry, run, saved)
    state, start = startup(entry, data, prior, run, saved)
    metrics, rows, raw, proof, windows, raster, losses, endpoint = measure(batch, entry, run, data, cfg)
    refentry = dict(entry, case=entry["source_case"], policy="guard1024")
    old, ref_rows, ref_raw, _, ref_windows, _, _, _ = measure(batch, refentry, saved, prior, configuration(saved))
    reference = next(r for r in csv_rows(SOURCE / "results.csv") if r["case"] == entry["source_case"])
    check({k: str(v) for k, v in old.items()} == reference and ref_raw[-1][f"system.{RR}"] == 0 and
          all(r["slots"] == s["slots"] and r["period_cycles"] == s["period_cycles"] and
              r["first_slot_tick"] == s["first_slot_tick"] and r["carried_next_slot_tick"] == s["carried_next_slot_tick"]
              for r, s in zip(rows, ref_rows, strict=True)), f"Source results or per-slice opportunities drifted: {run}")
    check(int(start["first_slot_tick"]) == rows[0]["first_slot_tick"], f"Initial scheduled event tick drift: {run}")
    for window in windows:
        same_track_balance(ref_windows[window], windows[window])
    labels = {k: entry[k] for k in ("case", "source_case", "phase", "track", "policy", "warmup")}
    results = dict(**labels, **{k: v for k, v in metrics.items() if k not in labels})
    counters = {k.removeprefix("dma_budget."): raw[-1][f"system.{k}"] for k in COUNTERS}
    results.update(rr_reassignments=counters["npuRoundRobinReassignments"], guard_triggers=counters["mediaGuardTriggers"],
                   guard_from_npu=counters["mediaGuardFromNpu"], guard_over_aging=counters["mediaGuardOverAging"])
    receipt = dict(**labels, periods_sha256=entry["periods_sha256"], **start, same_config_except_rr=1, same_config_json_except_rr=1,
                   same_slots_each_slice=1, periods_matched=SLICES, source_rr_reassignments=0,
                   rr_reassignments=results["rr_reassignments"], guard_overrides=results["guard_overrides"], source_guard_overrides=old["guard_overrides"],
                   isp_delivered=windows["full"]["isp_delivered"], display_delivered=windows["full"]["display_delivered"],
                   source_isp_delivered=ref_windows["full"]["isp_delivered"], source_display_delivered=ref_windows["full"]["display_delivered"],
                   exit_code=0, started=entry["started"], ended=entry["ended"])
    conservation = dict(case=entry["case"], **{k: proof[k] for k in ("slots", "grants", "idle", *(f"{s}_requests" for s in SOURCES),
                        "npu0_unfinished_credit_delta", "npu1_unfinished_credit_delta", "npu_credit_delta")},
                        isp_deadlines=windows["full"]["isp_raster_lines"], display_deadlines=windows["full"]["display_raster_lines"],
                        transport_matches=1, block_boundary_matches=1, slices_verified=SLICES,
                        **{f"{s}_{k}_delta": proof[f"{s}_{k}_end"]-proof[f"{s}_{k}_start"] for s in SOURCES for k in ("inflight", "retain")})
    delta = dict(**labels, slots=metrics["slots"], rr_reassignments=results["rr_reassignments"],
                 source_guard_overrides=old["guard_overrides"], guard_overrides=metrics["guard_overrides"], **paired_delta(old, metrics))
    folder = batch / "analysis" / entry["case"]
    folder.mkdir(parents=True, exist_ok=True)
    atomic_csv(folder / "absolute_100us.csv", [dict(slice=i, absolute_tick=data["roi_start"] + r["simTicks"], **r) for i, r in enumerate(raw, 1)])
    atomic_csv(folder / "increments_100us.csv", rows)
    keys = ("slots", "grants", "npu0.completedTiles", "npu1.completedTiles", "stream0.deliveredLines", "stream1.deliveredLines",
            "stream0.overflowLines", "stream1.underflowLines", RR, *[f"{c}_ratio" for c in CORES])
    atomic_csv(folder / "paired_100us.csv", [dict(slice=r["slice"], period_cycles=r["period_cycles"],
               **{f"{prefix}_{k}": values[k] for prefix, values in (("source", s), ("rr", r)) for k in keys})
               for r, s in zip(rows, ref_rows, strict=True)])
    print(f"AUDIT {entry['case']} tiles={metrics['npu0_tiles']}+{metrics['npu1_tiles']} rr={results['rr_reassignments']} pass={metrics['passes']}", flush=True)
    return results, conservation, receipt, delta, state, proof, windows, raster, losses, endpoint


def audit(batch):
    manifest = csv_rows(batch / "manifest.csv")
    check(len(manifest) == 4 and all(e["status"] == "complete" and e["policy"] == POLICY for e in manifest), "Four complete Stage 1C runs are required")
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(evaluate, batch, entry) for entry in manifest]
        rows = [job.result() for job in jobs]
    for i, name in enumerate(("results", "conservation", "receipts", "comparison")):
        atomic_csv(batch / f"{name}.csv", [r[i] for r in rows])
    (batch / "warmup_state.json").write_text(json.dumps({r[0]["case"]: r[4] for r in rows}, indent=2) + "\n", encoding="utf-8")
    atomic_csv(batch / "conservation_details.csv", [r[5] for r in rows])
    atomic_csv(batch / "windows.csv", [row for r in rows for row in r[6].values()])
    atomic_csv(batch / "raster_phase.csv", [r[7] for r in rows])
    loss = [item for r in rows for item in r[8]]
    atomic_csv(batch / "loss_events.csv", loss, None if loss else ("case", "source", "index", "event", "raster_tick", "roi_elapsed_us", "interval"))
    atomic_csv(batch / "endpoints.csv", [row for r in rows for row in r[9]])
    atomic_csv(batch / "attempts.csv", attempts(batch, manifest))
    print("ACCEPTED 4 config, warmup, 340-slice and transport receipts", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    audit(parser.parse_args().batch.resolve())
