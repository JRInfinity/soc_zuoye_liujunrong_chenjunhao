"""Check replay identity and report the fixed-track controls."""

import argparse
from itertools import product
from pathlib import Path

from check_run import l1d_read_sample
from dram_forensics import ARCHIVED_DIAGONAL, CLOSED, GUARD_ROOT, TARGETS
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info
from media_crossover_report import configuration
from media_guard import Case
from media_guard_metrics import CORES, GUARD, collect
from scale_metrics import check, integer, stats_at


def load_plan(path):
    return [{key: int(value) for key, value in row.items()} for row in csv_rows(path)]


def complete_cases(batch, stage):
    rows = csv_rows(batch / f"{stage}_manifest.csv")
    check(rows and all(row["status"] == "complete" and successful(Path(row["run"])) for row in rows),
          f"Incomplete {stage} runs in {batch}")
    return {row["case"]: Path(row["run"]) for row in rows}


def compare_replay(run, reference, count):
    observed, old = info(run), info(reference)
    fields = ("workbegin", "workbegin_ticks", "roi_start", "stream_start", "binaries", "cpu_count", "npu_count",
              "npu_start_ticks", "dma_policy", "stream_types", "clock_period_ticks", "budget_period")
    check(all(observed[key] == old[key] for key in fields) and not observed["feedback"] and
          observed["roi_end"] - observed["roi_start"] == count * SLICE_TICKS, f"Replay setup mismatch: {run}")
    if observed["roi_end"] == old["roi_end"]:
        check(observed["stream_end"] == old["stream_end"], f"Replay end state mismatch: {run}")
    counters = tuple(f"system.dma_budget.{key}" for key in ("slots", "grants", "agedGrants", "npuRoundRobinReassignments",
                                                           *(f"mediaGuard{x}" for x in GUARD)))
    counters += tuple(f"system.{source}.{field}" for source, metrics in (
        *[(core, ("numCycles", "commitStats0.numInsts")) for core in CORES],
        *[(f"npu{i}", ("completedTiles", "newRequests", "readRequests", "writeRequests", "readResponses", "writeResponses",
                        "rejected", "retries")) for i in range(2)],
        *[(f"stream{i}", ("rasterLines", "deliveredLines", "overflowLines", "underflowLines", "newRequests",
                           "issuedBytes", "responseBytes", "rejected", "retries")) for i in range(2)]) for field in metrics)
    actual, original = stats_at(run, observed), stats_at(reference, old)
    check(len(actual) == count and len(original) >= count, f"Incomplete replay interval data: {run}")
    for index, (a, b) in enumerate(zip(actual, original), 1):
        check(a["simTicks"] == b["simTicks"] and all(integer(a, key) == integer(b, key) for key in counters) and
              all(l1d_read_sample(a, core) == l1d_read_sample(b, core) for core in CORES),
              f"Replay counters diverged in interval {index}: {run}")
    return len(counters) + 2 * len(CORES)


def stream_events(run, line):
    prefix = f"STREAM_LINE source=system.stream1 line={line} "
    with (run / "simulation.log").open(encoding="utf-8") as log:
        return [dict(token.split("=", 1) for token in record.split()[1:]) for record in log if record.startswith(prefix)]


def prefix_audit(run, target):
    fields = compare_replay(run, target.reference, target.intervals)
    data, old = info(run), info(target.reference)
    check(data["replay_periods"] == old["replay_periods"][:target.intervals], f"Wrong prefix track: {run}")
    cfg, before = configuration(run), configuration(target.reference)
    for section in cfg.sections():
        ignored = {"media_guard_tail"} if section == "system.dma_budget" else set()
        check({k: v for k, v in cfg[section].items() if k not in ignored} ==
              {k: v for k, v in before[section].items() if k not in ignored}, f"Prefix config changed {section}: {run}")
    check(cfg["system.dma_budget"].getint("media_guard_tail", fallback=0) == 0, f"Guard enabled: {run}")
    events = stream_events(run, target.line)
    check(events and events == stream_events(target.reference, target.line), f"Target row timeline differs: {run}")
    raster = [event for event in events if event["event"] in ("consume", "underflow")]
    check(len(raster) == 1 and int(raster[0]["tick"]) == target.deadline, f"Wrong raster deadline: {run}")
    tail = {}
    for name in ("grant", "accept", "response"):
        relevant = [event for event in events if event["event"] == name and int(event["offset"]) == 5696]
        check(len(relevant) == 1, f"Ambiguous last fragment {name}: {run}")
        tail[name] = int(relevant[0]["tick"])
    check(tail["accept"] == target.accept and tail["grant"] <= tail["accept"] < tail["response"], f"Bad timing: {run}")
    return fields, events, raster[0], tail


def csv_summary(report, track, label):
    cols = ("min_ipc", "worst_100us_ipc", "cpu0_ratio", "cpu1_ratio", "cpu2_ratio", "cpu3_ratio", "npu0_tiles", "npu1_tiles",
            "tiles_s", "npu0_empty_100us", "npu1_empty_100us", "npu0_max_gap_us", "npu1_max_gap_us", "isp_loss",
            "display_loss", "slots", "grants", "guard_Triggers", "guard_Overrides", "guard_FromNpu", "guard_OverAging", "passes", "run")
    return dict(case=label, tape=track, fps=report["fps"], variant=report["variant"], origin=report["origin"],
                **{col: report[col] for col in cols})


def contrast(batch, manifest):
    plans = {tape: load_plan(batch / f"feedback_{tape}_track.csv") for tape in CLOSED}
    summary, interval_file, diagonal = {}, {}, []
    for tape, variant in product(CLOSED, repeat=2):
        case = f"f90-{variant}-on-{tape}"
        new = (variant, tape) != ("service4", "service4")
        run = manifest[case] if new else ARCHIVED_DIAGONAL
        row = collect(batch, Case("open", 90, "original", variant), run, new, plans[tape])
        summary[tape, variant] = csv_summary(row, tape, case)
        interval_file[tape, variant] = csv_rows(run / ("guard_intervals.csv" if new else "crossover_intervals.csv"))
        if tape == variant:
            count = compare_replay(run, CLOSED[variant], 170)
            diagonal.append(dict(case=case, intervals=170, fields=count, archive=str(CLOSED[variant]), replay=str(run)))
        else:
            for section, ignored in (("system.dma_budget", {"media_guard_tail"}), ("system.membus", set()),
                                     ("system.mem_ctrl", set()), ("system.mem_ctrl.dram", set())):
                base_cfg, measured = (configuration(path)[section] for path in (CLOSED[variant], run))
                check({k: v for k, v in base_cfg.items() if k not in ignored} ==
                      {k: v for k, v in measured.items() if k not in ignored}, f"Unexpected {section} change: {run}")
    for tape in CLOSED:
        a, b = (interval_file[tape, variant] for variant in CLOSED)
        check([int(row["slots"]) for row in a] == [int(row["slots"]) for row in b], f"Replay slot mismatch: {tape}")
    atomic_csv(batch / "feedback_cross.csv", list(summary.values()))
    atomic_csv(batch / "feedback_diagonal.csv", diagonal)

    pairs = list(zip(*(info(path)["feedback"] for path in CLOSED.values())))
    first = {field: next((index for index, (a, b) in enumerate(pairs, 1) if a[field] != b[field]), None)
             for field in ("core_wait_ratios", "period_cycles", "next_period_cycles")}
    overrides = {tape: [int(row["slice"]) for row in interval_file[tape, "g512"] if int(row["guard_Overrides"])]
                 for tape in CLOSED}
    relevant = sorted({index for index in (*first.values(), *(i for intervals in overrides.values() for i in intervals))
                       if index is not None})
    chronology = []
    for index in relevant:
        for tape, live in zip(CLOSED, pairs[index - 1]):
            guard_result = interval_file[tape, "g512"][index - 1]
            chronology.append(dict(slice=index, start_us=(index-1)*100, end_us=index*100, live=tape,
                                   max_wait_ratio=max(live["core_wait_ratios"]), live_period=live["period_cycles"],
                                   next_period=live["next_period_cycles"], guard_on_this_track=guard_result["guard_Overrides"],
                                   guard_from_npu=guard_result["guard_FromNpu"]))
    atomic_csv(batch / "feedback_chronology.csv", chronology)
    atomic_csv(batch / "feedback_firsts.csv", [dict(**first, first_guard_service4_track=min(overrides["service4"], default=None),
                                                    first_guard_g512_track=min(overrides["g512"], default=None))])

    totals = {key: int(row["npu0_tiles"]) + int(row["npu1_tiles"]) for key, row in summary.items()}
    same = [dict(fixed_tape=tape, service4_tiles=totals[tape, "service4"], g512_tiles=totals[tape, "g512"],
                 direct_delta=totals[tape, "g512"] - totals[tape, "service4"]) for tape in CLOSED]
    atomic_csv(batch / "feedback_decomposition.csv", same)


def aligned_rt(batch, manifest):
    plan = load_plan(GUARD_ROOT / "open_track.csv")
    rows = []
    for fps in (75, 90):
        case = f"f{fps}-align-rt"
        run = manifest[case]
        row = collect(batch, Case("open", fps, "align", "rt"), run, True, plan)
        check(row["slots"] == 404955, f"Wrong open budget: {run}")
        output = csv_summary(row, "75Hz-service4", case)
        output["isp_phase_ticks"] = row["isp_phase_ticks"]
        rows.append(output)
    atomic_csv(batch / "rt_aligned.csv", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    root = args.batch.resolve()
    manifest = complete_cases(root, "perf")
    contrast(root, manifest)
    aligned_rt(root, manifest)
