"""Audit the closed-loop confirmation ablation and the fixed 24-cycle control."""

import argparse
from itertools import product
from pathlib import Path

from check_run import l1d_read_sample
from dram_forensics import command_from
from media_boundary import atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, blocks, remove_options, window_metrics
from media_generalization_metrics import CORES
from media_order_cross_metrics import FIELDS as CORE_COUNTERS
from media_order_cross_metrics import SOURCES, cfg_equal, compare_diag, point_metrics, same_cpu_pair
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_stage1 import BASE, CALIBRATION, PHASES, POLICIES, SLICES, option, original
from phase_reversal_stage1_metrics import IDENTITY, WINDOWS, endpoints, longest_empty_slices, progress, region_lines, ring_lines, transport_slices
from phase_reversal_stage2_metrics import baselines, media_occupancy, validate_hardware
from phase_reversal_stage3 import MODES, audit_prior
from scale_metrics import check


EVENT_KEYS = ("applied_up", "applied_down", "filtered_up", "upper_clamped", "lower_clamped", "entered_upper", "entered_lower")
COMPARED_HOST_STATS = {b"hostSeconds", b"hostTickRate", b"hostInstRate", b"hostOpRate", b"hostMemory"}


def labels(entry):
    return {k: entry[k] for k in ("case", "phase", "policy", "mode")}


def validate(entry, path, batch):
    origin = original(entry["phase"], entry["policy"])
    reference, data, base = info(origin), info(path), info(BASE)
    mode = entry["mode"]
    check(successful(path) and all(data[k] == reference[k] for k in (*IDENTITY, "stream_start")) and
          data["roi_end"] == base["roi_end"] and same_cpu_pair(data, base) and same_cpu_pair(data, info(CALIBRATION)) and
          data["roi_start"]-data["workbegin"] == 50_000_000 and data["clock_period_ticks"] == 1000 and
          not data["replay_periods"] and len(data["feedback"]) == (0 if mode == "fixed24" else SLICES),
          f"Changed ROI, warmup, feedback mode or baseline: {path}")
    check(region_lines(path) == region_lines(origin) and len(region_lines(path)) == 4 and
          [snapshot[-1] for snapshot in data["stream_start"]] == [data["workbegin"]+PHASES[entry["phase"]], data["roi_start"]],
          f"Changed DMA ranges or raster epochs: {path}")
    a, b = configuration(path), configuration(origin)
    validate_hardware(a, configuration(BASE))
    check(cfg_equal(a, b), f"SimObject parameters changed: {path}")
    check([row for row in ring_lines(path) if f"tick={data['roi_start']} " in row] ==
          [row for row in ring_lines(origin) if f"tick={data['roi_start']} " in row], f"Changed NPU warmup: {path}")
    cmd, template = command_from(path), command_from(origin)
    check(Path(cmd[2]) == batch/"system_confirm.py", f"Wrong isolated configuration: {path}")
    cmd[2] = template[2]
    if mode == "fixed24":
        check("--feedback-baseline" not in cmd and "--feedback-up-confirm" not in cmd, f"Feedback enabled in fixed24: {path}")
        ignore = ("--feedback-baseline",)
    elif mode == "confirm2":
        check(option(cmd, "--feedback-up-confirm") == "2", f"Wrong confirmation length: {path}")
        ignore = ("--feedback-up-confirm",)
    else:
        check("--feedback-up-confirm" not in cmd, f"confirm1 must use the default: {path}")
        ignore = ()
    check(remove_options(cmd, ignore) == remove_options(template, ignore), f"Additional command changes: {path}")
    return data, a


def deterministic_stats(path, origin):
    """Check all printed simulated statistics, allowing only named host measurements."""
    omitted = 0
    total = 0
    chunks = 0
    with (path/"stats.txt").open("rb") as a, (origin/"stats.txt").open("rb") as b:
        for line, (new, old) in enumerate(zip(a, b, strict=True), 1):
            if new.startswith(b"---------- Begin Simulation Statistics"):
                chunks += 1
            if new == old:
                total += 1
                continue
            head_new, head_old = new.split(maxsplit=1), old.split(maxsplit=1)
            check(head_new and head_old and head_new[0] == head_old[0] and head_new[0] in COMPARED_HOST_STATS,
                  f"Deterministic stats mismatch: {path}, line {line}, {new[:160]!r} vs {old[:160]!r}")
            omitted += 1
    return total, omitted, chunks


def match_default(entry, path, batch):
    data, _ = validate(entry, path, batch)
    origin = original(entry["phase"], entry["policy"])
    periods = [r["period_cycles"] for r in data["feedback"]]
    compare_diag(path, origin, SLICES, list(opportunities(periods, data)), True)
    check(data == info(origin) and blocks(path) == blocks(origin) and ring_lines(path) == ring_lines(origin),
          f"Full confirm1 trace or endpoint differs: {path}")
    equal, omitted, dumps = deterministic_stats(path, origin)
    return dict(**labels(entry), intervals=SLICES, core_fields=len(CORE_COUNTERS), fields_with_gap=len(FIELDS),
                equal_stats_lines=equal, host_lines_with_different_values=omitted, stats_dumps=dumps,
                stats_match=1, full_feedback_and_roi_match=1, endpoint_and_warmup_match=1, config_match=1,
                slots=blocks(path)[-1]["system.dma_budget.slots"], exit_code=0)


def audit_references(batch, entries):
    matches = [row for row in entries if row["mode"] == "confirm1"]
    check(len(matches) == 4 and all(row["status"] == "complete" for row in matches), "Wait for all four confirm1 runs")
    verified = [match_default(e, Path(e["run"]), batch) for e in matches]
    atomic_csv(batch/"reference_match.csv", verified)
    print("Reference acceptance: all four default confirm1 runs reproduce the old closed loop and deterministic stats", flush=True)


def reconstruct(entry, data, raw, calibration):
    mode = entry["mode"]
    required = 2 if mode == "confirm2" else 1
    fixed = mode == "fixed24"
    streak, period = 0, 24
    previous = [(0, 0)]*len(CORES)
    output = []
    for i, stats in enumerate(raw, 1):
        current = [l1d_read_sample(stats, c) for c in CORES]
        deltas = [(x[0]-y[0], x[1]-y[1]) for x, y in zip(current, previous, strict=True)]
        check(all(t > 0 and n > 0 for t, n in deltas), f"No active read-miss sample: {entry['case']}/{i}")
        waits = [t/n/ref for (t, n), ref in zip(deltas, calibration, strict=True)]
        core = waits.index(max(waits))
        signal = "U" if waits[core] > 1.12 else "D" if waits[core] < 1.05 else "H"
        streak = streak+1 if signal == "U" else 0
        eligible = not fixed and streak >= required
        filtered = not fixed and signal == "U" and not eligible
        down = not fixed and signal == "D"
        raw_decision = period + 4*eligible - 4*down
        decided = min(68, max(8, raw_decision))
        next_live = i < len(raw)
        up_applied, down_applied = next_live and decided > period, next_live and decided < period
        tick = data["roi_start"] + stats["simTicks"]
        if not fixed:
            check(data["feedback"][i-1] == dict(tick=tick, period_cycles=period, next_period_cycles=decided, core_wait_ratios=waits),
                  f"Independent controller arithmetic disagrees: {entry['case']} slice {i}")
        output.append(dict(slice=i, start_us=(i-1)*100, end_us=i*100, end_tick=tick, period_cycles=period, signal=signal,
                           worst_core=core, max_wait_ratio=waits[core], high_streak=streak, confirmation_required=0 if fixed else required,
                           proposed_period=raw_decision, next_period_cycles=decided, applied_next_period=decided if next_live else "",
                           live_feedback=int(not fixed), state_change_applied=int(up_applied or down_applied),
                           applied_up=int(up_applied), applied_down=int(down_applied), filtered_up=int(filtered),
                           upper_clamped=int(raw_decision > 68), lower_clamped=int(raw_decision < 8),
                           entered_upper=int(up_applied and decided == 68), entered_lower=int(down_applied and decided == 8),
                           **{f"wait{i}": r for i, r in enumerate(waits)}, **{f"wait_ticks{i}": d[0] for i, d in enumerate(deltas)},
                           **{f"wait_misses{i}": d[1] for i, d in enumerate(deltas)}))
        previous, period = current, decided
    return output


def evaluate(entry, run, batch, denominator, calibration):
    data, cfg = validate(entry, run, batch)
    raw = blocks(run)
    control = reconstruct(entry, data, raw, calibration)
    periods = [row["period_cycles"] for row in control]
    plan = list(opportunities(periods, data))
    meta = dict(**labels(entry), track="fixed24" if entry["mode"] == "fixed24" else "live", fps=75, cycles=256,
                isp_phase_ticks=PHASES[entry["phase"]])
    _, proof, rows = point_metrics(meta, run, {**data, "replay_periods": periods}, plan, SLICES, BASE)
    merge_controls(entry, data, control, rows, raw, plan)
    transport_slices(rows, proof, run)
    media_occupancy(data, rows, run)
    raster, _ = rasters(meta, run, data, rows)
    losses = miss_rows(run, entry["case"], cfg, data, rows, periods)
    check(all(sum(row[f"{source}_raster_lines"] for row in rows) == 2754 for source in ("isp", "display")) and
          len(losses) == sum(row["stream0.overflowLines"] + row["stream1.underflowLines"] for row in rows),
          f"Video event count or loss mismatch: {run}")
    states = endpoints(meta, run, data)
    windows = {}
    for name, start, end in WINDOWS:
        region = rows[start:end]
        obj = dict(**labels(entry), window=name, start_us=start*100, end_us=end*100,
                   **window_metrics(raw, denominator, rows, start, end), **progress(region), **controller_counts(region))
        for device in ("npu0", "npu1"):
            obj[f"{device}_tiles_per_ms"] = obj[f"{device}_tiles"]*10/(end-start)
            obj[f"{device}_max_empty_slices"] = longest_empty_slices(region, f"{device}.completedTiles")
        obj["total_tiles_per_ms"] = obj["npu0_tiles_per_ms"]+obj["npu1_tiles_per_ms"]
        windows[name] = obj
    full, pre = windows["full"], windows["first17"]
    last = rows[-1]
    outstanding_up = int(last["next_period_cycles"] > last["period_cycles"])
    outstanding_down = int(last["next_period_cycles"] < last["period_cycles"])
    if entry["mode"] == "fixed24":
        check(set(periods) == {24} and not any(full[k] for k in EVENT_KEYS), "Fixed arm changed its gate period")
    else:
        check(full["up_signals"] == full["applied_up"]+full["filtered_up"]+full["upper_clamped"]+outstanding_up and
              full["down_signals"] == full["applied_down"]+full["lower_clamped"]+outstanding_down,
              f"Controller event conservation failed: {entry['case']}")
    least_core = min(range(len(CORES)), key=lambda i: full[f"{CORES[i]}_ratio"])
    low_point = min((r[f"{c}_ratio"], i, j) for i, r in enumerate(rows, 1) for j, c in enumerate(CORES))
    result = dict(**labels(entry), track=meta["track"],
                  **{k: full[k] for k in ("slots", "grants", *(f"{c}_ratio" for c in CORES), "min_ipc", "worst_slice_ipc", "low_slices",
                                           "low_core_slices", "npu0_tiles", "npu1_tiles")},
                  max_gap0_us=raw[-1][GAPS[0]]/1e6, max_gap1_us=raw[-1][GAPS[1]]/1e6,
                  **{k: full[k] for k in ("isp_loss", "display_loss", "guard_overrides")},
                  pre_slots=pre["slots"], pre_npu0=pre["npu0_tiles"], pre_npu1=pre["npu1_tiles"], pre_isp_loss=pre["isp_loss"],
                  pre_display_loss=pre["display_loss"], passes=full["passes"], **controller_counts(rows), slowest_core=least_core,
                  worst_slice=low_point[1], worst_slice_core=low_point[2], peak_period=max(periods), min_period=min(periods))
    tracks = dict(**labels(entry), periods="|".join(map(str, periods)), feedback="".join(r["signal"] for r in rows),
                  worst_cores="".join(str(r["worst_core"]) for r in rows))
    loss_causes = [f"cpu{i}<0.90" for i, c in enumerate(CORES) if full[f"{c}_ratio"] < .9]
    loss_causes += [tag for tag in ("isp_loss", "display_loss") if full[tag]]
    outcomes = dict(**labels(entry), passes=result["passes"], reason="|".join(loss_causes), slowest_core=least_core,
                    **{k: result[k] for k in ("min_ipc", "worst_slice_ipc", "worst_slice", "worst_slice_core", "low_slices", "low_core_slices",
                                               "isp_loss", "display_loss")},
                    **{f"low_core{i}_slices": sum(r[f"{c}_ratio"] < .9 for r in rows) for i, c in enumerate(CORES)},
                    first_isp_loss_us=next((r["roi_elapsed_us"] for r in losses if r["source"] == "isp"), ""),
                    first_display_loss_us=next((r["roi_elapsed_us"] for r in losses if r["source"] == "display"), ""))
    proof_summary = dict(**labels(entry), **{k: proof[k] for k in ("slots", "grants", "idle", *(f"{tag}_requests" for tag in SOURCES),
                                                                      "npu0_unfinished_credit_delta", "npu1_unfinished_credit_delta", "npu_credit_delta")},
                         slices_verified=SLICES, isp_deadlines=2754, display_deadlines=2754, transport_matches=1,
                         block_boundary_matches=1, final_signal=last["signal"], final_period=last["period_cycles"],
                         final_decision_without_next_slice=last["next_period_cycles"], final_unapplied_up=outstanding_up,
                         final_unapplied_down=outstanding_down)
    proof_details = dict(**labels(entry), **{key: value for key, value in proof.items() if key not in labels(entry)})
    saved = batch/"analysis"/entry["case"]
    saved.mkdir(exist_ok=True, parents=True)
    atomic_csv(saved/"increments_100us.csv", rows)
    atomic_csv(saved/"absolute_100us.csv", [dict(slice=i, absolute_tick=data["roi_start"]+r["simTicks"], **r) for i, r in enumerate(raw, 1)])
    print(f"AUDIT {entry['case']} slots={full['slots']} blocks={full['npu0_tiles']}+{full['npu1_tiles']} "
          f"IPC={full['min_ipc']:.6f} loss={full['isp_loss']}/{full['display_loss']} pass={full['passes']}", flush=True)
    return dict(result=result, tracks=tracks, proof=proof_summary, proof_details=proof_details, outcomes=outcomes, raster=raster, losses=losses,
                windows=windows, endpoints=states, rows=rows, raw=raw)


def merge_controls(entry, data, control, rows, raw, plan):
    tick = data["roi_start"]
    clock = data["clock_period_ticks"]
    gate = data["workbegin"]+((tick-data["workbegin"])//(24*clock)+1)*(24*clock)
    for ctrl, row, stat, scheduled in zip(control, rows, raw, plan, strict=True):
        check(ctrl["slice"] == row["slice"] and ctrl["period_cycles"] == row["period_cycles"] == scheduled["period_cycles"],
              f"Active periods disagree: {entry['case']}/{row['slice']}")
        n = row["dma_budget.slots"]
        spacing = clock*row["period_cycles"]
        next_gate = gate+spacing*n
        check(n == scheduled["expected_slots"] > 0 and tick < gate <= ctrl["end_tick"] and
              next_gate-spacing <= ctrl["end_tick"] < next_gate, f"Carried gate event mismatch: {entry['case']}/{row['slice']}")
        for j, media in enumerate(("isp", "display")):
            epoch = data["stream_start"][j][-1]
            actual = row[f"stream{j}.rasterLines"]
            expected = ((ctrl["end_tick"]-epoch)*81_000//10**12) - ((tick-epoch)*81_000//10**12)
            check(actual == expected, f"Video period count mismatch: {entry['case']}/{row['slice']}/{media}")
            row[f"{media}_raster_lines"] = actual
        t, o, f, a = (row[f"dma_budget.mediaGuard{k}"] for k in ("Triggers", "Overrides", "FromNpu", "OverAging"))
        check(0 <= f <= o <= t <= row["dma_budget.grants"] and 0 <= a <= o and (entry["policy"] == "guard1024" or t == 0),
              f"Media guard counters disagree: {entry['case']}/{row['slice']}")
        row.update(ctrl, slots=n, grants=row["dma_budget.grants"], first_slot_tick=gate, carried_next_slot_tick=next_gate,
                   max_gap0_us_to_here=stat[GAPS[0]]/1e6, max_gap1_us_to_here=stat[GAPS[1]]/1e6)
        gate, tick = next_gate, ctrl["end_tick"]


def controller_counts(rows):
    return dict(up_signals=sum(r["signal"] == "U" for r in rows), down_signals=sum(r["signal"] == "D" for r in rows),
                **{key: sum(row[key] for row in rows) for key in EVENT_KEYS})


def compare(results):
    first, changes = [], []
    for phase, policy in product(PHASES, POLICIES):
        for left, right in (("confirm1", "confirm2"), ("confirm1", "fixed24"), ("fixed24", "confirm2")):
            old, new = (results[m, phase, policy] for m in (left, right))
            mode = dict(phase=phase, policy=policy, reference_mode=left, comparison_mode=right)
            pairs = list(zip(old["rows"], new["rows"], strict=True))
            decision = next((i for i, (a, b) in enumerate(pairs, 1) if a["next_period_cycles"] != b["next_period_cycles"]), None)
            active = next((i for i, (a, b) in enumerate(pairs, 1) if a["period_cycles"] != b["period_cycles"]), None)
            first_counter = next(((i, tuple(k for k in FIELDS if a[k] != b[k]))
                                  for i, (a, b) in enumerate(zip(old["raw"], new["raw"], strict=True), 1) if a != b), None)
            check((not active and (decision is None or decision == SLICES) and first_counter is None) or
                  (active and decision == active-1 and first_counter is not None and first_counter[0] >= active),
                  f"Deterministic counters diverged before the active schedule: {phase}/{policy}/{left}/{right}")
            row = dict(**mode, first_decision_slice=decision, first_effective_slice=active,
                       first_different_counter_slice=first_counter[0] if first_counter else "",
                       first_different_counters=len(first_counter[1]) if first_counter else 0,
                       equal_prefix_slices=first_counter[0]-1 if first_counter else SLICES)
            if decision:
                for k in ("period_cycles", "next_period_cycles", "signal", "worst_core", "max_wait_ratio", "high_streak", "filtered_up"):
                    row[f"ref_{k}"], row[f"cmp_{k}"] = (r[k] for r in pairs[decision-1])
            else:
                row.update({f"{prefix}_{k}": "" for k in ("period_cycles", "next_period_cycles", "signal", "worst_core", "max_wait_ratio",
                                                               "high_streak", "filtered_up") for prefix in ("ref", "cmp")})
            first.append(row)
            for name, _, _ in WINDOWS:
                a, b = (r["windows"][name] for r in (old, new))
                n0, n1 = a["npu0_tiles"]+a["npu1_tiles"], b["npu0_tiles"]+b["npu1_tiles"]
                both = bool(a["passes"] and b["passes"] and old["result"]["passes"] and new["result"]["passes"])
                changes.append(dict(**mode, window=name, ref_pass=a["passes"], cmp_pass=b["passes"],
                                    ref_tiles=n0, cmp_tiles=n1, tile_delta=n1-n0, tile_pct_change_if_paired_pass=100*(n1-n0)/n0 if both and n0 else "",
                                    **{f"delta_{k}": b[k]-a[k] for k in ("slots", "grants", "min_ipc", "worst_slice_ipc", "npu0_tiles", "npu1_tiles",
                                                                         "isp_loss", "display_loss", "up_signals", "applied_up", "applied_down")}))
    return first, changes


def attempt_records(batch, entries):
    observations = []
    for entry in entries:
        for path in sorted((batch/"cases"/entry["case"]).glob("attempt-*")):
            status = (path/"status.txt").read_text(encoding="utf-8").strip()
            reason = ""
            if status != "exit_code=0":
                detail = [line.strip() for line in (path/"simulation.log").read_text(encoding="utf-8", errors="replace").splitlines()
                          if "Error:" in line or "fatal:" in line or "panic:" in line]
                reason = detail[-1] if detail else (path/"failure.txt").read_text(encoding="utf-8").strip()
            observations.append(dict(**labels(entry), attempt=path.name, status=status,
                                     accepted=int(path == Path(entry["run"])), reason=reason,
                                     start=(path/"started.txt").read_text().strip(), end=(path/"ended.txt").read_text().strip()))
    atomic_csv(batch/"attempts.csv", observations)


def audit(batch, references_only):
    audit_prior()
    entries = csv_rows(batch/"manifest.csv")
    matrix = {(row["mode"], row["phase"], row["policy"]) for row in entries}
    check(len(entries) == 12 and matrix == set(product(MODES, PHASES, POLICIES)), "Wrong Stage 3 matrix")
    audit_references(batch, entries)
    if references_only:
        return
    check(all(row["status"] == "complete" for row in entries), "All twelve simulations must finish before evaluation")
    attempt_records(batch, entries)
    denominator, calibration, baserows = baselines("original", CALIBRATION, BASE)
    results = {(row["mode"], row["phase"], row["policy"]): evaluate(row, Path(row["run"]), batch, denominator, calibration) for row in entries}
    first, changes = compare(results)
    all_values = list(results.values())
    for filename, key in (("results.csv", "result"), ("tracks.csv", "tracks"), ("conservation_summary.csv", "proof"),
                          ("conservation_details.csv", "proof_details"), ("outcomes.csv", "outcomes"), ("raster_phase.csv", "raster")):
        atomic_csv(batch/filename, [value[key] for value in all_values])
    for mode in MODES:
        atomic_csv(batch/f"tracks-{mode}.csv", [value["tracks"] for key, value in results.items() if key[0] == mode])
    choices = [(value["result"]["mode"], row) for value in all_values for row in value["endpoints"]]
    atomic_csv(batch/"endpoint_states.csv", [dict(mode=mode, **row) for mode, row in choices])
    atomic_csv(batch/"baseline_controls.csv", baserows)
    atomic_csv(batch/"windows.csv", [row for value in all_values for row in value["windows"].values()])
    atomic_csv(batch/"first_difference.csv", first)
    atomic_csv(batch/"effects.csv", changes)
    loss = [r for value in all_values for r in value["losses"]]
    if loss:
        atomic_csv(batch/"loss_events.csv", loss)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--references-only", action="store_true")
    args = parser.parse_args()
    audit(args.batch.resolve(), args.references_only)
