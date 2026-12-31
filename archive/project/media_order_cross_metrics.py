"""Audit clock and request conservation, then separate ordering and tape effects."""

import argparse
import re
from collections import defaultdict
from functools import lru_cache
from mmap import ACCESS_READ, mmap
from pathlib import Path

from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_generalization_metrics import CORES, CORE_FIELDS, COUNTERS, ratio
from media_order_cross import POLICIES
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, check, integer

FIELDS = (*COUNTERS, *(f"system.npu{i}.selectedWrites" for i in range(2)))
MATCH = re.compile(rb"(?:\A|\n)(" + b"|".join(re.escape(key.encode()) for key in FIELDS) + rb")[ \t]+(\d+)")
DMA = re.compile(r"^DMA_STATE system\.(npu[01]) tick=(\d+) next_compute=(\d+) next_fetch=(\d+) "
                 r"total_completed=(\d+) in_flight=(\d+) retained=(\d+)$")
SLOT = re.compile(r"^DMA_SLOT system\.(npu[01]) tick=(\d+) slot=(\d+) "
                  r"(?:tile=free|tile=\d+ ready=\d+ ready_tick=\d+ issued=(\d+) responded=(\d+)(?: .*)?)$")
SOURCES = {"isp": "stream0", "display": "stream1", "npu0": "npu0", "npu1": "npu1"}
FRAGMENT_BYTES = 64
INPUT = 4
OUTPUT = 16
PER_TILE = INPUT + OUTPUT


@lru_cache(maxsize=None)
def blocks(path):
    result = {}
    with (path / "stats.txt").open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as contents:
        for raw, number in MATCH.findall(contents):
            key, value = raw.decode(), int(number)
            if key == "simTicks":
                block = {}
                result[value] = block
            block[key] = value
    count = info(path)["roi_slices"]
    check(sorted(result) == list(range(SLICE_TICKS, (count + 1) * SLICE_TICKS, SLICE_TICKS)),
          f"Incomplete absolute counters: {path}")
    return [result[key] for key in sorted(result)]


@lru_cache(maxsize=None)
def snapshots(path):
    result, slots = {}, defaultdict(dict)
    with (path / "simulation.log").open(encoding="utf-8") as log:
        for row in log:
            line = row.rstrip()
            if match := DMA.fullmatch(line):
                source, tick, computing, fetching, completed, inflight, retained = match.groups()
                result[source, int(tick)] = dict(computing=int(computing), fetching=int(fetching), completed=int(completed),
                                                inflight=int(inflight), retained=int(retained))
            elif match := SLOT.fullmatch(line):
                source, tick, index, issued, responded = match.groups()
                owner = slots[source, int(tick)]
                check(int(index) not in owner, f"Duplicate ring slot: {path}")
                owner[int(index)] = int(issued or 0), int(responded or 0)
    data = info(path)
    check(set(result) == {(npu, data[time]) for npu in ("npu0", "npu1") for time in ("roi_start", "roi_end")},
          f"Missing initial/final NPU state: {path}")
    for key, state in result.items():
        check(set(slots[key]) == {0, 1} and all(0 <= v[1] <= v[0] <= OUTPUT for v in slots[key].values()),
              f"Invalid output ring: {key} {path}")
        state["output_credits"] = sum(v[0] for v in slots[key].values())
    return result


def cfg_equal(a, b):
    return a.sections() == b.sections() and all(dict(a[name]) == dict(b[name]) for name in a.sections())


def check_config(entry, path, plan, base):
    actual, policy, tape = (info(run) for run in (path, Path(entry["policy_source"]), Path(entry["track_source"])))
    check(all(actual[key] == policy[key] for key in ("mode", "workbegin", "workbegin_ticks", "binaries", "cpu_count",
              "npu_count", "memory_channels", "stream_types", "stream_start", "roi_start", "roi_end", "roi_slices",
              "budget_period", "dma_policy", "npu_start_ticks", "clock_period_ticks", "ticks_per_second")),
          f"Replay changed policy or warmup: {path}")
    check(actual["cause"] == "simulate() limit reached" and actual["wait_stats"] and not actual["feedback"] and
          actual["replay_periods"] == [r["period_cycles"] for r in plan] ==
          [r["period_cycles"] for r in tape["feedback"]] and list(opportunities(actual["replay_periods"], actual)) == plan,
          f"Effective periods differ: {path}")
    cfg = configuration(path)
    check(cfg_equal(cfg, configuration(Path(entry["policy_source"]))), f"Replay changed config.ini: {path}")
    npu_count = int(entry["cycles"])
    budget = cfg["system.dma_budget"]
    guard = entry["policy"] == "guard1024"
    check(not budget.getboolean("npu_round_robin") and budget.getint("media_guard_tail", fallback=0) ==
          (1_024_000 if guard else 0) and (not guard or budget.getint("service") == 4_000_000), f"Wrong strategy: {path}")
    for i in range(2):
        npu, media = cfg[f"system.npu{i}"], cfg[f"system.stream{i}"]
        check([npu.getint(k) for k in ("compute_cycles", "pair_limit", "delay_x1_cycles", "max_in_flight", "output_ring_tiles")] ==
              [npu_count, 0, 0, 8, 64] and
              [media.getint(k) for k in ("phase", "fps", "width", "height", "pixel_bytes", "buffer_lines", "max_in_flight")] ==
              [0, int(entry["fps"]), 1920, 1080, 3, 3, 8],
              f"Wrong symmetric workload, phase or buffer size: {path}")
    for key in ("mode", "cpu_count", "npu_count", "memory_channels"):
        check(actual[key] == ({"mode": "performance", "cpu_count": 4, "npu_count": 2, "memory_channels": 1})[key],
              f"Wrong SoC shape: {path}")
    check(same_cpu_pair(actual, info(base)), f"Unpaired CPU-only run: {path}")
    check(all(len(counter) == len(FIELDS) for counter in blocks(path)), f"Missing replay audit counter: {path}")
    return actual


def same_cpu_pair(active, base):
    return base["mode"] == "cpu-only" and all(active[key] == base[key] for key in
           ("roi_start", "binaries", "workbegin_ticks", "clock_period_ticks", "cpu_count"))


def compare_denominators(fps, path34, path17):
    long, short = blocks(path34), blocks(path17)
    check(len(long) == 340 and len(short) == 170 and same_cpu_pair(info(path34), info(path17)),
          f"CPU-only reference window or workload changed: {path34}")
    different = [(i, key) for i, (a, b) in enumerate(zip(long[:170], short, strict=True), 1)
                 for key in CORE_FIELDS if integer(a, key) != integer(b, key)]
    return dict(fps=fps, compared_slices=170, cpu_fields=len(CORE_FIELDS), different_values=len(different),
                first_difference_slice=different[0][0] if different else "",
                first_difference_key=different[0][1] if different else "", reference17=str(path17), reference34=str(path34))


def compare_diag(path, old, count, plan, full):
    observed, reference = (info(run) for run in (path, old))
    check(all(observed[key] == reference[key] for key in ("stream_start", "roi_start", "npu_start_ticks", "binaries", "dma_policy")),
          f"Changed diagonal start: {path} vs {old}")
    if full:
        check(observed["stream_end"] == reference["stream_end"] and snapshots(path) == snapshots(old),
              f"Changed diagonal endpoint: {path} vs {old}")
    a, b = blocks(path)[:count], blocks(old)
    check(len(a) == len(b) == count and [control["period_cycles"] for control in reference["feedback"]] ==
          [row["period_cycles"] for row in plan[:count]], f"Wrong diagonal closed track: {path} vs {old}")
    for index, (x, y) in enumerate(zip(a, b, strict=True), 1):
        differences = [key for key in FIELDS if integer(x, key) != integer(y, key)]
        check(not differences, f"Diagonal differs at {path} slice {index}: {differences}")


def starting_state(entry, path, data):
    begin = data["roi_start"]
    npu = snapshots(path)
    measured = {f"{prefix}_{key}": value for prefix, values in (
        ("isp", dict(zip(SNAP, data["stream_start"][0], strict=True))),
        ("display", dict(zip(SNAP, data["stream_start"][1], strict=True))),
        ("npu0", npu["npu0", begin]), ("npu1", npu["npu1", begin])) for key, value in values.items()}
    return {k: entry[k] for k in ("case", "fps", "cycles", "track", "policy")} | {"roi_start_tick": begin} | measured


def point_metrics(entry, path, data, plan, count, base, end_reference=None):
    observed = blocks(path)[:count]
    denominator = blocks(base)
    ref_info = info(base)
    check(same_cpu_pair(data, ref_info) and len(observed) == len(denominator) == count and
          ref_info["roi_end"] - ref_info["roi_start"] == count * SLICE_TICKS, f"Wrong same-window denominator: {path}")
    begin = data["roi_start"]
    end = begin + count * SLICE_TICKS
    before = snapshots(path)
    npu_end = before if data["roi_end"] == end else snapshots(end_reference) if end_reference else None
    media_end = data["stream_end"] if data["roi_end"] == end else info(end_reference)["stream_end"] if end_reference else None
    cfg = configuration(path)
    base_cfg = configuration(base)
    for name in ("system.clk_domain", "system.l2cache", "system.mem_ctrl", "system.mem_ctrl.dram"):
        check(dict(cfg[name]) == dict(base_cfg[name]), f"Incompatible CPU-only {name}: {path}")
    last, last_base = {}, {}
    slices = []
    for i, (got, denom, scheduled) in enumerate(zip(observed, denominator, plan[:count], strict=True), 1):
        values = {k.removeprefix("system."): integer(got, k) - integer(last, k) for k in FIELDS[1:]}
        shares = sum(values[f"{s}.newRequests"] for s in SOURCES.values())
        slots, grants = (values[f"dma_budget.{k}"] for k in ("slots", "grants"))
        check(grants == shares and 0 <= grants <= slots == scheduled["expected_slots"], f"Slot or grant mismatch: {path}, {i}")
        check(data["replay_periods"][i-1] == scheduled["period_cycles"], f"Wrong active period: {path} slice {i}")
        slices.append(dict(slice=i, absolute_end_tick=begin+got["simTicks"], period_cycles=scheduled["period_cycles"], idle=slots-grants,
                           **values, **{f"{core}_ratio": ratio(got, denom, core, last, last_base) for core in CORES}))
        last, last_base = got, denom

    counts = {}
    for source, obj in SOURCES.items():
        get = lambda metric: integer(last, f"system.{obj}.{metric}")
        counts[f"{source}_requests"] = get("newRequests")
        counts[f"{source}_rejected"] = get("rejected")
        counts[f"{source}_retries"] = get("retries")
        selected, accepted, returned = get("newRequests"), 0, 0
        if obj.startswith("npu"):
            start = before[obj, begin]
            finish = npu_end[obj, end] if npu_end else None
            check(start["computing"] > 0, f"Warmup had not loaded the resident W: {path} {obj}")
            accepted = get("readRequests") + get("writeRequests")
            returned = get("readResponses") + get("writeResponses")
            written, done = get("selectedWrites"), get("completedTiles")
            input_delta, output_delta = selected - written - INPUT * done, written - OUTPUT * done
            check(input_delta + output_delta == selected - PER_TILE * done, f"Unfinished-credit mismatch: {path} {obj}")
            counts.update({f"{obj}_input_credit_delta": input_delta, f"{obj}_output_credit_delta": output_delta,
                           f"{obj}_unfinished_credit_delta": input_delta + output_delta,
                           f"{obj}_tiles": done, f"{obj}_input_partial_delta": "",
                           f"{obj}_output_credits_start": start["output_credits"],
                           f"{obj}_output_credits_end": finish["output_credits"] if finish else ""})
            if finish:
                check(done == finish["completed"] - start["completed"] and
                      output_delta == finish["output_credits"] - start["output_credits"],
                      f"Unfinished output credits disagree with the ring: {path} {obj}")
                partial = input_delta - INPUT * (finish["fetching"] - start["fetching"] - done)
                check(-3 <= partial <= 3, f"More than a partial input burst set remains: {path} {obj}")
                counts[f"{obj}_input_partial_delta"] = partial
        else:
            index = int(obj[-1])
            start = dict(zip(SNAP, data["stream_start"][index], strict=True))
            finish = dict(zip(SNAP, media_end[index], strict=True)) if media_end else None
            check(all(value % FRAGMENT_BYTES == 0 for value in
                      (get("issuedBytes"), get("responseBytes"), start["inflight"], start["retained"])),
                  f"Non-64B media DMA: {path} {source}")
            accepted, returned = get("issuedBytes") // FRAGMENT_BYTES, get("responseBytes") // FRAGMENT_BYTES
            start["inflight"] //= FRAGMENT_BYTES
            start["retained"] //= FRAGMENT_BYTES
            if finish:
                check(finish["inflight"] % FRAGMENT_BYTES == finish["retained"] % FRAGMENT_BYTES == 0 and
                      selected == finish["grants"] - start["grants"] and
                      FRAGMENT_BYTES * accepted == finish["accepted"] - start["accepted"] and
                      FRAGMENT_BYTES * returned == finish["responded"] - start["responded"], f"Media source delta mismatch: {path}")
                finish["inflight"] //= FRAGMENT_BYTES
                finish["retained"] //= FRAGMENT_BYTES
        retained = start["retained"] + selected - accepted
        inflight = start["inflight"] + accepted - returned
        check(0 <= retained <= 1 and 0 <= inflight <= 8 and selected - accepted == get("rejected") - get("retries"),
              f"Timing/retry conservation mismatch: {path}, {source}, {count}")
        if finish is not None:
            check(retained == finish["retained"] and inflight == finish["inflight"], f"Endpoint transport mismatch: {path} {source}")
        counts.update({f"{source}_accepted": accepted, f"{source}_returned": returned,
                       f"{source}_retain_start": start["retained"], f"{source}_retain_end": retained,
                       f"{source}_inflight_start": start["inflight"], f"{source}_inflight_end": inflight})
    timing = {f"{core}_ratio": ratio(last, last_base, core) for core in CORES}
    over = integer(last, "system.stream0.overflowLines")
    under = integer(last, "system.stream1.underflowLines")
    slots, grants = (integer(last, f"system.dma_budget.{key}") for key in ("slots", "grants"))
    min_ipc = min(timing.values())
    result = dict(case=entry["case"], fps=int(entry["fps"]), window_us=count*100, track=entry["track"], policy=entry["policy"],
                  min_ipc=min_ipc, worst_slice_ipc=min(r[k] for r in slices for k in timing),
                  npu0_tiles=counts["npu0_tiles"], npu1_tiles=counts["npu1_tiles"], isp_loss=over, display_loss=under,
                  slots=slots, grants=grants, **{f"{source}_requests": counts[f"{source}_requests"] for source in SOURCES},
                  guard_overrides=integer(last, "system.dma_budget.mediaGuardOverrides"),
                  passes=int(min_ipc >= .9 and not (over or under)))
    details = dict(case=entry["case"], window_us=count*100, slots=slots, grants=grants, idle=slots-grants,
                   endpoint_snapshot=int(npu_end is not None),
                   **timing, **counts)
    details["npu_credit_delta"] = sum(counts[f"npu{i}_unfinished_credit_delta"] for i in range(2))
    return result, details, slices


def differences(results, details):
    grouped = defaultdict(dict)
    aux = {(r["case"], r["window_us"]): r for r in details}
    for row in results:
        group = row["fps"], 256 if "-c256-" in row["case"] else 16, row["window_us"]
        grouped[group][row["track"], row["policy"]] = row
    decomposition, conservation = [], []
    for (fps, cycles, window), work in grouped.items():
        if len(work) != 4:
            continue
        a, b, c, d = (work[k] for k in (("rt", "rt"), ("rt", "guard1024"), ("guard1024", "rt"), ("guard1024", "guard1024")))
        tile_count = lambda item: item["npu0_tiles"] + item["npu1_tiles"]
        ar, br, cr, dr = map(tile_count, (a, b, c, d))
        check((br-ar)+(dr-br) == (cr-ar)+(dr-cr) == dr-ar, "Invalid decomposition")
        decomposition.append(dict(fps=fps, cycles=cycles, window_us=window, rt_on_rt=ar, guard_on_rt=br, rt_on_guard=cr,
                                  guard_on_guard=dr, diagonal_delta=dr-ar, direct_rt_track=br-ar, track_under_guard=dr-br,
                                  track_under_rt=cr-ar, direct_guard_track=dr-cr, interaction=(dr-cr)-(br-ar),
                                  joint_direct_rt_track=a["passes"]*b["passes"], joint_track_under_guard=b["passes"]*d["passes"],
                                  joint_track_under_rt=a["passes"]*c["passes"], joint_direct_guard_track=c["passes"]*d["passes"],
                                  joint_diagonal=a["passes"]*d["passes"]))
        for track in POLICIES:
            rt, guard = (work[track, p] for p in POLICIES)
            r, g = (aux[item["case"], window] for item in (rt, guard))
            changed_grants, changed_idle = guard["grants"]-rt["grants"], g["idle"]-r["idle"]
            isp = guard["isp_requests"]-rt["isp_requests"]
            display = guard["display_requests"]-rt["display_requests"]
            credit = g["npu_credit_delta"]-r["npu_credit_delta"]
            tiles = tile_count(guard)-tile_count(rt)
            check(guard["slots"] == rt["slots"] and changed_grants == -changed_idle and
                  changed_grants-isp-display-credit == PER_TILE*tiles, "Same-track request accounting does not close")
            conservation.append(dict(fps=fps, cycles=cycles, window_us=window, track=track, delta_idle=changed_idle,
                                     delta_grants=changed_grants, delta_isp_requests=isp, delta_display_requests=display,
                                     delta_net_unfinished_credits=credit, delta_tiles=tiles, both_pass=int(rt["passes"] and guard["passes"])))
    return decomposition, conservation


def feedback_audit(pairing, schedules):
    closed = {(row["fps"], row["cycles"], row["track"]): Path(row["track_source"]) for row in pairing}
    result = []
    for fps, cycles in dict.fromkeys((fps, cycles) for fps, cycles, _ in closed):
        rt, guard = (info(closed[fps, cycles, policy])["feedback"] for policy in POLICIES)
        first_wait = next((i for i, (a, b) in enumerate(zip(rt, guard, strict=True), 1)
                           if a["core_wait_ratios"] != b["core_wait_ratios"]), None)
        first_period = next((i for i, (a, b) in enumerate(zip(rt, guard, strict=True), 1)
                             if a["period_cycles"] != b["period_cycles"]), None)
        row = dict(fps=fps, cycles=cycles, window_us=len(rt) * 100, first_wait_difference_slice=first_wait,
                   first_active_period_difference_slice=first_period)
        for label, history in zip(POLICIES, (rt, guard), strict=True):
            plan = schedules[fps, cycles, label]
            row[f"{label}_slots"] = sum(r["expected_slots"] for r in plan)
            row[f"{label}_period_min"] = min(r["period_cycles"] for r in history)
            row[f"{label}_period_max"] = max(r["period_cycles"] for r in history)
            row[f"{label}_prior_max_wait_ratio"] = max(history[first_period - 2]["core_wait_ratios"]) if first_period else ""
            row[f"{label}_first_different_active_period"] = history[first_period - 1]["period_cycles"] if first_period else ""
        result.append(row)
    return result


def audit(batch, partial):
    manifest = {row["case"]: row for row in csv_rows(batch / "replay_manifest.csv")}
    schedules = defaultdict(list)
    for row in csv_rows(batch / "tracks.csv"):
        schedules[row["fps"], row["cycles"], row["track"]].append({k: int(row[k]) for k in
                                                                  ("slice", "end_tick", "period_cycles", "expected_slots")})
    results, details, diagonals, holdouts, losses = [], [], [], [], []
    initial = {}
    denominator_audit = {}
    pairing = csv_rows(batch / "pairing.csv")
    for entry in pairing:
        recorded = manifest[entry["case"]]
        if recorded["status"] != "complete":
            check(partial, f"Incomplete run: {entry['case']}")
            continue
        path = Path(recorded["run"])
        check(successful(path), f"Unsuccessful replay: {path}")
        plan = schedules[entry["fps"], entry["cycles"], entry["track"]]
        count = int(entry["slices"])
        base = Path(entry["cpu_only"])
        data = check_config(entry, path, plan, base)
        measured = starting_state(entry, path, data)
        archived = starting_state(entry, Path(entry["policy_source"]), info(Path(entry["policy_source"])))
        check(measured == archived, f"Replay changed the policy's NPU or media warmup: {path}")
        initial[entry["case"]] = measured
        diagonal = entry["policy"] == entry["track"]
        reference17 = Path(entry["comparison17"])
        if diagonal:
            compare_diag(path, Path(entry["policy_source"]), count, plan, full=True)
            row = dict(case=entry["case"], fps=entry["fps"], policy=entry["policy"], matched_slices=count,
                       absolute_fields=len(FIELDS), initial_and_final_match=1, matched_17ms_slices=170)
            if count == 340:
                compare_diag(path, reference17, 170, plan, full=False)
                diagonals.append(row)
            else:
                holdouts.append(row)
        result, detail, slices = point_metrics(entry, path, data, plan, count, base)
        atomic_csv(path / "increments_100us.csv", slices)
        atomic_csv(path / "absolute_intervals.csv", [
            {k: row[k] for k in ("slice", "absolute_end_tick", "period_cycles")} |
            {key: integer(counter, key) for key in FIELDS}
            for row, counter in zip(slices, blocks(path), strict=True)
        ])
        if result["isp_loss"] or result["display_loss"]:
            failures = miss_rows(path, entry["case"], configuration(path), data, slices, data["replay_periods"])
            check(len(failures) == result["isp_loss"] + result["display_loss"], f"Missing line failures: {path}")
            losses.extend(failures)
        results.append(result)
        details.append(detail)
        if count == 340:
            base17 = Path(entry["cpu_only17"])
            if entry["fps"] not in denominator_audit:
                denominator_audit[entry["fps"]] = compare_denominators(entry["fps"], base, base17)
            result17, detail17, _ = point_metrics(entry, path, data, plan, 170, base17,
                                                   end_reference=reference17 if diagonal else None)
            results.append(result17)
            details.append(detail17)
        print(f"{entry['case']}: {result['npu0_tiles']+result['npu1_tiles']} tiles, "
              f"{result['isp_loss']}/{result['display_loss']} loss, {'pass' if result['passes'] else 'fail'}", flush=True)
    suffix = ".partial" if partial else ""
    for name, rows in (("replay_17ms", [r for r in results if r["window_us"] == 17000 and "-c16-" in r["case"]]),
                       ("replay_34ms", [r for r in results if r["window_us"] == 34000]),
                       ("replay_75hz_256", [r for r in results if "-c256-" in r["case"]]),
                       ("diagonals_34ms", diagonals), ("diagonals_75hz_256", holdouts), ("request_conservation", details),
                       ("loss_events", losses), ("cpu_only_prefix", list(denominator_audit.values())),
                       ("initialization", list(initial.values())), ("closed_feedback_comparison", feedback_audit(pairing, schedules))):
        if rows:
            atomic_csv(batch / f"{name}{suffix}.csv", rows)
    decomposition, conservation = differences(results, details)
    if decomposition:
        atomic_csv(batch / f"decomposition{suffix}.csv", decomposition)
        atomic_csv(batch / f"fixed_track_accounting{suffix}.csv", conservation)
    if not partial:
        check(len(results) == len(details) == 36 and len(diagonals) == 8 and len(holdouts) == 2 and len(decomposition) == 9,
              "Incorrect final replay matrix")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    audit(args.batch.resolve(), args.partial)
