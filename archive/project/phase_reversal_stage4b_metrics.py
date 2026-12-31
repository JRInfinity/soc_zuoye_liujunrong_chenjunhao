"""Verify continuous 68 ms runs against their 34 ms independent references."""

import argparse
import re
import time
from functools import lru_cache
from itertools import groupby, islice, product
from mmap import ACCESS_READ, mmap
from pathlib import Path

from check_run import l1d_read_sample, read_stats
from dram_forensics import command_from
from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, MATCH, remove_options, window_metrics
from media_generalization_metrics import CORES, CORE_FIELDS, ratio
from media_order_cross_metrics import SOURCES, blocks, cfg_equal, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_stage1 import BASE, CALIBRATION, PHASES, POLICIES, option
from phase_reversal_stage1_metrics import IDENTITY, endpoints, longest_empty_slices, progress, region_lines, ring_lines, transport_slices
from phase_reversal_stage2_metrics import iter_short, media_occupancy, validate_hardware
from phase_reversal_stage3_metrics import COMPARED_HOST_STATS, controller_counts, merge_controls, reconstruct
from phase_reversal_stage4b import BASE_CASE, SLICES
from scale_metrics import SNAP, check


HALF = SLICES//2
WINDOWS = (("full68", 0, SLICES), ("first34", 0, HALF), ("last34", HALF, SLICES))
ROI_FLAGS = ("--roi-slices", "--roi-ticks")
STAT_START = b"---------- Begin Simulation Statistics"
STAT_END = b"---------- End Simulation Statistics"
EXIT_TAG_STAT = re.compile(rb"system\.(?:cpu[0-3]\.[di]cache|l2cache)\.tags\.(?:totalRefs|sampledRefs|avgRefs)")
SUMMARY_METRICS = ("slots", "grants", *(f"{core}_ratio" for core in CORES), "min_ipc", "worst_slice_ipc", "low_slices",
                   "low_core_slices", "npu0_tiles", "npu1_tiles", "max_gap0_us", "max_gap1_us", "gap0_lower_us", "gap0_upper_us",
                   "gap1_lower_us", "gap1_upper_us", "isp_loss", "display_loss", "guard_overrides", "passes")


def labels(row):
    return {k: row[k] for k in ("case", "phase", "policy", "mode")}


def records(path):
    """Yield printed stats blocks in order, keeping duplicate exit dumps distinct."""
    with (path/"stats.txt").open("rb") as stream:
        for line in stream:
            if not line.startswith(STAT_START):
                continue
            result = [line]
            for line in stream:
                result.append(line)
                if line.startswith(STAT_END):
                    yield result
                    break


def raw_prefix(new, old, exit_differences=None):
    matches, host_differences = 0, 0
    index = 0
    pairs = zip(islice(records(new), HALF), islice(records(old), HALF), strict=True)
    for index, (a, b) in enumerate(pairs, 1):
        for lineno, (x, y) in enumerate(zip(a,b,strict=True), 1):
            if x == y:
                matches += 1
                continue
            heads = x.split(maxsplit=1)[:1], y.split(maxsplit=1)[:1]
            if (exit_differences is not None and index == HALF and heads[0] == heads[1] and heads[0] and
                    EXIT_TAG_STAT.fullmatch(heads[0][0])):
                stat,middle = x.split(maxsplit=2)[:2]
                at_exit = y.split(maxsplit=2)[1]
                exit_differences.append(dict(slice=index,stat=stat.decode(),long_midpoint=middle.decode(),short_exit=at_exit.decode(),
                                             source="src/mem/cache/tags/base.cc:BaseTags::cleanupRefs"))
                continue
            check(heads[0] == heads[1] and heads[0] and heads[0][0] in COMPARED_HOST_STATS,
                  f"Simulated stats differ in {new.name}/{new.parent.name} slice {index} line {lineno}: {x[:180]} vs {y[:180]}")
            host_differences += 1
    check(index == HALF, f"Too few printable stats blocks: {new}")
    return matches,host_differences


@lru_cache(maxsize=None)
def absolute_blocks(path):
    counts = {}
    with (path/"stats.txt").open("rb") as stream, mmap(stream.fileno(),0,access=ACCESS_READ) as data:
        for label,value in MATCH.findall(data):
            key, value = label.decode(), int(value)
            if key == "simTicks":
                snap = counts[value] = {}
            snap[key] = value
    check(list(counts) == [i*SLICE_TICKS for i in range(1,info(path)["roi_slices"]+1)],f"Wrong absolute snapshots: {path}")
    return list(counts.values())


def roi_identity(batch, entry):
    run, original = Path(entry["run"]), Path(entry["source"])
    data, prior = info(run), info(original)
    command, archived = command_from(run), command_from(original)
    check(successful(run) and data["cause"] == "simulate() limit reached" and data["roi_slices"] == SLICES and
          data["roi_end"]-data["roi_start"] == SLICES*SLICE_TICKS and data["roi_start"]-data["workbegin"] == 50_000_000 and
          len(data["workbegin_ticks"]) == 4 and data["workbegin_ticks"] == sorted(data["workbegin_ticks"]) and
          data["binaries"][0] == data["binaries"][2] == option(command,"--binary") and
          data["binaries"][1] == data["binaries"][3] == option(command,"--binary-second") and not data["replay_periods"],
          f"Workload, ROI or exit changed: {run}")
    check(all(data[key] == prior[key] for key in (*IDENTITY,"stream_start") if key not in ("roi_end","roi_slices")) and
          prior["roi_end"] == data["roi_start"]+HALF*SLICE_TICKS and prior["roi_slices"] == HALF,
          f"Startup or short-window geometry changed: {run}")
    expected = archival_args(archived)
    effective = archival_args(command)
    check(command[2] == str(batch/"system_confirm.py") and effective == expected and
          option(command,"--roi-slices") == str(SLICES) and option(command,"--roi-ticks") == str(SLICES*SLICE_TICKS),
          f"Additional command-line changes: {run}")
    cfg = configuration(run)
    check(cfg_equal(cfg,configuration(original)),f"SimObject configuration changed: {run}")
    effective_keys = ("cpu-count","npu-count","mode","roi-ticks","roi-slices","stream-fps","compute-cycles","compute-cycles-second",
                      "dma-policy","media-guard-tail","feedback-up-confirm","feedback-baseline","feedback-max-period","isp-phase",
                      "stream-prefill","budget-period","warmup-ticks")
    keys_and_defaults = {"media-guard-tail":"0ps","feedback-up-confirm":"1","isp-phase":"0ps","stream-prefill":"50us","warmup-ticks":"50000000"}
    binding = dict(**labels(entry), run=str(run), archived=str(original), roi_start=data["roi_start"], roi_end=data["roi_end"],
                   workbegin=data["workbegin"], workbegin_ticks="|".join(map(str,data["workbegin_ticks"])), clock_ps=data["clock_period_ticks"],
                   **{k.replace("-","_"): option(command,f"--{k}") if f"--{k}" in command else keys_and_defaults.get(k,"") for k in effective_keys
                      if k != "mode"},
                   **{f"{k.replace('-','_')}_occurrences": command.count(f"--{k}") for k in effective_keys})
    return data, prior, cfg, binding


def archival_args(command):
    return [command[0], *remove_options(command[3:],ROI_FLAGS)]


def cpu_parts(case, raw):
    results = []
    for name,start,end in WINDOWS:
        a, b = raw[end-1], raw[start-1] if start else {}
        record = {"case":case,"window":name}
        for core in CORES:
            for label,counter in (("inst","commitStats0.numInsts"),("cycles","numCycles")):
                key = f"system.{core}.{counter}"
                record[f"{core}_{label}"] = a[key]-b.get(key,0)
        results.append(record)
    return results


def cpu_steps(raw, run):
    previous = {}
    result = []
    for n,row in enumerate(raw,1):
        counts = {key: row[key]-previous.get(key,0) for key in CORE_FIELDS}
        check(all(count > 0 for count in counts.values()) and all(counts[f"system.{c}.numCycles"] == 100_000 for c in CORES),
              f"CPU failed to execute the full slice: {run}/{n}")
        result.append(dict(slice=n,**counts))
        previous = row
    return result


def persist_segments(batch, entry, raw, rows):
    saved = batch/"analysis"/entry["case"]
    saved.mkdir(parents=True,exist_ok=True)
    start = info(Path(entry["run"]))["roi_start"]
    atomic_csv(saved/"absolute_100us.csv",[dict(slice=i,absolute_tick=start+r["simTicks"],**r) for i,r in enumerate(raw,1)])
    atomic_csv(saved/"increments_100us.csv",rows)


def cpu_reference(batch,entry):
    run = Path(entry["run"])
    data, old, cfg, binding = roi_identity(batch,entry)
    raw, archived = absolute_blocks(run), absolute_blocks(BASE)
    check(len(raw) == SLICES and raw[:HALF] == archived and not data["feedback"] and data["npu_start_ticks"] == [None,None] and
          data["stream_start"] == data["stream_end"] == old["stream_end"] and all(not any(s) for s in data["stream_end"]) and
          all(all(not v for k,v in r.items() if k.startswith(("system.dma_budget.","system.stream","system.npu"))) for r in raw),
          f"CPU-only prefix changed or DMA became active: {run}")
    exit_differences = []
    sim_lines, host_lines = raw_prefix(run,BASE,exit_differences)
    atomic_csv(batch/"prefix_cpu_exit_tag_stats.csv",exit_differences)
    validate_hardware(cfg,configuration(CALIBRATION))
    check(same_cpu_pair(data,info(CALIBRATION)), "Wait calibration uses different startup or ELF")
    short = list(iter_short(CALIBRATION))
    check(len(short) == 20 and all(int(x[k]) == y[k] for x,y in zip(short,raw[:20],strict=True) for k in ("simTicks",*CORE_FIELDS)),
          "2 ms calibration prefix was not reproduced")
    steps = cpu_steps(raw,run)
    persist_segments(batch,entry,raw,steps)
    proof = prefix_row(entry,sim_lines,host_lines,len(archived[-1]),"", "", "", "", "", "")
    proof["exit_only_tag_fields"] = len(exit_differences)
    atomic_csv(batch/"prefix_cpu_only.csv",[proof])
    pairs = [l1d_read_sample(read_stats(CALIBRATION/"stats.txt"),c) for c in CORES]
    print(f"PREFIX cpu-only: {HALF} core-counter slices exact, {sim_lines} identical raw stat lines, "
          f"{len(exit_differences)} exit-only tag rows; 2 ms calibration also matched",flush=True)
    return run, data, raw, [t/n for t,n in pairs], proof, binding


def prefix_row(entry,sim_lines,host_lines,fields,feedback,decision,period,first_tick,slots,delivery):
    return dict(case=entry["case"],prefix_slices=HALF,exact_fields=fields,sim_stat_lines_equal=sim_lines,
                differing_host_lines=host_lines,raw_stats_match=1,config_match=1,initial_state_match=1,feedback_match=feedback,
                delivery_and_pending_match=delivery,slots_prefix=slots,old_decision340_not_applied=decision,
                long_applied_period341=period,first_slot_tick341=first_tick,exit_code=0)


def mid_prefix(entry,run,data,prior,raw,plan,rows,meta):
    old = Path(entry["source"])
    short_raw = absolute_blocks(old)
    check(raw[:HALF] == short_raw and all(set(r) == set(FIELDS) for r in raw) and data["feedback"][:HALF] == prior["feedback"],
          f"Absolute counters or controller prefix differ: {run}")
    check([x["period_cycles"] for x in plan[:HALF]] == [x["period_cycles"] for x in prior["feedback"]] and
          snapshots(run)["npu0",data["roi_start"]] == snapshots(old)["npu0",data["roi_start"]] and
          snapshots(run)["npu1",data["roi_start"]] == snapshots(old)["npu1",data["roi_start"]] and
          [line for line in ring_lines(run) if f"tick={data['roi_start']} " in line] ==
          [line for line in ring_lines(old) if f"tick={data['roi_start']} " in line], f"Warmup or period prefix differs: {run}")
    # The unchanged configuration does not dump an extra midpoint state. Match
    # observed prefix transport and delivery to the independent short endpoint.
    _, mid, prefix_rows = point_metrics(meta,run,{**data,"replay_periods":[x["period_cycles"] for x in plan]},plan,HALF,BASE,old)
    transport_slices(prefix_rows,mid,run)
    for j, media in enumerate(("isp","display")):
        for counter,state in (("rasterLines","raster"),("deliveredLines","delivered"),("overflowLines","overflow"),("underflowLines","underflow")):
            i = SNAP.index(state)
            check(prior["stream_end"][j][i]-prior["stream_start"][j][i] == raw[HALF-1][f"system.stream{j}.{counter}"],
                  f"Midpoint delivery mismatch: {run}/{media}/{counter}")
    before, after = rows[HALF-1:HALF+1]
    check(prior["feedback"][-1]["next_period_cycles"] == before["next_period_cycles"] == before["applied_next_period"] == after["period_cycles"] and
          before["carried_next_slot_tick"] == after["first_slot_tick"],f"Decision/carry at slice 340 differs: {run}")
    sim_lines, host_lines = raw_prefix(run,old)
    return prefix_row(entry,sim_lines,host_lines,len(FIELDS),1,before["next_period_cycles"],after["period_cycles"],
                      after["first_slot_tick"],short_raw[-1]["system.dma_budget.slots"],1), mid


def gap_bounds(region, field, full_us):
    # Event counts refer to (segment_start, segment_end]. The positions inside
    # nonempty segments are unknown. Include the two clipped window boundaries.
    occupied = [-1,*(i for i,r in enumerate(region) if r[field]),len(region)]
    low = 100*longest_empty_slices(region,field)
    high = min(full_us, 100*max(min(len(region),b+1)-max(0,a) for a,b in zip(occupied,occupied[1:])))
    check(low <= high, f"Invalid gap limits: {field} {low} > {high}")
    return low,high


def measures(entry,raw,denom,rows):
    results, details = [], []
    for name,start,end in WINDOWS:
        region = rows[start:end]
        item = dict(**window_metrics(raw,denom,rows,start,end),**progress(region),**controller_counts(region))
        weakest = min(range(4),key=lambda i: item[f"cpu{i}_ratio"])
        worst = min((r[f"{c}_ratio"],r["slice"],i) for r in region for i,c in enumerate(CORES))
        for n,key in enumerate(GAPS):
            if start:
                gap = ""
                lo,hi = gap_bounds(region,f"npu{n}.completedTiles",raw[-1][key]/1e6)
            else:
                gap = lo = hi = raw[end-1][key]/1e6
            item.update({f"max_gap{n}_us":gap,f"gap{n}_lower_us":lo,f"gap{n}_upper_us":hi})
        duration_ms = (end-start)/10
        results.append(dict(**labels(entry),window=name,**{k:item[k] for k in SUMMARY_METRICS}))
        details.append(dict(**labels(entry),window=name,start_us=start*100,end_us=end*100,**item,slowest_core=weakest,
                            worst_slice=worst[1],worst_slice_core=worst[2],peak_period=max(r["period_cycles"] for r in region),
                            **{f"low_core{i}_slices":sum(r[f"{c}_ratio"] < .9 for r in region) for i,c in enumerate(CORES)},
                            npu0_tiles_per_ms=item["npu0_tiles"]/duration_ms,npu1_tiles_per_ms=item["npu1_tiles"]/duration_ms,
                            total_tiles_per_ms=(item["npu0_tiles"]+item["npu1_tiles"])/duration_ms))
    for k in ("slots","grants","npu0_tiles","npu1_tiles","isp_loss","display_loss","guard_overrides","isp_raster_lines","display_raster_lines"):
        check(details[0][k] == details[1][k]+details[2][k],f"Half-window counts do not conserve {entry['case']}/{k}")
    return results,details


def attribution(entry, rows):
    exported = []
    for name,start,end in WINDOWS:
        region = rows[start:end]
        bursts = [len(list(group)) for kind,group in groupby(r["signal"] for r in region) if kind == "U"]
        applied = [sum(r["applied_up"] and r["worst_core"] == i for r in region) for i in range(4)]
        exported.append(dict(**labels(entry),window=name,**controller_counts(region),
                             up_bursts=len(bursts),isolated_bursts=bursts.count(1),stream_up=applied[1]+applied[3],
                             **{f"up{i}":n for i,n in enumerate(applied)},
                             **{f"max_wait_core{i}_slices":sum(r["worst_core"] == i for r in region) for i in range(4)}))
    return exported


def evaluate(batch, entry, base_path, base_info, denom, cal_waits):
    run = Path(entry["run"])
    data, prior, cfg, binding = roi_identity(batch,entry)
    check(same_cpu_pair(data,base_info) and data["roi_end"] == base_info["roi_end"] and len(data["feedback"]) == SLICES and
          data["npu_start_ticks"] == [data["workbegin"]]*2 and
          [s[-1] for s in data["stream_start"]] == [data["workbegin"]+PHASES[entry["phase"]],data["roi_start"]] and
          len(region_lines(run)) == 4 and region_lines(run) == region_lines(Path(entry["source"])),f"Wrong pairing or device regions: {run}")
    validate_hardware(cfg,configuration(base_path))
    raw = absolute_blocks(run)
    steps = cpu_steps(raw,run)
    control = reconstruct(entry,data,raw,cal_waits)
    periods = [r["period_cycles"] for r in control]
    check(periods[0] == 24 and all(8 <= p <= 68 and not p%4 for p in periods), f"Period bounds changed: {run}")
    plan = list(opportunities(periods,data))
    meta = dict(**labels(entry),track="live",fps=75,cycles=256,isp_phase_ticks=PHASES[entry["phase"]])
    _, proof, rows = point_metrics(meta,run,{**data,"replay_periods":periods},plan,SLICES,base_path)
    merge_controls(entry,data,control,rows,raw,plan)
    transport_slices(rows,proof,run)
    media_occupancy(data,rows,run)
    raster, media_states = rasters(meta,run,data,rows)
    losses = miss_rows(run,entry["case"],cfg,data,rows,periods)
    deadlines = [sum(r[f"{k}_raster_lines"] for r in rows) for k in ("isp","display")]
    check(deadlines == [5508,5508] and
          len(losses) == sum(r["stream0.overflowLines"]+r["stream1.underflowLines"] for r in rows),f"Wrong 68 ms raster counts: {run}")
    prefix, mid = mid_prefix(entry,run,data,prior,raw,plan,rows,meta)
    bounds = endpoints(meta,run,data)
    # RAW transport counts establish the midpoint even though only the old
    # independent short run logged its instantaneous ring state there.
    bounds.extend(dict(r,edge="midpoint_short_reference") for r in
                  endpoints(meta,Path(entry["source"]),prior) if r["edge"] == "end")
    result, detail = measures(entry,raw,denom,rows)
    full = result[0]
    first,last = rows[HALF-1],rows[-1]
    counts = controller_counts(rows)
    check(counts["up_signals"] == counts["applied_up"]+counts["filtered_up"]+counts["upper_clamped"]+
          (last["next_period_cycles"] > last["period_cycles"]) and
          counts["down_signals"] == counts["applied_down"]+counts["lower_clamped"]+
          (last["next_period_cycles"] < last["period_cycles"]),f"Decisions do not balance: {run}")
    for window_info, start, end in zip(detail,(0,0,HALF),(SLICES,HALF,SLICES),strict=True):
        for media in ("isp","display"):
            window_info[f"{media}_first_loss_us"] = next((x["roi_elapsed_us"] for x in losses if x["source"] == media and start < x["interval"] <= end),"")
    for row, step in zip(rows,steps,strict=True):
        for field in CORE_FIELDS:
            check(row[field.removeprefix("system.")] == step[field],f"CPU increments differ in {run}")
    persist_segments(batch,entry,raw,rows)
    track = dict(case=entry["case"],periods="|".join(map(str,periods)),feedback="".join(r["signal"] for r in rows),
                 worst_cores="".join(str(r["worst_core"]) for r in rows))
    tiles = dict(case=entry["case"], **{f"tiles{i}":"|".join(str(r[f"npu{i}.completedTiles"]) for r in rows) for i in range(2)})
    compact = dict(case=entry["case"],**{k:proof[k] for k in ("slots","grants","idle",*(f"{tag}_requests" for tag in SOURCES),
                  "npu0_unfinished_credit_delta","npu1_unfinished_credit_delta")},isp_deadlines=deadlines[0],display_deadlines=deadlines[1],
                   opportunities_match=1,retry_and_inflight_match=1,tile_boundary_match=1,segments_checked=SLICES)
    boundary = dict(case=entry["case"],tick_340=first["end_tick"],period_340=first["period_cycles"],signal_340=first["signal"],
                    worst_core_340=first["worst_core"],max_wait_340=first["max_wait_ratio"],
                    next_340_old_not_applied=first["next_period_cycles"],period_341_long_applied=rows[HALF]["period_cycles"],
                    first_slot_341=rows[HALF]["first_slot_tick"],decision_changes_period=int(first["period_cycles"] != rows[HALF]["period_cycles"]),
                    final_tick=last["end_tick"],final_period=last["period_cycles"],next_680_not_applied=last["next_period_cycles"])
    print(f"PREFIX {entry['case']}: 340 exact segments. AUDIT blocks={full['npu0_tiles']}+{full['npu1_tiles']} "
          f"IPC={full['min_ipc']:.6f} loss={full['isp_loss']}/{full['display_loss']} pass={full['passes']}",flush=True)
    return dict(result=result,detail=detail,prefix=prefix,track=track,tiles=tiles,ipc=cpu_parts(entry["case"],raw),
                compact=compact,proof=proof,mid=mid,boundary=boundary,raster=raster,media_states=media_states,endpoints=bounds,
                effective=binding,losses=losses,dominance=attribution(entry,rows),rows=rows)


def sign(x):
    return (x > 0)-(x < 0)


def directions(values):
    indexed = {(v["result"][0]["phase"],v["result"][0]["policy"],v["result"][0]["mode"]):v for v in values}
    pairs = [("G-RT", phase, mode, (phase,"rt",mode),(phase,"guard1024",mode))
             for phase,mode in product(PHASES,("confirm1","confirm2"))]
    pairs += [("confirm2-confirm1", phase, policy, (phase,policy,"confirm1"),(phase,policy,"confirm2"))
              for phase,policy in product(PHASES,POLICIES)]
    comparisons, changes, series = [], [], []
    for kind,phase,held,a,b in pairs:
        lhs,rhs = indexed[a],indexed[b]
        key = dict(contrast=kind,phase=phase,held=held)
        current, trend, crossings, second_crossings = 0,0,[],[]
        first_sign_slice, first_direction, post_first_sign = "","",0
        post, post_trend = 0,0
        for i,(x,y) in enumerate(zip(lhs["rows"],rhs["rows"],strict=True),1):
            change = sum(y[f"npu{n}.completedTiles"]-x[f"npu{n}.completedTiles"] for n in range(2))
            current += change
            post = post+change if i > HALF else 0
            if new := sign(current):
                if trend and new != trend:
                    crossings.append(i)
                if not trend:
                    first_sign_slice,first_direction = i,new
                trend = new
            if new := sign(post):
                if post_trend and new != post_trend:
                    second_crossings.append(i)
                if not post_trend:
                    post_first_sign = new
                post_trend = new
            series.append(dict(**key,slice=i,end_us=i*100,delta_tiles=change,cumulative_delta=current,
                               cumulative_last34_delta=post if i > HALF else ""))
        delta_by_window = {}
        for x,y in zip(lhs["detail"],rhs["detail"],strict=True):
            old_tiles = x["npu0_tiles"]+x["npu1_tiles"]
            new_tiles = y["npu0_tiles"]+y["npu1_tiles"]
            window = x["window"]
            both_pass = x["passes"] and y["passes"]
            delta_by_window[window] = new_tiles-old_tiles
            comparisons.append(dict(**key,window=window,reference=x["case"],comparison=y["case"],ref_passes=x["passes"],cmp_passes=y["passes"],
                                    both_pass=int(both_pass),ref_tiles=old_tiles,cmp_tiles=new_tiles,delta_tiles=new_tiles-old_tiles,
                                    delta_tiles_per_ms=y["total_tiles_per_ms"]-x["total_tiles_per_ms"],
                                    throughput_pct=(new_tiles/old_tiles-1)*100 if both_pass and old_tiles else "",
                                    delta_slots=y["slots"]-x["slots"],delta_min_ipc=y["min_ipc"]-x["min_ipc"],
                                    delta_low_slices=y["low_slices"]-x["low_slices"],delta_isp_loss=y["isp_loss"]-x["isp_loss"],
                                    delta_display_loss=y["display_loss"]-x["display_loss"]))
        changes.append(dict(**key,first34_delta_tiles=delta_by_window["first34"],last34_delta_tiles=delta_by_window["last34"],
                            full68_delta_tiles=delta_by_window["full68"],
                            opposite_half_signs=int(delta_by_window["first34"]*delta_by_window["last34"] < 0),
                            first_nonzero_slice=first_sign_slice,first_nonzero_sign=first_direction,
                            first_sign_flip_slice=crossings[0] if crossings else "",sign_flips=len(crossings),
                            first_sign_flip_after_midpoint=next((i for i in crossings if i>HALF),""),
                            last34_first_nonzero_sign=post_first_sign,
                            last34_first_sign_flip_slice=second_crossings[0] if second_crossings else ""))
    return comparisons,changes,series


def attempts(batch, manifest):
    summary = []
    for e in manifest:
        for path in sorted((batch/"cases"/e["case"]).glob("attempt-*")):
            texts = {tag:(path/f"{name}.txt").read_text().strip() if (path/f"{name}.txt").exists() else ""
                     for tag,name in (("started","started"),("ended","ended"),("status","status"),("reason","failure"))}
            summary.append(dict(case=e["case"],attempt=path.name,**texts,accepted=int(str(path) == e["run"])))
    return summary


def verify_ipc_parts(lines, summary):
    indexed = {(row["case"],row["window"]):row for row in lines}
    check(len(indexed) == len(lines) == 27,"Missing CPU interval counts")
    for r in lines:
        if r["window"] == "full68":
            keys = [k for k in r if k.startswith("cpu")]
            check(all(r[k] == indexed[r["case"],"first34"][k]+indexed[r["case"],"last34"][k] for k in keys),
                  f"CPU interval counts fail to sum: {r['case']}")
    for r in summary:
        a,b = indexed[r["case"],r["window"]],indexed[BASE_CASE,r["window"]]
        for c in CORES:
            expected = (a[f"{c}_inst"]/a[f"{c}_cycles"])/(b[f"{c}_inst"]/b[f"{c}_cycles"])
            check(expected == r[f"{c}_ratio"],f"Exported CPU integers do not recompute IPC: {r['case']}")


def save_exports(batch,values,base_binding,base_parts,prefix,manifest):
    results = [r for v in values for r in v["result"]]
    detail = [r for v in values for r in v["detail"]]
    ipc = [*base_parts,*(r for v in values for r in v["ipc"])]
    verify_ipc_parts(ipc,results)
    comparisons,changes,series = directions(values)
    for name, rows in (
        ("results",results), ("windows",detail), ("ipc_parts",ipc), ("prefix_audit",[prefix,*(v["prefix"] for v in values)]),
        ("conservation",[v["compact"] for v in values]), ("conservation_full",[v["proof"] for v in values]),
        ("conservation_midpoint",[v["mid"] for v in values]), ("boundary340",[v["boundary"] for v in values]),
        ("effective_parameters",[base_binding,*(v["effective"] for v in values)]), ("tracks",[v["track"] for v in values]),
        ("segments",[v["tiles"] for v in values]), ("endpoints",[r for v in values for r in v["endpoints"]]),
        ("raster_spacing",[v["raster"] for v in values]), ("media_states",[r for v in values for r in v["media_states"]]),
        ("loss_events",[r for v in values for r in v["losses"]]), ("feedback_dominance",[r for v in values for r in v["dominance"]]),
        ("feedback_dominance_full",[v["dominance"][0] for v in values]), ("effects",comparisons), ("direction_crossings",changes),
        ("direction_series",series), ("attempts",attempts(batch,manifest))):
        atomic_csv(batch/f"{name}.csv",rows)
    for name,key,size in (("tracks","track",3),("segments","tiles",2)):
        for start in range(0,len(values),size):
            atomic_csv(batch/f"{name}-part{start//size+1}.csv",[v[key] for v in values[start:start+size]])


def run(batch, follow):
    base = None
    keep = {}
    while True:
        manifest = csv_rows(batch/"manifest.csv")
        check(len(manifest) == 9 and len({r["case"] for r in manifest}) == 9,"Incomplete or duplicate manifest")
        failed = [r for r in manifest if r["status"] in ("failed","blocked")]
        check(not failed,f"Simulator failed, inspect the recorded attempts: {failed}")
        cpu_entry = next(r for r in manifest if r["case"] == BASE_CASE)
        if base is None and cpu_entry["status"] == "complete":
            base = cpu_reference(batch,cpu_entry)
        if base is not None:
            base_path,base_info,denom,cal,prefix,binding = base
            for e in manifest:
                if e["case"] != BASE_CASE and e["case"] not in keep and e["status"] == "complete":
                    keep[e["case"]] = evaluate(batch,e,base_path,base_info,denom,cal)
                    atomic_csv(batch/"results-partial.csv",[r for v in keep.values() for r in v["result"]])
            if len(keep) == 8:
                fixed_order = [keep[e["case"]] for e in manifest if e["case"] != BASE_CASE]
                save_exports(batch,fixed_order,binding,cpu_parts(BASE_CASE,denom),prefix,manifest)
                print("ACCEPTED: 9 continuous 68 ms runs, 9 exact 34 ms prefixes, 24 mixed windows",flush=True)
                return
        if not follow:
            check(False,"Run with --follow or wait for completed simulations")
        time.sleep(4)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("--follow",action="store_true")
    args = parser.parse_args()
    run(args.batch.resolve(),args.follow)
