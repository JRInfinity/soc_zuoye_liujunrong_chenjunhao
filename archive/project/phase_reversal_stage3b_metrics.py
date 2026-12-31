"""Audit fixed-trace replay, transport and outcomes independently of the permutation runner."""

import argparse
import hashlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from check_run import l1d_read_sample, read_stats
from dram_forensics import command_from
from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, blocks, remove_options, window_metrics
from media_generalization_metrics import CORES, CORE_FIELDS
from media_order_cross_metrics import SOURCES, cfg_equal, FIELDS as CORE_COUNTERS, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_common_warmup_metrics import replay_waits
from phase_reversal_stage1 import SLICES, option
from phase_reversal_stage1_metrics import IDENTITY, WINDOWS, endpoints, longest_empty_slices, progress, region_lines, ring_lines, same_track_balance, transport_slices
from phase_reversal_stage2_metrics import iter_short, media_occupancy, validate_hardware
from phase_reversal_stage3b import CONFIG, CONTROLS, EXPECTED_HASH, PLOT_CASE, REMOVED, STEP_NS, hash_ascii
from phase_reversal_stage4a import DEADLINES
from phase_reversal_stage4a_metrics import feedback_rows, join_counters
from scale_metrics import SNAP, check


LABELS = ("case", "source_case", "control", "fps", "cycles", "phase", "seed_index", "policy")
RESULT_FIELDS = ("slots", "grants", *(f"{c}_ratio" for c in CORES), "min_ipc", "worst_slice_ipc", "low_slices", "low_core_slices",
                 "npu0_tiles", "npu1_tiles", "isp_loss", "display_loss", "guard_overrides", "passes")


def labels(row):
    return {k: row[k] for k in LABELS}


def elapsed(start, end):
    return int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()) if start and end else ""


@lru_cache(maxsize=10)
def baseline(cal, base):
    ca, ba = info(cal), info(base)
    check(successful(cal) and successful(base) and same_cpu_pair(ca, ba) and ca["roi_slices"] == 20 and ba["roi_slices"] == SLICES and
          all(not any(s) for d in (ca, ba) for s in (*d["stream_start"], *d["stream_end"])) and
          all(not d["feedback"] and not d["replay_periods"] for d in (ca, ba)), f"Unpaired or active CPU-only controls: {base}")
    validate_hardware(configuration(cal), configuration(base))
    long = blocks(base, baseline=True)
    prefix = list(iter_short(cal))
    check(len(prefix) == 20 and all(int(a[k]) == b[k] for a, b in zip(prefix, long[:20], strict=True) for k in ("simTicks", *CORE_FIELDS)),
          f"CPU-only 2 ms differs from 34 ms prefix: {base}")
    tail = read_stats(cal / "stats.txt")
    refs = [delay / count for delay, count in (l1d_read_sample(tail, c) for c in CORES)]
    return long, refs


def validate(batch, entry):
    run, source, ca, ba = (Path(entry[k]) for k in ("run", "source", "calibration", "baseline"))
    data, ref = info(run), info(source)
    cfg, old = configuration(run), configuration(source)
    cmd, original = command_from(run), command_from(source)
    check(successful(run) and cfg_equal(cfg, old) and cmd[0] == original[0] and cmd[2] == str(batch / CONFIG) and
          remove_options(cmd[3:], REMOVED) == remove_options(original[3:], REMOVED) and
          all(key not in cmd for key in REMOVED if key != "--budget-track") and
          (run / "cwd.txt").read_bytes() == (source / "cwd.txt").read_bytes(), f"Changed replay configuration, workload or cwd: {run}")
    for p in (ca, ba):
        validate_hardware(cfg, configuration(p))
    check(all(data[k] == ref[k] for k in IDENTITY) and same_cpu_pair(data, info(ca)) and same_cpu_pair(data, info(ba)) and
          data["cause"] == "simulate() limit reached" and not data["feedback"] and len(ref["feedback"]) == SLICES and
          data["roi_start"]-data["workbegin"] == 50_000_000 and data["roi_end"]-data["roi_start"] == SLICES*SLICE_TICKS and
          [v[-1] for v in data["stream_start"]] == [data["workbegin"]+int(entry["isp_delay_ps"]), data["roi_start"]] and
          len(region_lines(run)) == 4 and region_lines(run) == region_lines(source), f"Changed CPU/media epochs, addresses or ROI: {run}")
    check(data["stream_start"] == ref["stream_start"] and
          [s for s in ring_lines(run) if f"tick={data['roi_start']} " in s] ==
          [s for s in ring_lines(source) if f"tick={ref['roi_start']} " in s], f"Strategy-native warmup differs: {run}")
    check(data["clock_period_ticks"] == 1000 and data["clock_period_ticks"] == int(cfg["system.clk_domain"]["clock"]) and
          data["workbegin"] % data["clock_period_ticks"] == 0 and
          data["cpu_count"] == 4 and data["npu_count"] == 2 and data["memory_channels"] == 1 and
          all(cfg[f"system.stream{i}"].getint("fps") == int(entry["fps"]) and
              cfg[f"system.npu{i}"].getint("compute_cycles") == int(entry["cycles"]) for i in range(2)), f"Wrong actual replay topology: {run}")
    tape = batch / "tracks" / f"{entry['case']}.txt"
    periods = data["replay_periods"]
    check(len(periods) == SLICES and periods[0] == 24 and all(8 <= p <= int(entry["cap"]) and p % 4 == 0 for p in periods) and
          hash_ascii(periods) == entry["permuted_sha256"] == hashlib.sha256(tape.read_bytes()).hexdigest() and
          tape.read_text(encoding="ascii") == option(cmd, "--budget-track"), f"Runtime replay does not match frozen input: {run}")
    return data, ref, cfg


def exact_self(entry, run, data, prior, raw, old, pairs):
    source = Path(entry["source"])
    p = data["replay_periods"]
    check(len(CORE_COUNTERS) == 61 and len(FIELDS) == 63 and len(raw) == len(old) == SLICES and
          p == [q["period_cycles"] for q in prior["feedback"]], f"Self source periods or key set mismatch: {run}")
    for i, (a, b) in enumerate(zip(raw, old, strict=True), 1):
        changed = [key for key in FIELDS if a[key] != b[key]]
        check(not changed, f"Self {run.name} vs {source}, first different segment {i}: {[(k, a[k], b[k]) for k in changed[:6]]}")
    check(snapshots(run) == snapshots(source) and ring_lines(run) == ring_lines(source) and
          all(data[f"stream_{edge}"] == prior[f"stream_{edge}"] for edge in ("start", "end")), f"Self DMA/endpoints differ: {run}")
    losses = lambda path: [line for line in (path / "simulation.log").read_text(encoding="utf-8").splitlines()
                           if line.startswith("STREAM_LINE ")]
    check(losses(run) == losses(source), f"Self raster loss log differs: {run}")
    _, wait = pairs
    reconstructed = feedback_rows(dict(entry, mode="confirm2"), prior, old, wait)
    check([r["period_cycles"] for r in reconstructed] == p, f"Historical C2 feedback would select a different replay input: {run}")
    return dict(**labels(entry), matched_slices=SLICES, core_fields=len(CORE_COUNTERS), total_fields=len(FIELDS),
                matched_stat_values=len(FIELDS)*SLICES, periods_exact=1, source_feedback_reconstructed=1, config_exact=1,
                npu_endpoints_exact=1, media_endpoints_and_delivery_exact=1, loss_log_exact=1, exit_code=0,
                all_equal=1, source_attempt=str(source), source_started=(source / "started.txt").read_text().strip(),
                source_ended=(source / "ended.txt").read_text().strip(), started=entry["started"], ended=entry["ended"])


def gate_self(batch, entry):
    run, source, cal, base = (Path(entry[k]) for k in ("run", "source", "calibration", "baseline"))
    data, prior, _ = validate(batch, entry)
    result = exact_self(entry, run, data, prior, blocks(run), blocks(source), baseline(cal, base))
    out = batch / "self_gate"
    out.mkdir(exist_ok=True)
    atomic_csv(out / f"{entry['case']}.csv", [result])
    print(f"SELF VERIFIED: {entry['source_case']} ({SLICES} × {len(FIELDS)} values)", flush=True)


def timeline(batch, entry, data, prior, raw, rows):
    tape = csv_rows(batch / "tracks" / f"{entry['case']}.csv")
    source_tape = csv_rows(batch / "tracks" / f"{entry['source_case']}-self.csv")
    carried, rel = ("due_ns", "next_due_ns"), data["roi_start"]
    order = [int(t["source_slice"]) for t in tape]
    check(sorted(order) == list(range(1, SLICES+1)) and order[0] == 1 and order[-1] == SLICES,
          f"Bad measured source permutation: {entry['case']}")
    joint = Counter()
    for row, encoded, j, stat in zip(rows, tape, order, raw, strict=True):
        chosen = source_tape[j-1]
        cutoff = rel + row["slice"]*SLICE_TICKS
        prior_end = cutoff-SLICE_TICKS
        due = (row["first_slot_tick"]-prior_end)//1000
        tail = (row["carried_next_slot_tick"]-cutoff)//1000
        check(cutoff == rel+stat["simTicks"] and row["period_cycles"] == int(chosen["period_cycles"]) == int(encoded["period_cycles"]) and
              row["slots"] == int(encoded["slots"]) == int(chosen["slots"]) and
              (due, tail) == tuple(int(encoded[k]) for k in carried) == tuple(int(chosen[k]) for k in carried),
              f"Actual slot increments or carry disagree with the selected edge: {entry['case']}/{row['slice']}")
        joint[row["period_cycles"], row["slots"]] += 1
        row.update(source_slice=j, due_ns=due, next_due_ns=tail)
    check(joint == Counter((int(r["period_cycles"]), int(r["slots"])) for r in source_tape), f"Joint period/slot histogram changed: {entry['case']}")
    strict = entry["control"] == "strict"
    if strict:
        p, q = data["replay_periods"], [x["period_cycles"] for x in prior["feedback"]]
        check(Counter(zip([24, *p[:-1]], p)) == Counter(zip([24, *q[:-1]], q)), f"Strict adjacency changed: {entry['case']}")
    slots = [row["slots"] for row in rows]
    changes = sum(a != b["period_cycles"] for a,b in zip(data["replay_periods"], prior["feedback"], strict=True))
    first_ns = (rows[0]["first_slot_tick"]-data["roi_start"])//1000
    final_ns = (rows[-1]["carried_next_slot_tick"]-data["roi_end"])//1000
    check(sum(slots) == int(entry["total_slots"]) and changes == int(entry["periods_changed"]) and
          first_ns == int(entry["first_due_ns"]) == 16 and final_ns == int(entry["final_due_ns"]), f"Total/time endpoints differ: {entry['case']}")
    return dict(**labels(entry), permuted_sha256=entry["permuted_sha256"], actual_slots_sha256=hash_ascii(slots),
                total_slots=sum(slots), periods_changed=changes, first_slot_offset_ns=first_ns, final_due_ns=final_ns,
                first_slot_basis="event recurrence and measured slice totals", same_joint_histogram=1,
                same_adjacent_period_histogram=1 if strict or entry["control"] == "self" else "",
                first_last_fixed=1, per_slice_events_checked=SLICES, exact_total=1, feedback_off=1, cfg_and_start_exact=1,
                max_period_jump=entry["max_period_jump"], started=entry["started"], ended=entry["ended"],
                wall_seconds=elapsed(entry["started"], entry["ended"]))


def window_rows(entry, raw, denom, rows, lost):
    result = {}
    for kind, start, end in WINDOWS:
        subset = rows[start:end]
        window = dict(**labels(entry), window=kind, start_us=start*100, end_us=end*100,
                      **window_metrics(raw, denom, rows, start, end), **progress(subset))
        for name, obj in SOURCES.items():
            window[f"{name}_new_requests"] = sum(r[f"{obj}.newRequests"] for r in subset)
        for tag, obj in (("isp", "stream0"), ("display", "stream1")):
            window[f"{tag}_delivered"] = sum(r[f"{obj}.deliveredLines"] for r in subset)
            window[f"{tag}_first_loss_us"] = next((r["roi_elapsed_us"] for r in lost if r["source"] == tag and start < r["interval"] <= end), "")
        for n in range(2):
            name = f"npu{n}"
            window[f"{name}_credit_delta"] = window[f"{name}_new_requests"] - 20*window[f"{name}_tiles"]
            window[f"{name}_gap_lower_us"] = 100*longest_empty_slices(subset, f"{name}.completedTiles")
            window[f"{name}_max_gap_us"] = raw[end-1][GAPS[n]]/1e6 if start == 0 else ""
        check(window["grants"] == sum(window[f"{s}_new_requests"] for s in SOURCES), f"Window request conservation failure: {entry['case']}/{kind}")
        result[kind] = window
    for k in ("slots", "grants", "isp_raster_lines", "display_raster_lines", "isp_delivered", "display_delivered", "isp_loss", "display_loss",
              "npu0_tiles", "npu1_tiles", "npu0_credit_delta", "npu1_credit_delta", "guard_overrides"):
        check(result["full"][k] == result["first17"][k] + result["last17"][k], f"Window boundary changed {k}: {entry['case']}")
    return result


def evaluate(batch, entry):
    run, source, ca, ba = (Path(entry[k]) for k in ("run", "source", "calibration", "baseline"))
    data, prior, cfg = validate(batch, entry)
    raw = blocks(run)
    denom, waits = baseline(ca, ba)
    control = replay_waits(data, raw, waits)
    periods = data["replay_periods"]
    plan = list(opportunities(periods, data))
    meta = dict(entry, track=entry["control"], isp_phase_ticks=entry["isp_delay_ps"])
    _, proof, rows = point_metrics(meta, run, data, plan, SLICES, ba)
    join_counters(meta, data, raw, control, plan, rows)
    transport_slices(rows, proof, run)
    media_occupancy(data, rows, run)
    schedule = timeline(batch, entry, data, prior, raw, rows)
    for i, stat in enumerate(raw):
        oldrow = raw[i-1] if i else {}
        check(all(stat[k] > oldrow.get(k, 0) for k in CORE_FIELDS) and
              all(stat[f"system.{c}.numCycles"] - oldrow.get(f"system.{c}.numCycles", 0) == 100_000 for c in CORES),
              f"CPU did not execute a full slice: {entry['case']}/{i+1}")
    raster = rasters(meta, run, data, rows)[0]
    if entry["phase"] == "quarter":
        check(all(abs(raster[f"nearest_{e}_ticks"]-raster["line_period_ticks"]/4) <= 1 for e in ("min", "max")), f"Non-quarter raster: {run}")
    lost = miss_rows(run, entry["case"], cfg, data, rows, periods)
    windows = window_rows(entry, raw, denom, rows, lost)
    full, pre = (windows[k] for k in ("full", "first17"))
    check((full["isp_raster_lines"], full["display_raster_lines"]) == DEADLINES[int(entry["fps"])] and
          len(lost) == full["isp_loss"] + full["display_loss"], f"Media loss or deadline accounting disagrees: {run}")
    for i in range(2):
        start, end = (dict(zip(SNAP, data[f"stream_{edge}"][i], strict=True)) for edge in ("start", "end"))
        check(all(raw[-1][f"system.stream{i}.{counter}"] == end[key]-start[key] for counter,key in
                  (("rasterLines", "raster"), ("deliveredLines", "delivered"), ("overflowLines", "overflow"), ("underflowLines", "underflow"))),
              f"Stream endpoint events differ: {run}/{i}")
    worst = min((r[f"{core}_ratio"], i, j) for i, r in enumerate(rows, 1) for j, core in enumerate(CORES))
    result = dict(**labels(entry), **{k: full[k] for k in RESULT_FIELDS}, max_gap0_us=full["npu0_max_gap_us"],
                  max_gap1_us=full["npu1_max_gap_us"], pre_slots=pre["slots"], pre_npu0=pre["npu0_tiles"], pre_npu1=pre["npu1_tiles"],
                  pre_isp_loss=pre["isp_loss"], pre_display_loss=pre["display_loss"],
                  slowest_core=min(range(4), key=lambda j: full[f"cpu{j}_ratio"]), worst_slice=worst[1], worst_slice_core=worst[2],
                  peak_period=max(periods), min_period=min(periods), scope=entry["scope"])
    conserve = dict(case=entry["case"], **{k: proof[k] for k in ("slots", "grants", "idle", *(f"{s}_requests" for s in SOURCES),
                    "npu0_unfinished_credit_delta", "npu1_unfinished_credit_delta", "npu_credit_delta")},
                    isp_deadlines=full["isp_raster_lines"], display_deadlines=full["display_raster_lines"], retry_and_inflight_match=1,
                    endpoint_credit_match=1, segments_checked=SLICES)
    receipt = None
    if entry["control"] == "self":
        receipt = exact_self(entry, run, data, prior, raw, blocks(source), (denom, waits))
        archived = next(r for r in csv_rows(Path(entry["archive"]) / "results.csv") if r["case"] == entry["source_case"])
        numerical = (*RESULT_FIELDS, "max_gap0_us", "max_gap1_us", "pre_slots", "pre_npu0", "pre_npu1", "pre_isp_loss", "pre_display_loss")
        check(all(float(result[k]) == float(archived[k]) for k in numerical), f"Self full summary differs from archived result: {run}")
        receipt["archived_summary_exact"] = 1
    dst = batch / "analysis" / entry["case"]
    dst.mkdir(parents=True, exist_ok=True)
    atomic_csv(dst / "absolute_100us.csv", [dict(slice=i, absolute_tick=data["roi_start"]+r["simTicks"], **r) for i, r in enumerate(raw, 1)])
    atomic_csv(dst / "increments_100us.csv", rows)
    print(f"AUDIT {entry['case']} slots={full['slots']} tiles={full['npu0_tiles']}+{full['npu1_tiles']} "
          f"IPC={full['min_ipc']:.6f} loss={full['isp_loss']}/{full['display_loss']} pass={full['passes']}", flush=True)
    return dict(result=result, conservation=conserve, schedule=schedule, proof=dict(**proof, source_case=entry["source_case"]),
                windows=windows, endpoints=endpoints(meta, run, data), raster=raster, losses=lost, receipt=receipt)


def compare(old, new, reused):
    bb, rr = old["result"], new["result"]
    a, b = old["windows"]["full"], new["windows"]["full"]
    conservation = same_track_balance(a, b)
    totals = [r["npu0_tiles"] + r["npu1_tiles"] for r in (bb, rr)]
    both = bool(a["passes"] and b["passes"])
    delta = totals[1]-totals[0]
    fields = ("npu0_tiles", "npu1_tiles", "min_ipc", "worst_slice_ipc", "low_slices", "low_core_slices", "max_gap0_us", "max_gap1_us", "isp_loss", "display_loss")
    return dict(**(labels(rr) | ({"case": f"{rr['source_case']}-strict", "control": "strict"} if reused else {})),
                reused_self=int(reused), equal_slots=a["slots"], self_tiles=totals[0], new_tiles=totals[1], delta_tiles=delta,
                self_pass=a["passes"], new_pass=b["passes"], both_pass=int(both), conditional_pct=100*delta/totals[0] if both else "",
                **{f"self_{k}": bb[k] for k in fields}, **{f"new_{k}": rr[k] for k in fields}, **{f"delta_{k}": rr[k]-bb[k] for k in fields},
                **{f"delta_{k}": v for k,v in conservation.items()})


def figure(batch, rows):
    result = []
    for control in CONTROLS:
        case = f"{PLOT_CASE}-{control}"
        source = csv_rows(batch / "analysis" / case / "increments_100us.csv")
        check(len(source) == SLICES, f"Missing figure segments: {case}")
        low = [sum(1 << i for i in range(4) if float(r[f"cpu{i}_ratio"]) < .9) for r in source]
        counts = [dict(slots=r["slots"], media=int(r["stream0.newRequests"])+int(r["stream1.newRequests"]),
                       npu0=r["npu0.completedTiles"], npu1=r["npu1.completedTiles"]) for r in source]
        line = dict(case=case, control=control, low_mask="".join(format(mask, "x") for mask in low),
                    **{key: "|".join(str(r[key]) for r in counts) for key in counts[0]})
        summary = next(r["result"] for r in rows if r["result"]["case"] == case)
        check(len(line["low_mask"]) == SLICES and sum(m!=0 for m in low) == summary["low_slices"] and
              sum(m.bit_count() for m in low) == summary["low_core_slices"], f"Figure masks disagree with IPC results: {case}")
        atomic_csv(batch / f"figure-{control}.csv", [line])
        result.append(line)
    atomic_csv(batch / "figure.csv", result)


def split(batch, name, rows, groups=14):
    atomic_csv(batch / f"{name}.csv", rows)
    for start in range(0, len(rows), groups):
        atomic_csv(batch / f"{name}-part{start//groups+1}.csv", rows[start:start+groups])


def export(batch, values, entries):
    for name in ("result", "conservation", "schedule"):
        split(batch, "results" if name == "result" else name, [v[name] for v in values])
    receipts = [v["receipt"] for v in values if v["receipt"]]
    check(len(receipts) == 20, "Wrong self receipt count")
    split(batch, "self_audit", receipts)
    index = {v["result"]["case"]: v for v in values}
    comparisons = [compare(index[f"{r['source_case']}-self"], v, False) for v in values if (r := v["result"])["control"] != "self"]
    for r in csv_rows(batch / "strict_reuse.csv"):
        parent = index[r["uses"]]
        comparisons.append(compare(parent, parent, True))
    count = [sum(r["control"] == mode for r in comparisons) for mode in ("shuffle", "strict")]
    check(count == [20, 20], "Wrong measured and reused comparison counts")
    split(batch, "comparisons", comparisons, 10)
    compact = [dict(**{k: r[k] for k in LABELS}, **{k: r[k] for k in ("reused_self", "equal_slots", "self_pass", "new_pass", "both_pass",
               "self_tiles", "new_tiles", "delta_tiles", "conditional_pct", "delta_min_ipc", "delta_worst_slice_ipc", "delta_low_slices",
               "delta_low_core_slices", "delta_max_gap0_us", "delta_max_gap1_us", "delta_isp_loss", "delta_display_loss")}) for r in comparisons]
    split(batch, "comparisons_compact", compact)
    for k in ("proof", "raster"):
        atomic_csv(batch / f"{k}.csv", [v[k] for v in values])
    atomic_csv(batch / "windows.csv", [w for v in values for w in v["windows"].values()])
    atomic_csv(batch / "endpoints.csv", [r for v in values for r in v["endpoints"]])
    losses = [r for v in values for r in v["losses"]]
    atomic_csv(batch / "loss_events.csv", losses, None if losses else ("case", "source", "index", "event", "raster_tick", "roi_elapsed_us", "interval"))
    attempts = []
    for entry in entries:
        for folder in sorted((batch / "cases" / entry["case"]).glob("attempt-*")):
            states = {k: (folder / f"{k}.txt").read_text().strip() if (folder / f"{k}.txt").is_file() else ""
                      for k in ("started", "ended", "status", "failure")}
            attempts.append(dict(case=entry["case"], attempt=folder.name, accepted=int(str(folder) == entry["run"]),
                                 **states, wall_seconds=elapsed(states["started"], states["ended"])))
    atomic_csv(batch / "attempts.csv", attempts)
    figure(batch, values)


def audit(batch, jobs, partial=False):
    entries = csv_rows(batch / "manifest.csv")
    hashes = (batch / "run_input_manifest.txt").read_bytes()
    check(len(entries) == 49 and (partial or all(r["status"] == "complete" for r in entries)) and hashlib.sha256(hashes).hexdigest() == EXPECTED_HASH,
          "Incomplete or unfrozen Stage 3B batch")
    if partial:
        entries = [r for r in entries if r["status"] == "complete"]
        check(entries, "No validated replay is available yet")
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        future = {pool.submit(evaluate, batch, entry): entry["case"] for entry in entries}
        values = {}
        for task in as_completed(future):
            values[future[task]] = task.result()
            atomic_csv(batch / "results-partial.csv", [v["result"] for v in values.values()])
    ordered = [values[r["case"]] for r in entries]
    if partial:
        pairs = [compare(values[f"{r['source_case']}-self"], value, False) for value in ordered
                 if (r := value["result"])["control"] != "self" and f"{r['source_case']}-self" in values]
        if pairs:
            atomic_csv(batch / "completed_comparisons_interim.csv", pairs)
        print(f"INTERIM audit of {len(ordered)} completed runs and {len(pairs)} completed pairs", flush=True)
        return
    export(batch, ordered, entries)
    print("ACCEPTED 49 replays, 20 self receipts, 11 unmodified strict aliases, and three predetermined figure traces", flush=True)


def accepted_attempt(batch, entry):
    path = next((p for p in sorted((batch / "cases" / entry["case"]).glob("attempt-*")) if successful(p)), None)
    return dict(entry, run=str(path), started=(path / "started.txt").read_text().strip(),
                ended=(path / "ended.txt").read_text().strip()) if path else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--self-case", help="Check a saved self attempt without dispatching new simulations")
    parser.add_argument("--measure-case", help="Run the complete audit on one saved attempt")
    parser.add_argument("--recover-selfs", action="store_true", help="Fill in missing gates for accepted self attempts")
    parser.add_argument("--partial", action="store_true", help="Audit completed cases only and write an interim comparison")
    parser.add_argument("--figure-only", action="store_true", help="Audit the three predetermined runs and export their plot inputs")
    args = parser.parse_args()
    batch = args.batch.resolve()
    if name := args.self_case or args.measure_case:
        entry = next(r for r in csv_rows(batch / "manifest.csv") if r["case"] == name)
        check(not args.self_case or entry["control"] == "self", "The self check requires a self arm")
        actual = accepted_attempt(batch, entry)
        check(actual is not None, f"No normally exited attempt for {name}")
        if args.self_case:
            gate_self(batch, actual)
        else:
            evaluate(batch, actual)
    elif args.recover_selfs:
        for entry in csv_rows(batch / "manifest.csv"):
            if entry["control"] == "self" and not (batch / "self_gate" / f"{entry['case']}.csv").exists():
                measured = accepted_attempt(batch, entry)
                if measured is not None:
                    gate_self(batch, measured)
    elif args.figure_only:
        entries = [r for r in csv_rows(batch / "manifest.csv") if r["source_case"] == PLOT_CASE]
        actual = [accepted_attempt(batch, r) for r in entries]
        check(len(actual) == 3 and all(actual), "Predetermined figure runs are not complete")
        values = [evaluate(batch, row) for row in actual]
        figure(batch, values)
    else:
        audit(batch, args.jobs, args.partial)
