"""Validate Stage 1 and decompose phase-specific closed loop and replay effects."""

import argparse
from itertools import product
from pathlib import Path

from dram_forensics import command_from
from media_boundary import Case, SLICE_TICKS, atomic_csv, configuration as archive_config, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, blocks, remove_options, trace_slices, window_metrics
from media_generalization_metrics import CORES
from media_order_cross_metrics import FIELDS as CORE_COUNTERS
from media_order_cross_metrics import PER_TILE, SOURCES, cfg_equal, compare_diag, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_stage1 import BASE, CALIBRATION, EXPECTED, PHASES, POLICIES, SLICES, option, original
from scale_metrics import REGION, SNAP, check

HALF = SLICES//2
COMMON_CONFIG = ("system.clk_domain", "system.l2cache", "system.mem_ctrl", "system.mem_ctrl.dram", "system.membus")
IDENTITY = ("mode", "workbegin", "workbegin_ticks", "binaries", "cpu_count", "npu_count", "memory_channels", "stream_types",
            "roi_start", "roi_end", "roi_slices", "budget_period", "npu_start_ticks", "clock_period_ticks", "ticks_per_second",
            "wait_stats", "cause", "dma_policy")
WINDOWS = (("full", 0, SLICES), ("first17", 0, HALF), ("last17", HALF, SLICES))


def region_lines(run):
    with (run/"simulation.log").open(encoding="utf-8") as source:
        return [line.rstrip() for line in source if REGION.match(line)]


def ring_lines(run):
    with (run/"simulation.log").open(encoding="utf-8") as source:
        return [line.rstrip() for line in source if line.startswith(("DMA_STATE ", "DMA_SLOT "))]


def feedback_schedule(entry, run, data, raw, denominator):
    if entry["track"] == "live":
        controls, periods = trace_slices({**entry, "fps": 75, "cap": 68}, run, data, raw, denominator)
        return controls, periods
    return [], data["replay_periods"]


def validate(entry, run, batch):
    old = Path(entry["source"])
    actual, ref, base = info(run), info(old), info(BASE)
    check(successful(run) and all(actual[k] == ref[k] for k in IDENTITY) and same_cpu_pair(actual, base) and
          base["roi_end"] == actual["roi_end"] and base["roi_slices"] == SLICES and
          actual["roi_start"] - actual["workbegin"] == 50_000_000 and
          actual["clock_period_ticks"] == 1000 and actual["memory_channels"] == 1,
          f"Wrong run identity or CPU-only pairing: {run}")
    check([snap[-1] for snap in actual["stream_start"]] == [actual["workbegin"]+PHASES[entry["phase"]], actual["roi_start"]],
          f"Different raster epoch: {run}")
    check(len(region_lines(run)) == 4 and region_lines(run) == region_lines(old), f"DMA regions moved: {run}")
    a, b = configuration(run), configuration(old)
    guard = a["system.dma_budget"]
    policy = entry["policy"]
    if policy == "slack4":
        b["system.dma_budget"]["media_guard_tail"] = "0"
    check(cfg_equal(a, b) and guard.getint("media_guard_tail") == (1_024_000 if policy == "guard1024" else 0) and
          not guard.getboolean("npu_round_robin") and guard.getboolean("real_time") == (policy == "rt") and
          (policy == "rt" or guard.getint("service") == 4_000_000) and
          all(a[f"system.npu{i}"].getint("compute_cycles") == 256 for i in range(2)), f"Configuration changed beyond policy choice: {run}")
    b = configuration(BASE)
    check(all(dict(a[name]) == dict(b[name]) for name in COMMON_CONFIG), f"CPU-only hardware differs: {run}")
    if policy != "slack4":
        begin = actual["roi_start"]
        states, archived = snapshots(run), snapshots(old)
        check(actual["stream_start"] == ref["stream_start"] and all(states[n, begin] == archived[n, begin] for n in ("npu0", "npu1")),
              f"Different warmup for the same phase/policy: {run}")

    full, origin = command_from(run), command_from(old)
    ignored = ("--media-guard-tail",) if policy == "slack4" else ()
    if entry["track"] == "live":
        check(not actual["replay_periods"] and len(actual["feedback"]) == SLICES and option(full, "--feedback-max-period") == "68" and
              option(full, "--feedback-baseline") == str(CALIBRATION/"stats.txt"), f"Live control was modified: {run}")
    else:
        ignored += ("--feedback-baseline", "--feedback-max-period", "--replay-budget", "--budget-track")
        expected = (batch/"tracks"/f"{entry['phase']}-{entry['track']}.txt").read_text(encoding="ascii")
        check(not actual["feedback"] and "--feedback-baseline" not in full and "--replay-budget" not in full and
              option(full, "--budget-track") == expected == ",".join(map(str, actual["replay_periods"])), f"Different fixed tape: {run}")
    check(remove_options(full, ignored) == remove_options(origin, ignored), f"Other command arguments changed: {run}")
    return actual, ref, a


def diagonal(entry, run, batch):
    data, old, _ = validate(entry, run, batch)
    reference = Path(entry["source"])
    periods = data["replay_periods"]
    plan = list(opportunities(periods, data))
    compare_diag(run, reference, SLICES, plan, True)
    a, b = blocks(run), blocks(reference)
    check(a == b and ring_lines(run) == ring_lines(reference) and
          all(data[k] == old[k] for k in IDENTITY+ ("stream_start", "stream_end")), f"Additional counters or slot snapshots changed: {run}")
    check(a[-1]["system.dma_budget.slots"] == EXPECTED[entry["phase"], entry["track"]][1], f"Wrong fixed window: {run}")
    cfg = configuration(run)
    return dict(case=entry["case"], phase=entry["phase"], track=entry["track"], intervals=SLICES, core_fields=len(CORE_COUNTERS),
                fields_with_gap=len(FIELDS), all_counts_match=1, roi_timing_match=1, warmup_and_endpoint_match=1, delivery_match=1,
                command_config_match=int(cfg_equal(cfg, configuration(reference))), exit_code=0,
                expected_slots=entry["expected_slots"], actual_slots=a[-1]["system.dma_budget.slots"])


def read_manifest(batch):
    rows = csv_rows(batch/"manifest.csv")
    check(len(rows) == 14 and len({r["case"] for r in rows}) == 14, "Incorrect Stage 1 manifest")
    return rows


def audit_diagonals(batch, entries):
    rows = [e for e in entries if e["stage"] == "A"]
    check(len(rows) == 4 and all(e["status"] == "complete" for e in rows), "All four A cases must finish first")
    results = [diagonal(e, Path(e["run"]), batch) for e in rows]
    atomic_csv(batch/"a_audit.csv", results)
    print("A acceptance: 4 × 340 slices, 61 core counters + 2 no-progress gauges, exact trajectory and endpoints", flush=True)


def transport_slices(increments, proof, run):
    for source, obj in SOURCES.items():
        pending = proof[f"{source}_retain_start"]
        inflight = proof[f"{source}_inflight_start"]
        for row in increments:
            if source in ("isp", "display"):
                issued, answered = (row[f"{obj}.{k}"] for k in ("issuedBytes", "responseBytes"))
                check(issued % 64 == answered % 64 == 0, f"Partial DMA burst: {run} {source}")
                accepted, returned = issued//64, answered//64
            else:
                accepted, returned = (sum(row[f"{obj}.{d}{k}"] for d in ("read", "write")) for k in ("Requests", "Responses"))
            retained_delta = row[f"{obj}.newRequests"]-accepted
            check(retained_delta == row[f"{obj}.rejected"]-row[f"{obj}.retries"], f"Retry mismatch: {run} {source} slice {row['slice']}")
            pending += retained_delta
            inflight += accepted-returned
            check(0 <= pending <= 1 and 0 <= inflight <= 8, f"Transport state outside limits: {run} {source} slice {row['slice']}")
            row[f"{source}_retain_end"] = pending
            row[f"{source}_inflight_end"] = inflight
        check(pending == proof[f"{source}_retain_end"] and inflight == proof[f"{source}_inflight_end"], f"Wrong transport endpoint: {run} {source}")


def endpoints(entry, run, data):
    npu = snapshots(run)
    result = []
    for edge, time in (("start", "roi_start"), ("end", "roi_end")):
        tick = data[time]
        for i, media in enumerate(("isp", "display")):
            state = dict(zip(SNAP, data[f"stream_{edge}"][i], strict=True))
            result.append(dict(case=entry["case"], phase=entry["phase"], track=entry["track"], policy=entry["policy"],
                               edge=edge, tick=tick, device=media, **{k: state[k] for k in SNAP},
                               **{k: "" for k in ("computing", "fetching", "completed", "output_credits")}))
        for i in range(2):
            name = f"npu{i}"
            state = npu[name, tick]
            result.append(dict(case=entry["case"], phase=entry["phase"], track=entry["track"], policy=entry["policy"],
                               edge=edge, tick=tick, device=name, **{k: state.get(k, "") for k in SNAP},
                               **{k: state[k] for k in ("computing", "fetching", "completed", "output_credits")}))
    return result


def compact_start(entry, states):
    a = {r["device"]: r for r in states if r["edge"] == "start"}
    row = {k: entry[k] for k in ("case", "phase", "track", "policy")}
    for tag in ("isp", "display"):
        row.update({f"{tag}_{key}": a[tag][key] for key in ("queued", "ready", "buffered", "inflight", "retained", "raster")})
    for tag in ("npu0", "npu1"):
        row.update({f"{tag}_{key}": a[tag][key] for key in ("computing", "fetching", "completed", "output_credits", "inflight", "retained")})
    return row


def progress(increments):
    counts = [sum(row[f"{name}_ratio"] < .9 for name in CORES) for row in increments]
    return dict(low_slices=sum(n > 0 for n in counts), low_core_slices=sum(counts))


def longest_empty_slices(rows, field):
    gap = longest = 0
    for row in rows:
        gap = 0 if row[field] else gap+1
        longest = max(longest, gap)
    return longest


def evaluate(entry, run, batch, denominator):
    data, _, cfg = validate(entry, run, batch)
    raw = blocks(run)
    enriched = {**entry, "fps": 75, "cycles": 256, "isp_phase_ticks": PHASES[entry["phase"]]}
    controls, periods = feedback_schedule(enriched, run, data, raw, denominator)
    plan = list(opportunities(periods, data))
    check(len(periods) == SLICES and periods[0] == 24 and all(8 <= n <= 68 for n in periods), f"Stage 1 period bounds changed: {run}")
    _, proof, increments = point_metrics(enriched, run, {**data, "replay_periods": periods}, plan, SLICES, BASE)
    if entry["track"] != "live":
        check(proof["slots"] == EXPECTED[entry["phase"], entry["track"]][1], f"Different fixed slot count: {run}")
    for i, row in enumerate(increments):
        row.update(slots=row["dma_budget.slots"], grants=row["dma_budget.grants"],
                   isp_raster_lines=row["stream0.rasterLines"], display_raster_lines=row["stream1.rasterLines"],
                   max_gap0_us_to_here=raw[i][GAPS[0]]/1e6, max_gap1_us_to_here=raw[i][GAPS[1]]/1e6)
        trigger, override, from_npu, aging = (row[f"dma_budget.mediaGuard{k}"] for k in ("Triggers", "Overrides", "FromNpu", "OverAging"))
        check(0 <= from_npu <= override <= trigger <= row["grants"] and 0 <= aging <= override and
              (entry["policy"] == "guard1024" or trigger == 0), f"Invalid guard decisions: {run} slice {i+1}")
        if controls:
            other = controls[i]
            row.update(next_period_cycles=other["next_period_cycles"], max_wait_ratio=other["max_wait_ratio"],
                       max_wait_core=other["max_wait_core"], **{f"{core}_wait_ratio": other[f"{core}_wait_ratio"] for core in CORES})
    transport_slices(increments, proof, run)
    phase, _ = rasters(enriched, run, data, increments)
    losses = miss_rows(run, entry["case"], cfg, data, increments, periods)
    identity = {k: entry[k] for k in ("case", "phase", "track", "policy")}
    windows = {}
    for name, start, stop in WINDOWS:
        region = increments[start:stop]
        row = {**identity, "window": name, "start_us": start*100, "end_us": stop*100,
               **window_metrics(raw, denominator, increments, start, stop), **progress(region)}
        for tag, obj in SOURCES.items():
            row[f"{tag}_new_requests"] = sum(r[f"{obj}.newRequests"] for r in region)
            if tag in ("isp", "display"):
                row[f"{tag}_delivered"] = sum(r[f"{obj}.deliveredLines"] for r in region)
        for tag in ("npu0", "npu1"):
            row[f"{tag}_credit_delta"] = row[f"{tag}_new_requests"]-PER_TILE*row[f"{tag}_tiles"]
            row[f"{tag}_tiles_per_ms"] = row[f"{tag}_tiles"] * 10 / (stop-start)
            row[f"{tag}_max_empty_slices"] = longest_empty_slices(region, f"{tag}.completedTiles")
        row["total_tiles_per_ms"] = row["npu0_tiles_per_ms"] + row["npu1_tiles_per_ms"]
        for tag in ("isp", "display"):
            first_loss = next((e for e in losses if e["source"] == tag and start < e["interval"] <= stop), None)
            row[f"{tag}_first_loss_elapsed_us"] = first_loss["roi_elapsed_us"] if first_loss else ""
        check(row["grants"] == sum(row[f"{tag}_new_requests"] for tag in SOURCES) <= row["slots"], f"Window grants differ: {run} {name}")
        windows[name] = row
    full, pre, post = (windows[name] for name, _, _ in WINDOWS)
    check(full["isp_raster_lines"] == full["display_raster_lines"] == 2754 and
          len(losses) == full["isp_loss"]+full["display_loss"], f"Bad raster/delivery totals: {run}")
    for j in range(2):
        start, end = (dict(zip(SNAP, data[t][j], strict=True)) for t in ("stream_start", "stream_end"))
        check(all(raw[-1][f"system.stream{j}.{counter}"] == end[label]-start[label] for counter, label in
                  (("rasterLines", "raster"), ("deliveredLines", "delivered"), ("overflowLines", "overflow"), ("underflowLines", "underflow"))),
              f"Stream endpoint delivery or loss mismatch: {run} stream{j}")
    for k in ("slots", "grants", "isp_raster_lines", "display_raster_lines", "isp_delivered", "display_delivered", "isp_loss",
              "display_loss", "npu0_tiles", "npu1_tiles", "npu0_credit_delta", "npu1_credit_delta", "guard_overrides"):
        check(full[k] == pre[k]+post[k], f"Half-window accounting mismatch: {run} {k}")
    summary = identity | {k: full[k] for k in ("slots", "grants", *(f"{c}_ratio" for c in CORES), "min_ipc", "worst_slice_ipc", "low_slices",
                                           "low_core_slices", "npu0_tiles", "npu1_tiles")}
    summary.update(max_gap0_us=raw[-1][GAPS[0]]/1e6, max_gap1_us=raw[-1][GAPS[1]]/1e6,
                   **{k: full[k] for k in ("isp_loss", "display_loss", "guard_overrides")},
                   pre_slots=pre["slots"], pre_npu0=pre["npu0_tiles"], pre_npu1=pre["npu1_tiles"],
                   pre_isp_loss=pre["isp_loss"], pre_display_loss=pre["display_loss"], passes=full["passes"])
    state = endpoints(entry, run, data)
    compact_proof = {**identity, "intervals": len(increments), "slots": proof["slots"], "grants": proof["grants"], "idle": proof["idle"],
                     **{f"{tag}_requests": proof[f"{tag}_requests"] for tag in SOURCES},
                     **{k: proof[k] for k in ("npu0_unfinished_credit_delta", "npu1_unfinished_credit_delta", "npu_credit_delta")},
                     "isp_deadlines": full["isp_raster_lines"], "display_deadlines": full["display_raster_lines"],
                     "retry_inflight_match": 1, "window_boundary_match": 1}
    atomic_csv(run/"increments_100us.csv", increments)
    atomic_csv(run/"absolute_100us.csv", [dict(slice=i, absolute_tick=data["roi_start"]+r["simTicks"], **r) for i, r in enumerate(raw, 1)])
    if losses:
        atomic_csv(run/"loss_events.csv", losses)
    print(f"AUDIT {entry['case']} {full['npu0_tiles']}+{full['npu1_tiles']} tiles, {full['isp_loss']}/{full['display_loss']} losses, pass={full['passes']}", flush=True)
    return summary, windows, compact_proof, proof, state, compact_start(entry, state), phase, losses


def tiles(row):
    return row["npu0_tiles"]+row["npu1_tiles"]


def difference(before, after):
    return tiles(after)-tiles(before)


def conditional_pct(before, after):
    return 100*difference(before, after)/tiles(before) if before["passes"] and after["passes"] and tiles(before) else ""


def same_track_balance(a, b):
    check(a["slots"] == b["slots"], "Different slot total on the same fixed tape")
    signed = {k: b[k]-a[k] for k in ("grants", "isp_new_requests", "display_new_requests", "npu0_credit_delta", "npu1_credit_delta")}
    packet_delta = signed["grants"]-sum(v for k, v in signed.items() if k != "grants")
    check(packet_delta == PER_TILE*difference(a, b), "Same-track difference does not conserve 20 packets per tile")
    return signed


def decomposition(results):
    output, slack = [], []
    for phase in PHASES:
        for window, _, _ in WINDOWS:
            def get(track, policy):
                return results[phase, track, policy][1][window]
            rr, gr, rg, gg = (get(track, policy) for track, policy in product(POLICIES, POLICIES))
            for a, b in ((rr, gr), (rg, gg)):
                same_track_balance(a, b)
            order_r, order_g = difference(rr, gr), difference(rg, gg)
            tape_r, tape_g = difference(rr, rg), difference(gr, gg)
            diag = difference(rr, gg)
            check(diag == order_r+tape_g == tape_r+order_g and order_g-order_r == tape_g-tape_r,
                  f"Two decomposition orders do not close: {phase} {window}")
            output.append(dict(phase=phase, window=window, RT_on_RT=tiles(rr), G_on_RT=tiles(gr), RT_on_G=tiles(rg), G_on_G=tiles(gg),
                               diagonal_G_minus_RT=diag, order_on_RT=order_r, order_on_G=order_g, tape_for_RT=tape_r, tape_for_G=tape_g,
                               interaction=order_g-order_r, rt_tape_slots=rr["slots"], g_tape_slots=gg["slots"],
                               diagonal_pct_if_pass=conditional_pct(rr, gg), order_on_RT_pct_if_pass=conditional_pct(rr, gr),
                               order_on_G_pct_if_pass=conditional_pct(rg, gg), tape_for_RT_pct_if_pass=conditional_pct(rr, rg),
                               tape_for_G_pct_if_pass=conditional_pct(gr, gg), pass_RT_on_RT=rr["passes"], pass_G_on_RT=gr["passes"],
                               pass_RT_on_G=rg["passes"], pass_G_on_G=gg["passes"]))
            rt_s, g_s, s_live = (get(track, "slack4") for track in (*POLICIES, "live"))
            for track, control, guard, s in (("rt", rr, gr, rt_s), ("guard1024", rg, gg, g_s)):
                direct = difference(control, s) + difference(s, guard)
                check(direct == difference(control, guard), "S contrasts fail to close")
                same_track_balance(control, s)
                guard_requests = same_track_balance(s, guard)
                slack.append(dict(phase=phase, window=window, track=track, slots=s["slots"], rt_tiles=tiles(control), s_tiles=tiles(s),
                                  g_tiles=tiles(guard), S_minus_RT=difference(control, s), G_minus_S=difference(s, guard), G_minus_RT=direct,
                                  S_minus_RT_pct_if_pass=conditional_pct(control, s), G_minus_S_pct_if_pass=conditional_pct(s, guard),
                                  rt_pass=control["passes"], s_pass=s["passes"], g_pass=guard["passes"],
                                  s_isp_loss=s["isp_loss"], s_display_loss=s["display_loss"], g_guard_overrides=guard["guard_overrides"],
                                  s_live_slots=s_live["slots"], s_live_tiles=tiles(s_live), s_live_minus_s_fixed=difference(s, s_live),
                                  s_live_pass=s_live["passes"], s_live_isp_loss=s_live["isp_loss"], s_live_display_loss=s_live["display_loss"],
                                  **{f"G_minus_S_{k}": v for k, v in guard_requests.items()}))
    return output, slack


def feedback_comparison(batch):
    live = {entry["phase"]: Path(entry["run"]) for entry in read_manifest(batch) if entry["track"] == "live"}
    summary, rows = [], []
    for phase in PHASES:
        paths = {p: original(phase, p) for p in POLICIES} | {"slack4": live[phase]}
        logs = {policy: info(path)["feedback"] for policy, path in paths.items()}
        for policy, log in logs.items():
            for i, entry in enumerate(log, 1):
                ratios = entry["core_wait_ratios"]
                rows.append(dict(phase=phase, policy=policy, slice=i, end_us=i*100, period_cycles=entry["period_cycles"],
                                 next_period_cycles=entry["next_period_cycles"], max_wait_core=ratios.index(max(ratios)),
                                 **{f"{c}_wait_ratio": x for c, x in zip(CORES, ratios, strict=True)}))
        for policy in ("rt", "slack4"):
            pairs = list(zip(logs[policy], logs["guard1024"], strict=True))
            for field in ("core_wait_ratios", "next_period_cycles", "period_cycles"):
                instant = next((i for i, (a, b) in enumerate(pairs, 1) if a[field] != b[field]), None)
                if instant is None:
                    continue
                a, b = pairs[instant-1]
                summary.append(dict(phase=phase, from_policy=policy, to_policy="guard1024", first_change=field, slice=instant,
                                    slice_start_us=(instant-1)*100, slice_end_us=instant*100,
                                    from_period=a["period_cycles"], to_period=b["period_cycles"],
                                    from_next_period=a["next_period_cycles"], to_next_period=b["next_period_cycles"],
                                    from_max_wait_core=a["core_wait_ratios"].index(max(a["core_wait_ratios"])),
                                    to_max_wait_core=b["core_wait_ratios"].index(max(b["core_wait_ratios"])),
                                    from_max_wait=max(a["core_wait_ratios"]), to_max_wait=max(b["core_wait_ratios"])))
    atomic_csv(batch/"feedback_comparison.csv", summary)
    atomic_csv(batch/"closed_feedback_100us.csv", rows)


def cross_checks(batch, entries):
    def series(path):
        return [tuple(row[k] for k in ("slice", "period_cycles", "slots")) for row in csv_rows(path/"increments_100us.csv")]

    matrices = {(e["phase"], e["track"], e["policy"]): e for e in entries}
    rows = []
    for phase, track in product(PHASES, POLICIES):
        runs = [Path(matrices[phase, track, p]["run"]) for p in (*POLICIES, "slack4")]
        a, b, c = map(series, runs)
        check(len(a) == SLICES and a == b == c, f"Fixed opportunity series differs: {phase}/{track}")
        rows.append(dict(phase=phase, track=track, compared_runs=3, matching_slices=len(a), exact=1))
    atomic_csv(batch/"slot_matches.csv", rows)

    rows = []
    trigger = "system.dma_budget.mediaGuardTriggers"
    for track in (*POLICIES, "live"):
        s = matrices["half", track, "slack4"]
        g = matrices["half", "guard1024" if track == "live" else track, "guard1024"]
        a, b = (csv_rows(Path(e["run"])/"absolute_100us.csv") for e in (s, g))
        check(len(a) == len(b) == SLICES and all(x.keys() == y.keys() and all(x[k] == y[k] for k in x if k != trigger)
              for x, y in zip(a, b, strict=True)), f"Half-phase guard changed nontrigger counters: {track}")
        changed = [i for i, (x, y) in enumerate(zip(a, b, strict=True), 1) if x[trigger] != y[trigger]]
        rows.append(dict(slack4_case=s["case"], guard_case=g["case"], slices=SLICES, all_nontrigger_counters_match=1,
                         different_trigger_slices=len(changed), first_trigger_difference=changed[0] if changed else ""))
    atomic_csv(batch/"half_slack_guard_audit.csv", rows)


def audit(batch, a_only):
    entries = read_manifest(batch)
    archive_config(BASE, Case(75, 0, "", SLICES))
    archive_config(CALIBRATION, Case(75, 0, "", 20))
    audit_diagonals(batch, entries)
    if a_only:
        return
    check(all(row["status"] == "complete" for row in entries), "All 14 attempts must finish successfully")
    baseline = blocks(BASE, baseline=True)
    results = {}
    for entry in entries:
        key = tuple(entry[k] for k in ("phase", "track", "policy"))
        check(key not in results, f"Duplicate condition: {key}")
        results[key] = evaluate(entry, Path(entry["run"]), batch, baseline)
    values = list(results.values())
    for phase in PHASES:
        s = [item[5] for item in values if item[0]["phase"] == phase and item[0]["policy"] == "slack4"]
        check(len(s) == 3 and all({k: v for k, v in row.items() if k not in ("case", "track")} ==
              {k: v for k, v in s[0].items() if k not in ("case", "track")} for row in s), f"Same-policy warmup changed with track: {phase}")
    r, s = decomposition(results)
    for file, rows in (("results.csv", [item[0] for item in values]), ("windows.csv", [w for item in values for w in item[1].values()]),
                       ("conservation_summary.csv", [item[2] for item in values]), ("conservation_details.csv", [item[3] for item in values]),
                       ("endpoint_states.csv", [state for item in values for state in item[4]]), ("initial_states.csv", [item[5] for item in values]),
                       ("raster_phase.csv", [item[6] for item in values]), ("decomposition.csv", r), ("slack_decomposition.csv", s)):
        atomic_csv(batch/file, rows)
    losses = [event for item in values for event in item[7]]
    if losses:
        atomic_csv(batch/"loss_events.csv", losses)
    feedback_comparison(batch)
    cross_checks(batch, entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--a-only", action="store_true")
    args = parser.parse_args()
    audit(args.batch.resolve(), args.a_only)
