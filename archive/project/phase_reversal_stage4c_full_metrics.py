"""Check complete Stage 4C timing runs and distinguish row effects from feedback tapes."""

import argparse
import hashlib
import json
import re
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from itertools import product
from mmap import ACCESS_READ, mmap
from pathlib import Path

from check_run import read_stat_blocks
from dram_forensics import command_from
from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, blocks, remove_options
from media_generalization_metrics import CORES, CORE_FIELDS
from media_order_cross_metrics import PER_TILE, SOURCES, cfg_equal, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_common_warmup_metrics import NEW_CFG, NEW_INFO, NEW_STATS, calibration, difference, fields, replay_waits, statistical_match, windows_for
from phase_reversal_stage1 import BASE, CALIBRATION, PHASES, POLICIES, SLICES, option
from phase_reversal_stage1_metrics import IDENTITY, WINDOWS, endpoints, region_lines, ring_lines, same_track_balance, transport_slices
from phase_reversal_stage2_metrics import media_occupancy, validate_hardware
from phase_reversal_stage3_metrics import COMPARED_HOST_STATS, controller_counts, merge_controls, reconstruct
from phase_reversal_stage4a import STAGE3
from phase_reversal_stage4b_metrics import EXIT_TAG_STAT
from phase_reversal_stage4c_full import BUILD, CYCLES, GRANULARITIES, LIVE, name
from scale_metrics import SNAP, check


NPUS = ("npu0","npu1")
STATS_PER_NPU = ("outputRowsReady","earlyWriteSelections","earlyWriteLeadTicks","writeReadyToGrantTicks","writeEligibleToGrantTicks",
                 "writeGrantToAcceptTicks","writeAcceptToResponseTicks","writeEligibleSlots","blockingWriteEligibleSlots",
                 "blockingWriteLostSlots","computeTicks","inputWaitTicks","outputWaitTicks","bothWaitTicks","drainTicks")
EXTRA = tuple(f"system.{device}.{field}" for device in NPUS for field in STATS_PER_NPU)
EXTRA_RE = re.compile(rb"(?:\A|\n)(simTicks|"+b"|".join(re.escape(k.encode()) for k in EXTRA)+rb")[ \t]+(\d+)")
STAGE3_KEYS = tuple(k for k in csv_rows(STAGE3/"results.csv")[0] if k not in ("case","phase","policy","mode","track"))
OLD_ARGS = ("--gem5-source","--compute-cycles","--compute-cycles-second","--feedback-up-confirm","--feedback-max-period","--feedback-baseline","--budget-track")
EARLY_TRACE_LIMIT = "Per-tile first-row waits measured in the accepted short fixture; long C++ stats measure all rows per NPU"


def labels(row):
    return {k:row[k] for k in ("case","cycles","granularity","phase","policy","mode","warmup")}


def extra_blocks(run):
    series = {}
    with (run/"stats.txt").open("rb") as src, mmap(src.fileno(),0,access=ACCESS_READ) as mm:
        for tag,value in EXTRA_RE.findall(mm):
            key = tag.decode()
            v = int(value)
            if key == "simTicks":
                current = series[v] = {}
            else:
                current[key] = v
    check(list(series) == [i*SLICE_TICKS for i in range(1,SLICES+1)] and all(set(x) == set(EXTRA) for x in series.values()),
          f"Missing actual row/wait stats: {run}")
    return list(series.values())


def validate(entry,batch,parent=None):
    run,prior = Path(entry["run"]),Path(entry["source"])
    raw,old = info(run),info(prior)
    cfg,archived = configuration(run),configuration(prior)
    cmd,template = command_from(run),command_from(prior)
    cycles, rows = int(entry["cycles"]),entry["granularity"] == "row"
    allowed = set(NEW_CFG)|{"compute_cycles"}
    check(cfg.sections() == archived.sections(),f"SimObject graph changed: {run}")
    for section in cfg.sections():
        diffs = {k for k in cfg[section].keys()|archived[section].keys() if cfg[section].get(k) != archived[section].get(k)}
        check(diffs <= (allowed if section in ("system.dma_budget","system.npu0","system.npu1") else set()),
              f"Hardware/config changed: {run}/{section}/{diffs}")
    gate = cfg["system.dma_budget"]
    check(all(cfg[f"system.{d}"].getint("compute_cycles") == cycles and cfg[f"system.{d}"].getint("max_in_flight") == 8 and
              cfg[f"system.{d}"].getboolean("row_output") == rows and not cfg[f"system.{d}"].getboolean("phase4c_trace") for d in NPUS) and
          not gate.getboolean("unified_rt_warmup") and not gate.getboolean("trace_warmup") and gate.getint("period_cycles") == 24,
          f"Wrong active output mode or native warmup: {run}")
    stripped = [a for a in remove_options(cmd[3:],OLD_ARGS) if a != "--row-output"]
    check(cmd[2] == str(batch/"system_stage4c_full.py") and stripped == remove_options(template[3:],OLD_ARGS) and
          option(cmd,"--compute-cycles") == option(cmd,"--compute-cycles-second") == str(cycles),f"Unscheduled command change: {run}")
    check(successful(run) and all(raw[k] == old[k] for k in IDENTITY) and same_cpu_pair(raw,info(BASE)) and same_cpu_pair(raw,info(CALIBRATION)) and
          raw["roi_slices"] == 340 and raw["roi_start"]-raw["workbegin"] == 50_000_000 and raw["roi_end"]-raw["roi_start"] == SLICES*SLICE_TICKS and
          raw["cause"] == "simulate() limit reached" and raw["clock_period_ticks"] == 1000 and raw["memory_channels"] == 1 and
          [x[-1] for x in raw["stream_start"]] == [raw["workbegin"]+PHASES[entry["phase"]],raw["roi_start"]] and
          len(region_lines(run)) == 4 and region_lines(run) == region_lines(prior), f"Unpaired CPU, ROI, phase or address: {run}")
    validate_hardware(cfg,configuration(BASE))
    validate_hardware(cfg,configuration(CALIBRATION))
    if entry["mode"] == "replay":
        check(parent is not None and parent["case"] == entry["tape_source"] and not raw["feedback"] and "--feedback-baseline" not in cmd,
              f"Wrong replay dependency: {run}")
        tape=(batch/"tracks"/f"{entry['tape_source']}.txt").read_bytes()
        check(hashlib.sha256(tape).hexdigest() == entry["tape_sha256"] and tape.decode("ascii") == option(cmd,"--budget-track") ==
              ",".join(map(str,raw["replay_periods"])) and raw["replay_periods"] ==
              [r["period_cycles"] for r in info(Path(parent["run"]))["feedback"]], f"Changed live block tape: {run}")
    else:
        check(len(raw["feedback"]) == SLICES and not raw["replay_periods"] and option(cmd,"--feedback-up-confirm") == entry["mode"][-1] and
              option(cmd,"--feedback-baseline") == str(CALIBRATION/"stats.txt") and option(cmd,"--feedback-max-period") == "68",
              f"Wrong live controller: {run}")
    return raw,cfg


def pipeline_edges(path,data):
    out = {}
    slots = {}
    with (path/"simulation.log").open(encoding="utf-8") as log:
        for line in log:
            if not line.startswith(("DMA_PIPELINE ","DMA_PIPE_SLOT ")):
                continue
            group,device,*_ = line.split()
            entry=fields(line)
            key=device.removeprefix("system."),int(entry["tick"])
            check(key[0] in NPUS,f"Unknown source {path}/{key}")
            if group == "DMA_PIPELINE":
                check(key not in out,f"Duplicate pipeline state: {path}/{key}")
                out[key] = dict(core=entry,slots=[])
            else:
                ident=key,int(entry["slot"])
                check(ident not in slots and key in out,f"Duplicate or detached pipeline slot: {path}/{ident}")
                slots[ident] = entry
                out[key]["slots"].append(entry)
    check(set(out) == {(d,data[t]) for d in NPUS for t in ("roi_start","roi_end")},f"Missing pipeline endpoint ticks: {path}")
    for key,edge in out.items():
        core,states = edge["core"],edge["slots"]
        check(len(states) == 2 and {int(x["slot"]) for x in states} == {0,1} and int(core["weight_issued"]) == int(core["weight_received"]) == 4 and
              0 <= int(core["in_flight"]) <= 8 and 0 <= int(core["retained"]) <= 1,
              f"Invalid endpoint buffers: {path}/{key}")
        for s in states:
            a,b,c = (int(s[f"y_{k}"]) for k in ("responded","selected","ready"))
            check(0 <= a <= b <= c <= 16 and 0 <= int(s["x_responded"]) <= int(s["x_selected"]) <= 4 and
                  (s["y_tile"] != "free" or a == b == c == 0) and
                  (s["x_tile"] != "free" or int(s["x_selected"]) == int(s["x_responded"]) == 0),f"Invalid pipeline slot: {path}/{key}")
            if s["y_tile"] != "free":
                check((int(s["compute_done_tick"]) <= key[1]) == (c == 16),f"Ready rows expose the wrong computation phase: {path}/{s}")
    return out


def inventory(edge):
    core,states = edge["core"],edge["slots"]
    next_compute=int(core["next_compute"])
    x=4*(next_compute-int(core["completed"]))+int(core["weight_issued"])
    x+=sum(int(s["x_selected"]) for s in states if s["x_tile"] != "free" and int(s["x_tile"]) >= next_compute)
    return dict(x=x,**{k:sum(int(s[f"y_{k}"]) for s in states) for k in ("ready","selected","responded")})


def audit_npus(entry,path,data,proof,raw,adds,increments,edges):
    totals,details = [],[]
    existing = snapshots(path)
    for i,device in enumerate(NPUS):
        a,b = (edges[device,data[k]] for k in ("roi_start","roi_end"))
        ca,cb=a["core"],b["core"]
        current = dict(raw[-1],**adds[-1])
        raw_at=lambda k: current[f"system.{device}.{k}"]
        logs_a,logs_b = (existing[device,data[k]] for k in ("roi_start","roi_end"))
        ia,ib = inventory(a),inventory(b)
        d={k:ib[k]-v for k,v in ia.items()}
        tiles=raw_at("completedTiles")
        new,write,write_rx,write_ack = (raw_at(k) for k in ("newRequests","selectedWrites","writeRequests","writeResponses"))
        read_rx,read_ack,ready = (raw_at(k) for k in ("readRequests","readResponses","outputRowsReady"))
        ea,eb = int(ca["in_flight"]),int(cb["in_flight"])
        ra,rb = int(ca["retained"]),int(cb["retained"])
        for endpoint,core,iv in ((logs_a,ca,ia),(logs_b,cb,ib)):
            check(endpoint["inflight"] == int(core["in_flight"]) and endpoint["retained"] == int(core["retained"]) and
                  endpoint["completed"] == int(core["completed"]) and endpoint["output_credits"] == iv["selected"],f"Legacy/new endpoint mismatch {path}/{device}")
        check(tiles == int(cb["completed"])-int(ca["completed"]) and new-PER_TILE*tiles == d["x"]+d["selected"] == proof[f"{device}_unfinished_credit_delta"] and
              ready-16*tiles == d["ready"] and write-16*tiles == d["selected"] and write_ack-16*tiles == d["responded"] and new-write-4*tiles == d["x"] and
              new-read_rx-write_rx == raw_at("rejected")-raw_at("retries") == rb-ra and read_rx+write_rx-read_ack-write_ack == eb-ea,
              f"Independent row and transport inventories fail: {path}/{device}")
        early=raw_at("earlyWriteSelections")
        lead=raw_at("earlyWriteLeadTicks")
        check(0 <= early <= write and (early == 0) == (lead == 0) and 0 <= lead <= early*int(entry["cycles"])*1000 and
              (entry["granularity"] == "row" or early == 0),f"Impossible early-write counts: {path}/{device}")
        # Row inventory evolves independently of the port (selection may be retained,
        # and responses from a tile whose slot survives the boundary are counted here).
        start=ia.copy()
        for row in increments:
            prefix=f"{device}."
            complete=row[prefix+"completedTiles"]
            cut={"x":row[prefix+"newRequests"]-row[prefix+"selectedWrites"]-4*complete,
                 "ready":row[prefix+"outputRowsReady"]-16*complete,"selected":row[prefix+"selectedWrites"]-16*complete,
                 "responded":row[prefix+"writeResponses"]-16*complete}
            start={k:v+cut[k] for k,v in start.items()}
            check(4 <= start["x"] <= 20 and 0 <= start["responded"] <= start["selected"] <= start["ready"] <= 32,
                  f"Impossible per-slice pipeline state: {path}/{device}/{row['slice']}/{start}")
            row.update({f"{device}_{k}_occupancy_end":v for k,v in start.items()})
        check(start == ib,f"Derived endpoint does not match physical snapshot: {path}/{device}")
        totals.append(dict(case=entry["case"],device=device,blocks=tiles,selected_reads=new-write,ready_rows=ready,selected_rows=write,
                           accepted_rows=write_rx,responded_rows=write_ack,early_writes=early,early_lead_ps=lead,ready_to_select_ps=raw_at("writeReadyToGrantTicks"),
                           eligible_to_select_ps=raw_at("writeEligibleToGrantTicks"),select_to_accept_ps=raw_at("writeGrantToAcceptTicks"),
                           accept_to_response_ps=raw_at("writeAcceptToResponseTicks"),rejected=raw_at("rejected"),retries=raw_at("retries"),
                           unfinished_delta=d["x"]+d["selected"],in_flight_start=ea,in_flight_end=eb,retained_start=ra,retained_end=rb))
        details.append(dict(**totals[-1],accepted_reads=read_rx,responded_reads=read_ack,x_credit_delta=d["x"],y_ready_delta=d["ready"],
                            y_selected_delta=d["selected"],y_responded_delta=d["responded"],
                            ready_to_select_mean_ps=raw_at("writeReadyToGrantTicks")/write if write else "",
                            **{k:raw_at(k) for k in STATS_PER_NPU[7:]}))
    return totals,details


def legacy_check(entry,path,data,raw):
    old = Path(entry["source"])
    a = {k:v for k,v in data.items() if k not in NEW_INFO}
    check(a == info(old) and raw == blocks(old) and ring_lines(path) == ring_lines(old) and snapshots(path) == snapshots(old),
          f"Original 256-cycle block path changed: {path}")
    dumps,values = statistical_match(path,old)
    print(f"REGRESSION {entry['case']} = Stage 3, {SLICES} slices exact",flush=True)
    return dict(**labels(entry),reference=old.parent.name,matched_slices=SLICES,legacy_fields=len(FIELDS),sim_stat_values=values,
                stat_dumps=dumps,feedback_exact=1,delivery_exact=1,endpoints_exact=1,match=1)


def exact_replay_stats(path,parent):
    ignored = {k.decode() for k in COMPARED_HOST_STATS}
    exit_gauges,checked,chunks = 0,0,0
    for i,(a,b) in enumerate(zip(read_stat_blocks(path/"stats.txt"),read_stat_blocks(parent/"stats.txt"),strict=True),1):
        aa = {k:v for k,v in a.items() if k not in ignored}
        bb = {k:v for k,v in b.items() if k not in ignored}
        mismatch = {k for k in aa.keys()|bb.keys() if aa.get(k) != bb.get(k)}
        suspect = {k for k in mismatch if i == SLICES and EXIT_TAG_STAT.fullmatch(k.encode())}
        check(not mismatch-suspect,f"Block self-replay changed simulated counts: {path}/{i}/{sorted(mismatch-suspect)[:8]}")
        exit_gauges += len(suspect)
        checked += len(aa)-len(suspect)
        chunks += 1
    check(chunks == SLICES,f"Block replay stats do not cover the specified count: {path}")
    return checked,exit_gauges


def replay_check(entry,path,data,raw,extra,edges,parent):
    src = Path(parent["run"])
    father = info(src)
    raw_src = blocks(src)
    def parse_start(edge,tick):
        return [edge[d,tick] for d in NPUS]
    src_edges = pipeline_edges(src,father)
    src_begin,begin = father["roi_start"],data["roi_start"]
    same_streams = data["stream_start"] == father["stream_start"]
    same_npus = parse_start(edges,begin) == parse_start(src_edges,src_begin)
    same_slots = all(x["system.dma_budget.slots"] == y["system.dma_budget.slots"] for x,y in zip(raw,raw_src,strict=True))
    check(same_slots and begin == src_begin and father["workbegin_ticks"] == data["workbegin_ticks"],f"Replayed phases/gates differ: {path}")
    checked,exit_only = "",""
    block = entry["granularity"] == "block"
    if block:
        check(raw == raw_src and extra == extra_blocks(src) and edges == src_edges and same_streams and
              data["stream_end"] == father["stream_end"] and ring_lines(path) == ring_lines(src) and snapshots(path) == snapshots(src),
              f"Operational self-replay or endpoint mismatch: {path}")
        checked,exit_only=exact_replay_stats(path,src)
        print(f"SELF-REPLAY {entry['case']} = its block C1 source, {SLICES} exact slices",flush=True)
    receipt = dict(case=entry["case"],source=parent["case"],cycles=entry["cycles"],phase=entry["phase"],policy=entry["policy"],
                   granularity=entry["granularity"],tape_sha256=entry["tape_sha256"],slices=SLICES,same_start_tick=1,
                   same_periods=1,same_slots_each_slice=1,same_media_start=int(same_streams),same_npu_start=int(same_npus),
                   same_operational_counters=1 if block else "",same_endpoint_states=1 if block else "",sim_stat_values=checked,
                   terminal_cleanup_fields=exit_only,slots=raw[-1]["system.dma_budget.slots"],
                   grant_delta=raw[-1]["system.dma_budget.grants"]-raw_src[-1]["system.dma_budget.grants"],
                   isp_delivery_delta=raw[-1]["system.stream0.deliveredLines"]-raw_src[-1]["system.stream0.deliveredLines"],
                   display_delivery_delta=raw[-1]["system.stream1.deliveredLines"]-raw_src[-1]["system.stream1.deliveredLines"])
    return receipt


def evaluate(batch,entry,parent):
    path = Path(entry["run"])
    data,cfg = validate(entry,batch,parent)
    denom,cal = calibration()
    raw,extra = blocks(path),extra_blocks(path)
    live = entry["mode"] in LIVE
    ctrl = reconstruct(entry,data,raw,cal) if live else replay_waits(data,raw,cal)
    periods = [r["period_cycles"] for r in ctrl]
    check(len(periods) == SLICES and periods[0] == 24 and all(8 <= p <= 68 and not p%4 for p in periods),f"Illegal gate interval: {path}")
    plan = list(opportunities(periods,data))
    track = "live" if live else "replay"
    meta = dict(entry,track=track,fps=75,isp_phase_ticks=PHASES[entry["phase"]])
    _,proof,rows = point_metrics(meta,path,{**data,"replay_periods":periods},plan,SLICES,BASE)
    merge_controls(entry,data,ctrl,rows,raw,plan)
    transport_slices(rows,proof,path)
    media_occupancy(data,rows,path)
    for i,(sta,added,row) in enumerate(zip(raw,extra,rows,strict=True),1):
        before = raw[i-2] if i>1 else {}
        old = extra[i-2] if i>1 else {}
        check(all(sta[k] > before.get(k,0) for k in CORE_FIELDS) and
              all(sta[f"system.{c}.numCycles"]-before.get(f"system.{c}.numCycles",0) == 100_000 for c in CORES),f"A CPU did not execute a full slice: {path}/{i}")
        for key,value in added.items():
            delta=value-old.get(key,0)
            check(delta>=0,f"Counter decreased: {path}/{i}/{key}")
            row[key.removeprefix("system.")]=delta
    p_edges=pipeline_edges(path,data)
    totals,details=audit_npus(entry,path,data,proof,raw,extra,rows,p_edges)
    raster,_ = rasters(meta,path,data,rows)
    losses = miss_rows(path,entry["case"],cfg,data,rows,periods)
    windows = windows_for(meta,raw,denom,rows,losses)
    last = ctrl[-1]
    final_next=last["next_period_cycles"] if live else ""
    up=bool(live and final_next>periods[-1])
    down=bool(live and final_next<periods[-1])
    if live:
        counts = controller_counts(rows)
        check(counts["up_signals"] == counts["applied_up"]+counts["filtered_up"]+counts["upper_clamped"]+up and
              counts["down_signals"] == counts["applied_down"]+counts["lower_clamped"]+down,f"Feedback count not conserved: {path}")
    else:
        counts = {k:"" for k in ("up_signals","down_signals","applied_up","applied_down","filtered_up","upper_clamped","lower_clamped","entered_upper","entered_lower")}
    full,pre = windows["full"],windows["first17"]
    for window,lo,hi in WINDOWS:
        row=windows[window]
        row.update(cycles=entry["cycles"],granularity=entry["granularity"],mode=entry["mode"],
                   **{f"max_gap{i}_us":raw[hi-1][key]/1e6 if lo == 0 else "" for i,key in enumerate(GAPS)},
                   **{f"max_gap{i}_lower_us":row[f"npu{i}_max_empty_slices"]*100 for i in range(2)})
    worst = min((r[f"{c}_ratio"],r["slice"],i) for r in rows for i,c in enumerate(CORES))
    summary = dict(**labels(entry),track=track,**{k:full[k] for k in STAGE3_KEYS if k in full and k not in ("max_gap0_us","max_gap1_us")},
                   max_gap0_us=full["max_gap0_us"],max_gap1_us=full["max_gap1_us"],
                   pre_slots=pre["slots"],pre_npu0=pre["npu0_tiles"],pre_npu1=pre["npu1_tiles"],pre_isp_loss=pre["isp_loss"],pre_display_loss=pre["display_loss"],
                   **counts,slowest_core=min(range(4),key=lambda i:full[f"cpu{i}_ratio"]),worst_slice=worst[1],worst_slice_core=worst[2],peak_period=max(periods),min_period=min(periods))
    compact = dict(**labels(entry),**{k:proof[k] for k in ("slots","grants","idle",*(f"{tag}_requests" for tag in SOURCES),
                     "npu0_unfinished_credit_delta","npu1_unfinished_credit_delta","npu_credit_delta")},
                   slices_verified=SLICES,isp_deadlines=full["isp_raster_lines"],display_deadlines=full["display_raster_lines"],transport_matches=1,
                   block_boundary_matches=1,final_signal=last["signal"],final_period=periods[-1],final_decision_without_next_slice=final_next,
                   final_unapplied_up=int(up) if live else "",final_unapplied_down=int(down) if live else "")
    state = dict(case=entry["case"],workbegin=data["workbegin"],workbegin_ticks=data["workbegin_ticks"],roi_start=data["roi_start"],roi_end=data["roi_end"],
                 first_gate_tick=rows[0]["first_slot_tick"],streams_start=data["stream_start"],streams_end=data["stream_end"],
                 pipeline=[dict(device=key[0],tick=key[1],**value) for key,value in p_edges.items()])
    trajectory = dict(case=entry["case"],periods="|".join(map(str,periods)),feedback="".join(r["signal"] for r in ctrl),
                      worst_cores="".join(str(r["worst_core"]) for r in ctrl)) if live else None
    dst=batch/"analysis"/entry["case"]
    dst.mkdir(exist_ok=True,parents=True)
    atomic_csv(dst/"absolute_100us.csv",[dict(slice=i,absolute_tick=data["roi_start"]+r["simTicks"],**r,**x) for i,(r,x) in enumerate(zip(raw,extra,strict=True),1)])
    atomic_csv(dst/"increments_100us.csv",rows)
    regression=legacy_check(entry,path,data,raw) if entry["cycles"] == "256" and entry["granularity"] == "block" and live else None
    replay=replay_check(entry,path,data,raw,extra,p_edges,parent) if not live else None
    print(f"AUDIT {entry['case']} slots={full['slots']} tiles={full['npu0_tiles']}+{full['npu1_tiles']} cpu={full['min_ipc']:.6f} "
          f"loss={full['isp_loss']}/{full['display_loss']} pass={full['passes']}",flush=True)
    return dict(summary=summary,windows=windows,proof=dict(**labels(entry),**{k:v for k,v in proof.items() if k not in labels(entry)}),
                compact=compact,state=state,per_device=totals,device_detail=details,trajectory=trajectory,regression=regression,replay=replay,
                endpoints=[dict(x,cycles=entry["cycles"],granularity=entry["granularity"],mode=entry["mode"]) for x in endpoints(meta,path,data)],
                raster=dict(raster,granularity=entry["granularity"],mode=entry["mode"]),losses=losses)


def compare_pair(a,b):
    return dict(left=a["case"],right=b["case"],**difference(a,b),
                delta_total_tiles_per_ms=b["total_tiles_per_ms"]-a["total_tiles_per_ms"],
                delta_low_core_slices=b["low_core_slices"]-a["low_core_slices"],
                delta_worst_slice_ipc=b["worst_slice_ipc"]-a["worst_slice_ipc"],
                delta_isp_loss=b["isp_loss"]-a["isp_loss"],delta_display_loss=b["display_loss"]-a["display_loss"],
                delta_max_gap0_us=b["max_gap0_us"]-a["max_gap0_us"] if a["max_gap0_us"] != "" else "",
                delta_max_gap1_us=b["max_gap1_us"]-a["max_gap1_us"] if a["max_gap1_us"] != "" else "")


def start_flags(a,b):
    aa,bb = a["state"],b["state"]
    spine=lambda x:[p for p in x["pipeline"] if p["tick"] == x["roi_start"]]
    return dict(start_tick_equal=int(aa["roi_start"]==bb["roi_start"] and aa["first_gate_tick"]==bb["first_gate_tick"]),
                npu_start_equal=int(spine(aa)==spine(bb)),media_start_equal=int(aa["streams_start"]==bb["streams_start"]))


def comparisons(values):
    index = {v["summary"]["case"]:v for v in values}
    granular,confirm,rankings = [],[],[]
    for cycles,phase,policy in product(CYCLES,PHASES,POLICIES):
        for mode in (*LIVE,"replay"):
            block,row = (index[name(cycles,g,phase,policy,mode)] for g in GRANULARITIES)
            start = start_flags(block,row)
            check(start["start_tick_equal"],"The pair does not align to a common ROI or first gate")
            for win,_,_ in WINDOWS:
                a,b=block["windows"][win],row["windows"][win]
                if mode == "replay":
                    same_track_balance(a,b)
                granular.append(dict(cycles=cycles,phase=phase,policy=policy,mode=mode,window=win,**start,**compare_pair(a,b)))
        for g in GRANULARITIES:
            a,b = (index[name(cycles,g,phase,policy,m)] for m in LIVE)
            start=start_flags(a,b)
            check(all(start.values()),f"Confirmation mode changed warmup: {a['summary']['case']}")
            for win,_,_ in WINDOWS:
                confirm.append(dict(cycles=cycles,granularity=g,phase=phase,policy=policy,window=win,**start,
                                    **compare_pair(a["windows"][win],b["windows"][win])))
    for cycles,g,mode in product(CYCLES,GRANULARITIES,LIVE):
        for phase in PHASES:
            rt,guard=(index[name(cycles,g,phase,p,mode)] for p in POLICIES)
            for win,_,_ in WINDOWS:
                rankings.append(dict(cycles=cycles,granularity=g,mode=mode,held=phase,measurement="G-minus-RT",window=win,
                                     **compare_pair(rt["windows"][win],guard["windows"][win])))
        for policy in POLICIES:
            native,half=(index[name(cycles,g,p,policy,mode)] for p in PHASES)
            for win,_,_ in WINDOWS:
                rankings.append(dict(cycles=cycles,granularity=g,mode=mode,held=policy,measurement="half-minus-original",window=win,
                                     **compare_pair(native["windows"][win],half["windows"][win])))
    return granular,confirm,rankings


def process_attempts(batch,entries):
    out=[]
    for e in entries:
        for p in sorted((batch/"cases"/e["case"]).glob("attempt-*")):
            cols={}
            for tag in ("started","ended","status","failure"):
                f=p/f"{tag}.txt"
                cols[tag]=f.read_text().strip() if f.exists() else ""
            out.append(dict(case=e["case"],attempt=p.name,accepted=int(e["run"] == str(p)),**cols))
    return out


def write_chunks(batch,stem,records,size,columns=None):
    for i in range(0,len(records),size):
        atomic_csv(batch/f"{stem}-part{i//size+1}.csv",records[i:i+size],columns)


def export(batch,entries,values):
    granular,ctrl,rankings=comparisons(values)
    out = [v["summary"] for v in values]
    compact = [v["compact"] for v in values]
    trajectories = [v["trajectory"] for v in values if v["trajectory"]]
    old = [v["regression"] for v in values if v["regression"]]
    replays = [v["replay"] for v in values if v["replay"]]
    device = [r for v in values for r in v["per_device"]]
    check((len(out),len(trajectories),len(old),len(replays),len(device)) == (48,32,8,16,96) and
          sum(r["granularity"] == "block" and r["same_operational_counters"] == 1 for r in replays) == 8,"Incomplete receipt coverage")
    columns=(*labels(out[0]),"track",*STAGE3_KEYS)
    atomic_csv(batch/"results.csv",out,columns)
    ongoing = dict(results_partial=len(out),closed=len(trajectories),legacy_receipts=len(old),replay_receipts=len(replays),npu_rows=len(device))
    atomic_csv(batch/"audit_counts.csv",[ongoing])
    for key,data in (
        ("conservation_summary",compact),("conservation_details",[v["proof"] for v in values]),("row_counters",device),
        ("row_counters_detail",[r for v in values for r in v["device_detail"]]),("regression",old),("replay_receipts",replays),
        ("live_tracks",trajectories),("granularity_effects",granular),("confirmation_effects",ctrl),("policy_phase_rankings",rankings),
        ("granularity_full",[r for r in granular if r["window"] == "full"]),("confirmation_full",[r for r in ctrl if r["window"] == "full"]),
        ("policy_phase_full",[r for r in rankings if r["window"] == "full"]),("windows",[r for v in values for r in v["windows"].values()]),
        ("raster_phase",[v["raster"] for v in values]),("endpoint_states",[r for v in values for r in v["endpoints"]]),
        ("attempts",process_attempts(batch,entries)),("short_first_row_evidence",[r for r in csv_rows(BUILD/"all_rows.csv") if r["row"] == "0"]),
    ):
        atomic_csv(batch/f"{key}.csv",data)
    loss=[r for v in values for r in v["losses"]]
    atomic_csv(batch/"loss_events.csv",loss, None if loss else ("case","source","index","event","raster_tick","roi_elapsed_us","interval"))
    (batch/"pipeline_states.json").write_text(json.dumps([v["state"] for v in values],indent=2)+"\n",encoding="utf-8")
    write_chunks(batch,"results",out,16,columns)
    write_chunks(batch,"conservation",compact,16)
    write_chunks(batch,"row_counters",device,32)
    write_chunks(batch,"live_tracks",trajectories,6)
    (batch/"row_observation_scope.txt").write_text(EARLY_TRACE_LIMIT+"\n",encoding="utf-8")


def audit(batch,follow,jobs):
    values,pending={},{}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        while len(values) < 48:
            entries=csv_rows(batch/"manifest.csv")
            check(len(entries)==len({e["case"] for e in entries})==48,"Case count or labels invalid")
            by_case={e["case"]:e for e in entries}
            check(not any(e["status"]=="failed" for e in entries),"Inspect the simulation failure records before audit")
            for e in entries:
                case=e["case"]
                if e["status"]=="complete" and case not in values and case not in pending.values():
                    pending[pool.submit(evaluate,batch,e,by_case.get(e["tape_source"]))]=case
            if pending:
                done,_ = wait(pending,return_when=FIRST_COMPLETED)
                for f in done:
                    values[pending.pop(f)]=f.result()
                atomic_csv(batch/"results-partial.csv",[v["summary"] for v in values.values()])
                for key,tag in (("regression_partial","regression"),("replay_receipts_partial","replay")):
                    proof=[v[tag] for v in values.values() if v[tag]]
                    if proof:
                        atomic_csv(batch/f"{key}.csv",proof)
            elif follow:
                time.sleep(5)
            else:
                check(False,"Some simulations have not yet exited")
    export(batch,entries,[values[e["case"]] for e in entries])
    print("ACCEPTED 48 cases, 8 Stage 3 regressions, 8 block self-replays and 8 row replays",flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("--jobs",type=int,default=5)
    parser.add_argument("--follow",action="store_true")
    args=parser.parse_args()
    check(1<=args.jobs<=6,"Use at most six audit workers")
    audit(args.batch.resolve(),args.follow,args.jobs)
