"""Validate live output-mode ownership, carried transfers, and the sixteen 4E pairs."""

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from check_run import read_stat_blocks
from dram_forensics import command_from
from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, blocks, remove_options
from media_generalization_metrics import CORES, CORE_FIELDS
from media_order_cross_metrics import SOURCES, cfg_equal, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_common_warmup_metrics import calibration, fields, windows_for
from phase_reversal_stage1 import BASE, CALIBRATION, PHASES, POLICIES, SLICES, option
from phase_reversal_stage1_metrics import IDENTITY, endpoints, region_lines, ring_lines, transport_slices
from phase_reversal_stage2_metrics import media_occupancy, validate_hardware
from phase_reversal_stage3_metrics import controller_counts, merge_controls, reconstruct
from phase_reversal_stage4c_full_metrics import NPUS, STAGE3_KEYS, audit_npus, extra_blocks, pipeline_edges, write_chunks
from phase4e.run_cases import CONFIG_NAME, FULL, HISTORIES, labels
from scale_metrics import SNAP, check


def records(run):
    grouped = defaultdict(list)
    with (run / "simulation.log").open(encoding="utf-8") as f:
        for line in f:
            if line.startswith(("E_", "BUDGET_", "NPU_TRACE ", "ROW_DMA ")):
                tag, *tokens = line.split()
                value = fields(line)
                if tokens[0].startswith("system."):
                    value["device"] = tokens[0].removeprefix("system.")
                if tag in ("ROW_DMA", "NPU_TRACE"):
                    value["event"] = tokens[1]
                grouped[tag].append(value)
    return grouped


def one(rows, **query):
    found = [row for row in rows if all(row.get(k) == str(v) for k,v in query.items())]
    check(len(found) == 1, f"Expected one record for {query}, got {len(found)}")
    return found[0]


def ints(row, names):
    return [int(row[name]) for name in names.split()]


def by_edge(rec, device, edge, expected_mode, cut, tick):
    state = one(rec["E_NPU_SNAP"], device=device, edge=edge)
    check(int(state["tick"]) == tick and int(state["mode"]) == expected_mode, f"Wrong endpoint: {device}/{edge}")
    slots = [one(rec["E_NPU_SLOT"], device=device, edge=edge, slot=i) for i in range(2)]
    packets = [r for r in rec["E_NPU_PACKET"] if (r["device"], r["edge"]) == (device, edge)]
    check(sum(p["retained"] == "0" for p in packets) == int(state["in_flight"]) <= 8 and
          sum(p["retained"] == "1" for p in packets) == int(state["retained"]) <= 1 and
          all(0 <= int(p["grant"]) <= tick and (p["retained"] == "1" or int(p["grant"]) <= int(p["accept"]) <= tick) for p in packets),
          f"Incomplete accepted/retained packet snapshot: {device}/{edge}")
    used = {}
    for s in slots:
        ready, selected, returned, start, done, row, origin = ints(s,"y_ready y_issued y_received y_start y_done y_row y_roi")
        row_ticks = list(map(int,s["row_ticks"].split("|")))
        if s["y"] == "-":
            check((ready,selected,returned,start,done,row,origin) == (0,)*7 and not any(row_ticks), f"Dirty released output: {s}")
            continue
        idx, tile = int(s["slot"]), int(s["y"])
        check(0 <= returned <= selected <= ready <= 16 and done-start == 256_000 and start <= tick and
              (start >= cut if origin else start <= cut), f"Output ownership or inventory: {s}")
        active = int(state["computing"]) == idx
        check((ready < 16) == active and (tick <= done if active else tick >= done), f"Incorrect active output: {s}")
        row_expected = [start+16_000*(n+1) if row and n < ready else 0 for n in range(16)]
        check(row_expected == row_ticks and all(t <= tick for t in row_ticks), f"Row visibility schedule mismatch: {s}")
        if active:
            check(int(state["compute_due"]) == done and int(state["row_due"]) ==
                  (start+16_000*(ready+1) if row and ready < 15 else 0), f"Scheduled compute/row event changed: {s}")
        outstanding = [int(p["line"]) for p in packets if p["kind"] == "2" and int(p["slot"]) == idx]
        check(len(outstanding) == len(set(outstanding)) == selected-returned and all(0 <= n < selected for n in outstanding),
              f"Selected and returned row identities disagree: {s}")
        used[tile] = dict(s, outstanding=outstanding,
                          waiting=[int(p["line"]) for p in packets if p["kind"] == "2" and p["retained"] == "1" and int(p["slot"]) == idx])
    return dict(state=state, slots=slots, packets=packets), used


def carry_check(rec, device, start, end, warm, roi, cut):
    carried = [r for r in rec["E_CARRY"] if r["device"] == device]
    events = Counter()
    for tile,s in start.items():
        row_mode, begin, done = ints(s,"y_row y_start y_done")
        check(row_mode == warm and s["y_roi"] == "0", f"Output at boundary did not latch warm mode: {device}/{tile}")
        ready, issued = ints(s,"y_ready y_issued")
        returned = set(range(issued)) - set(s["outstanding"])
        accepted = set(range(issued)) - set(s["waiting"])
        computed = ready == 16
        released = False
        for e in (e for e in carried if int(e["tile"]) == tile):
            row, tick = ints(e,"row tick")
            event = e["event"]
            events[event] += 1
            check(int(e["mode"]) == warm and tick >= cut and not released and 0 <= row < 16, f"Carried tile was reinterpreted: {e}")
            if event == "ready":
                due = begin + 16_000*(row+1) if row_mode else done
                check(row == ready and tick == due, f"Carried tile lost its row event: {e}")
                ready += 1
            elif event == "compute_done":
                check(not computed and ready == 16 and tick == done, f"Carried compute completion moved: {e}")
                computed = True
            elif event == "selected":
                check(row == issued and row < ready and (row_mode or computed), f"Selected a row before visibility: {e}")
                issued += 1
            elif event == "accepted":
                check(row < issued and row not in accepted, f"Invalid acceptance of carried row: {e}")
                accepted.add(row)
            elif event == "response":
                check(row in accepted and row not in returned, f"Invalid response of carried row: {e}")
                returned.add(row)
            elif event == "release":
                check(computed and len(returned) == len(accepted) == ready == issued == 16, f"Premature carried release: {e}")
                released = True
            else:
                check(event in ("retry", "rejected") and row < issued and row not in accepted, f"Incorrect retained carried packet: {e}")
        if released:
            check(tile not in end, f"Carried output remained after release: {device}/{tile}")
        else:
            check(tile in end and ints(end[tile],"y_ready y_issued y_received") == [ready, issued, len(returned)] and
                  end[tile]["y_row"] == str(warm) and end[tile]["y_roi"] == "0", f"Carried output endpoint disagrees: {device}/{tile}")
    check(all(int(e["tile"]) in start for e in carried) and all(int(s["y_row"]) == (roi if s["y_roi"] == "1" else warm)
                                                               for s in end.values()), f"Output origin mismatch: {device}")
    return events


def device_audit(rec, entry, data, dev, warm_slots, roi_slots, stat):
    cut, end = data["roi_start"],data["roi_end"]
    warm,roi = (int(x == "R") for x in entry["transition"])
    start_snapshot,start = by_edge(rec,dev,"start",warm,cut,cut)
    end_snapshot,tail = by_edge(rec,dev,"end",roi,cut,end)
    switch = one(rec["E_SWITCH"],device=dev)
    check(ints(switch,"tick from to next_tile") == [cut,warm,roi,int(start_snapshot["state"]["next_compute"])], f"Missed explicit boundary: {dev}")
    carried = carry_check(rec,dev,start,tail,warm,roi,cut)
    before,after = [one(rec["E_NPU_COUNTS"],window=i,device=dev) for i in range(2)]
    mon = lambda label: int(stat[f"system.{dev}.{label}"])
    for raw,slots in ((before,warm_slots),(after,roi_slots)):
        early,equal,eligible,candidates,equal_slots,chosen,equal_chosen,ready,early_ready,selected,lead = ints(raw,
            "early equal_selected eligible candidates equal wins equal_wins ready early_ready selected lead_ps")
        check(early == chosen <= candidates and equal == equal_chosen <= equal_slots and candidates+equal_slots <= eligible <= slots and
              early+equal <= selected and 0 <= early_ready <= ready and (early == 0) == (lead == 0), f"Candidate and grant counts disagree: {entry['case']}/{dev}")
        if early:
            at,done,tile,line = map(int,raw["first_early"].split("|"))
            check(0 < done-at <= 256_000 and 0 <= line < 15 and (at <= cut if raw is before else at >= cut), f"Bad early-write witness: {dev}")
        else:
            check(raw["first_early"] == "-", f"An empty count had a witness: {dev}")
    new_start = one(rec["E_FIRST"],device=dev)
    start_count = int(start_snapshot["state"]["next_compute"])
    end_count = int(end_snapshot["state"]["next_compute"])
    check(ints(before,"b_starts r_starts")[warm] == start_count and ints(before,"b_starts r_starts")[1-warm] == 0 and
          ints(after,"b_starts r_starts")[roi] == end_count-start_count and ints(after,"b_starts r_starts")[1-roi] == 0 and
          ints(new_start,"tile mode tick done") == [start_count,roi,int(after["first_roi_start"]),int(new_start["tick"])+256_000] and
          int(new_start["tick"]) >= cut and int(after["first_roi_tile"]) == start_count, f"New starts were not owned by their selected mode: {dev}")
    for name,index in (("b",0),("r",1)):
        active = lambda tiles, snapshot: sum(int(s["slot"]) == int(snapshot["state"]["computing"]) and int(s["y_row"]) == index
                                             for s in tiles.values())
        start_active,end_active = active(start,start_snapshot),active(tail,end_snapshot)
        check(int(before[f"{name}_starts"])-int(before[f"{name}_finishes"]) == start_active and
              int(after[f"{name}_starts"])-int(after[f"{name}_finishes"]) == end_active-start_active,
              f"Compute event inventory by latched mode is inconsistent: {entry['case']}/{dev}/{name}")
    check(ints(after,"old_ready old_selected old_responses old_completed") == [carried[k] for k in ("ready","selected","response","release")] and
          ints(after,"ready selected responses eligible early lead_ps") == [mon(k) for k in
              ("outputRowsReady","selectedWrites","writeResponses","writeEligibleSlots","earlyWriteSelections","earlyWriteLeadTicks")],
          f"Window or legacy write counts differ: {entry['case']}/{dev}")
    compact = dict(case=entry["case"],device=dev,warm_early=before["early"],roi_early=after["early"],
                   warm_candidates=before["candidates"],roi_candidates=after["candidates"],warm_equal_tick=before["equal"],roi_equal_tick=after["equal"],
                   first_new_tile=new_start["tile"],first_new_tick=new_start["tick"],warm_slots=warm_slots,roi_slots=roi_slots,
                   carry_at_start=len(start),carry_computing=int(int(start_snapshot["state"]["computing"]) >= 0),
                   carry_at_end=sum(r["y_roi"] == "0" for r in tail.values()),carry_verified=1)
    compact.update({f"{prefix}_{k}": raw[k] for prefix,raw in (("warm",before),("roi",after)) for k in
                    ("b_starts","r_starts","b_finishes","r_finishes","ready","early_ready","eligible","selected","responses",
                     "equal_selected","lead_ps","first_early")})
    compact.update({k:after[k] for k in ("old_ready","old_selected","old_responses","old_completed")})
    return compact, dict(start=start_snapshot,end=end_snapshot,switch=switch,first=new_start,warm=before,roi=after)


def probe_stats(run, elapsed):
    result = [s for s in read_stat_blocks(run/"stats.txt") if s.get("simTicks") == str(elapsed)]
    check(result, f"Missing probe stats: {run}")
    return dict(result[-1])


def probes(batch):
    stage = batch / "probe_runs"
    entries = csv_rows(stage/"manifest.csv")
    check(len(entries) == 4, "Missing four probe cases")
    result = []
    counts = []
    for entry in entries:
        run = Path(entry["run"])
        data = info(run)
        rec = records(run)
        boundary, gate = one(rec["BUDGET_BOUNDARY"]), rec["E_GATE"][-1]
        elapsed = data["roi_end"]-data["roi_start"]
        stats = probe_stats(run,elapsed)
        check(successful(run) and data["phase4e_history"] == entry["transition"] and
              int(gate["slots"]) == int(stats["system.dma_budget.slots"]) and len(rec["E_GATE"]) == data["roi_slices"], f"Probe lifecycle failed: {run}")
        names = ("npu",) if data["npu_count"] == 1 else NPUS
        devices = [device_audit(rec,entry,data,name,int(boundary["slots"]),int(gate["slots"]),stats)[0] for name in names]
        warm_early,roi_early = (sum(int(r[f"{k}_early"]) for r in devices) for k in ("warm","roi"))
        warm_candidates,roi_candidates = (sum(int(r[f"{k}_candidates"]) for r in devices) for k in ("warm","roi"))
        crossing = sum(r["carry_computing"] for r in devices)
        if entry["kind"] == "single":
            check(crossing == 1 and (roi_early > 0 if entry["transition"] == "BR" else warm_early > 0) and
                  warm_candidates+roi_candidates > 0 and bool(rec["ROW_DMA"]), f"Short probe did not exercise active crossing and true candidates: {run}")
        counts.extend(devices)
        result.append(dict(**labels(entry),kind=entry["kind"],probe_warmup_ps=entry["probe_warmup_ps"],roi_ps=elapsed,
                           warm_early=warm_early,roi_early=roi_early,warm_candidates=warm_candidates,roi_candidates=roi_candidates,
                           carry_computing=crossing,carry_tiles=sum(r["carry_at_start"] for r in devices),
                           warm_hash=boundary["hash"],roi_hash=gate["hash"],started=entry["started"],ended=entry["ended"],pass_audit=1))
    atomic_csv(batch/"probe_audit.csv",result)
    atomic_csv(batch/"probe_counts.csv",counts)
    print("4E short probes accepted",flush=True)


def validate_main(batch,entry,run):
    source = Path(entry["source"])
    cfg,old_cfg = configuration(run),configuration(source)
    gate = cfg["system.dma_budget"]
    check(gate.getboolean("trace_warmup") and not gate.getboolean("unified_rt_warmup") and gate.getint("period_cycles") == 24 and
          all(cfg[f"system.{n}"].getint("compute_cycles") == 256 and cfg[f"system.{n}"].getint("max_in_flight") == 8 and
              cfg[f"system.{n}"].getboolean("row_output") == (entry["transition"][0] == "R") for n in NPUS), f"Changed active SoC input: {run}")
    gate["trace_warmup"] = old_cfg["system.dma_budget"]["trace_warmup"]
    check(cfg_equal(cfg,old_cfg),f"Only the diagnostic trace switch may alter config.ini: {run}")
    for baseline in (BASE,CALIBRATION):
        validate_hardware(cfg,configuration(baseline))
    cmd,old_cmd = command_from(run),command_from(source)
    allowed = ("--phase4e-history", "--gem5-source")
    normalize = lambda a: [x for x in remove_options(a[3:],allowed) if x != "--row-output"]
    check(cmd[2] == str(batch/CONFIG_NAME) and normalize(cmd) == normalize(old_cmd) and
          option(cmd,"--phase4e-history") == entry["transition"] and option(cmd,"--feedback-up-confirm") == "1" and
          option(cmd,"--feedback-baseline") == str(CALIBRATION/"stats.txt"),f"An experiment input changed: {run}")
    data,prior = info(run),info(source)
    check(successful(run) and data["cause"] == "simulate() limit reached" and all(data[k] == prior[k] for k in IDENTITY) and len(data["feedback"]) == SLICES and
          not data["replay_periods"] and data["roi_start"]-data["workbegin"] == 50_000_000 and
          data["roi_end"]-data["roi_start"] == SLICES*SLICE_TICKS and data["clock_period_ticks"] == 1000 and
          data["phase4e_history"] == entry["transition"] and region_lines(run) == region_lines(source) and
          len(region_lines(run)) == 4 and all(same_cpu_pair(data,info(p)) for p in (BASE,CALIBRATION)),f"Changed ROI, CPU pair or physical region: {run}")
    # The archived arm was chosen by the warmup letter. Switching must preserve its start state.
    cut = data["roi_start"]
    initial = lambda p: [line for line in ring_lines(p) if f"tick={cut} " in line]
    check(data["stream_start"] == prior["stream_start"] and initial(run) == initial(source), f"Warmup changed before the switch: {run}")
    return data, prior, cfg


def gate_audit(rec, data, rows, path):
    warm,first = one(rec["BUDGET_BOUNDARY"]),next(r for r in rec["BUDGET_ROI_SLOT"] if r["first_slot"] == "1")
    cut = data["roi_start"]
    check(ints(warm,"tick previous next slots unified period") == [cut,cut-8_000,cut+16_000,2084,0,24] and
          int(first["tick"]) == cut+16_000, f"Warmup boundary or scheduled first slot differs: {path}")
    slots,grants = 0,0
    deltas = rec["E_GATE"]
    for row,gate,control in zip(rows,deltas,data["feedback"],strict=True):
        slots += row["slots"]
        grants += row["grants"]
        period = row["period_cycles"]
        last = row["first_slot_tick"]+(row["slots"]-1)*period*1000
        active_after = control["next_period_cycles"] if row["slice"] < SLICES else period
        check(ints(gate,"tick previous next period slots grants") == [control["tick"],last,row["carried_next_slot_tick"],active_after,slots,grants],
              f"Measured gate boundary does not match its carried event: {path}/{row['slice']}")
        row["roi_hash"] = gate["hash"]
    return warm,first,deltas


def media_edge(rec,data):
    observed = {}
    for key in ("start","end"):
        tick=data[f"roi_{key}"]
        media=[one(rec["E_MEDIA"],device=f"stream{i}",tick=tick) for i in range(2)]
        check([list(map(int,r["snapshot"].split("|"))) for r in media] == data[f"stream_{key}"], f"Media snapshot differs at {key}")
        observed[key] = dict(core=media,lines=[r for r in rec["E_MEDIA_LINE"] if int(r["tick"]) == tick])
    return observed


def old_regression(entry,run,data,prior,raw):
    path=Path(entry["source"])
    before=blocks(path)
    previous=one(csv_rows(FULL/"results.csv"),case=path.parent.name)
    feedback_equal=data["feedback"] == prior["feedback"]
    endpoints_equal=ring_lines(run) == ring_lines(path) and snapshots(run) == snapshots(path) and data["stream_end"] == prior["stream_end"]
    delivery_equal=all(raw[-1][f"system.stream{i}.{field}"] == before[-1][f"system.stream{i}.{field}"] for i in range(2)
                       for field in ("rasterLines","deliveredLines","overflowLines","underflowLines"))
    checkpoints=first_core_difference(before,raw)
    out=dict(**labels(entry),reference=path.parent.name,matched_fields=len(FIELDS),matched_slices=SLICES if not checkpoints[0] else checkpoints[0]-1,
             first_difference_slice=checkpoints[0],first_difference_field=checkpoints[1],feedback_exact=int(feedback_equal),
             delivery_exact=int(delivery_equal),endpoints_exact=int(endpoints_equal),stats_exact=int(not checkpoints[0]),
             source_pass=previous["passes"],matches=int(not checkpoints[0] and feedback_equal and delivery_equal and endpoints_equal))
    return out


def first_core_difference(left,right):
    for i,(a,b) in enumerate(zip(left,right,strict=True),1):
        changed=[k for k in FIELDS if a[k] != b[k]]
        if changed:
            return i,changed[0],a[changed[0]],b[changed[0]],len(changed)
    return 0,"","","",0


def first_difference(left,right):
    return next((i for i,(a,b) in enumerate(zip(left,right,strict=True),1) if a != b),0)


def evaluate(batch,entry):
    run=Path(entry["run"])
    data,prior,cfg=validate_main(batch,entry,run)
    raw,extra=blocks(run),extra_blocks(run)
    denom,wait=calibration()
    control=reconstruct(entry,data,raw,wait)
    periods=[r["period_cycles"] for r in control]
    plan=list(opportunities(periods,data))
    meta=dict(entry,track="live",warmup="native",fps=75,isp_phase_ticks=PHASES[entry["phase"]])
    _,proof,rows=point_metrics(meta,run,{**data,"replay_periods":periods},plan,SLICES,BASE)
    merge_controls(entry,data,control,rows,raw,plan)
    transport_slices(rows,proof,run)
    media_occupancy(data,rows,run)
    rec=records(run)
    warm,first,gates=gate_audit(rec,data,rows,run)
    warm_slots,roi_slots=int(warm["slots"]),int(gates[-1]["slots"])
    for i,(a,b,row) in enumerate(zip(raw,extra,rows,strict=True)):
        older=raw[i-1] if i else {}
        eb=extra[i-1] if i else {}
        check(all(a[k] > older.get(k,0) for k in CORE_FIELDS) and
              all(a[f"system.{c}.numCycles"]-older.get(f"system.{c}.numCycles",0) == 100_000 for c in CORES),f"Missing live CPU in {run}/{i+1}")
        for key,value in b.items():
            delta=value-eb.get(key,0)
            check(delta>=0,f"Counter fell: {run}/{i+1}/{key}")
            row[key.removeprefix("system.")]=delta
    edges=pipeline_edges(run,data)
    # An old R tile may still issue early writes after a switch to B.
    totals,details=audit_npus(dict(entry,granularity="row" if "R" in entry["transition"] else "block"),run,data,proof,raw,extra,rows,edges)
    counters,device_state=[],{}
    combined=raw[-1]|extra[-1]
    for device in NPUS:
        compact,state=device_audit(rec,entry,data,device,warm_slots,roi_slots,combined)
        counters.append(compact)
        device_state[device]=state
    streams=media_edge(rec,data)
    raster,_=rasters(meta,run,data,rows)
    losses=miss_rows(run,entry["case"],cfg,data,rows,periods)
    windows=windows_for(meta,raw,denom,rows,losses)
    full,pre=windows["full"],windows["first17"]
    check(full["isp_raster_lines"] == full["display_raster_lines"] == 2754,f"Wrong deadline count: {run}")
    for i in range(2):
        a,b=(data[f"stream_{k}"][i] for k in ("start","end"))
        states=[dict(zip(SNAP,v,strict=True)) for v in (a,b)]
        check(all(raw[-1][f"system.stream{i}.{tag}"] == states[1][key]-states[0][key]
                  for tag,key in (("rasterLines","raster"),("deliveredLines","delivered"),("overflowLines","overflow"),("underflowLines","underflow"))),
              f"Media delivery does not match ends: {run}")
    for index,k in enumerate(GAPS):
        full[f"max_gap{index}_us"]=raw[-1][k]/1e6
    worst=min((r[f"{c}_ratio"],r["slice"],i) for r in rows for i,c in enumerate(CORES))
    counts=controller_counts(rows)
    final=control[-1]
    check(counts["up_signals"] == counts["applied_up"]+counts["upper_clamped"]+counts["filtered_up"]+(final["next_period_cycles"]>periods[-1]) and
          counts["down_signals"] == counts["applied_down"]+counts["lower_clamped"]+(final["next_period_cycles"]<periods[-1]),
          f"Feedback command counts do not close: {run}")
    summary=dict(**labels(entry),**{k:full[k] for k in STAGE3_KEYS if k in full},
                 pre_slots=pre["slots"],pre_npu0=pre["npu0_tiles"],pre_npu1=pre["npu1_tiles"],pre_isp_loss=pre["isp_loss"],pre_display_loss=pre["display_loss"],
                 **counts,slowest_core=min(range(4),key=lambda i:full[f"cpu{i}_ratio"]),worst_slice=worst[1],worst_slice_core=worst[2],
                 peak_period=max(periods),min_period=min(periods))
    conserve=dict(case=entry["case"],**{k:proof[k] for k in ("slots","grants","idle",*(f"{s}_requests" for s in SOURCES),
                "npu0_unfinished_credit_delta","npu1_unfinished_credit_delta","npu_credit_delta")},
                isp_deadlines=2754,display_deadlines=2754,retry_and_inflight_match=1,endpoint_credit_match=1,segments_checked=SLICES)
    trace=dict(case=entry["case"],periods="|".join(map(str,periods)),feedback="".join(r["signal"] for r in control),
               worst_cores="".join(str(r["worst_core"]) for r in control))
    receipt=dict(**labels(entry),warm_hash=warm["hash"],roi_hash=gates[-1]["hash"],roi_start=data["roi_start"],roi_end=data["roi_end"],
                 first_slot_tick=first["tick"],first_slot_source=first["source_code"],warm_grants=warm["grants"],warm_slots=warm_slots,
                 roi_grants=gates[-1]["grants"],roi_slots=roi_slots,warm_turn=warm["turn"],warm_ages=warm["ages"],warm_npu_turn=warm["npu_turn"],
                 warm_start_computing= sum(r["carry_computing"] for r in counters),
                 started=entry["started"],ended=entry["ended"],source=entry["source"])
    dst=batch/"analysis"/entry["case"]
    dst.mkdir(parents=True,exist_ok=True)
    atomic_csv(dst/"absolute_100us.csv",[dict(slice=i,absolute_tick=data["roi_start"]+r["simTicks"],**r,**x) for i,(r,x) in enumerate(zip(raw,extra,strict=True),1)])
    atomic_csv(dst/"increments_100us.csv",rows)
    atomic_csv(dst/"gate_checkpoints.csv",gates)
    atomic_csv(dst/"carried_events.csv",rec["E_CARRY"],None if rec["E_CARRY"] else ("device","event","tile","row","mode","tick"))
    state=dict(warm=warm,first=first,media=streams,devices=device_state,workbegin_ticks=data["workbegin_ticks"])
    return dict(summary=summary,conserve=conserve,receipt=receipt,state=state,trace=trace,counters=counters,raw=raw,data=data,proof=proof,
                windows=windows,losses=losses,raster=raster,totals=totals,details=details,hashes=[r["hash"] for r in gates],
                endpoints=endpoints(meta,run,data),regression=old_regression(entry,run,data,prior,raw) if len(set(entry["transition"])) == 1 else None)


def same_start(a,b):
    x,y = a["state"],b["state"]
    return (x["warm"] == y["warm"] and x["media"]["start"] == y["media"]["start"] and x["workbegin_ticks"] == y["workbegin_ticks"] and
            all(x["devices"][n]["start"] == y["devices"][n]["start"] for n in NPUS))


def contrast(a,b,axis):
    left,right=(r["summary"] for r in (a,b))
    same_initial=same_start(a,b)
    if axis == "roi":
        check(same_initial and a["receipt"]["first_slot_tick"] == b["receipt"]["first_slot_tick"],f"Unpaired warmup: {right['case']}")
    seg,field,lv,rv,fields_changed=first_core_difference(a["raw"],b["raw"])
    n0,n1=[r["npu0_tiles"]+r["npu1_tiles"] for r in (left,right)]
    keys=("slots","grants","min_ipc","worst_slice_ipc","low_slices","low_core_slices","npu0_tiles","npu1_tiles","max_gap0_us","max_gap1_us","isp_loss","display_loss")
    return dict(phase=left["phase"],policy=left["policy"],axis=axis,left=left["transition"],right=right["transition"],
                same_warm_start=int(same_initial),same_warm_hash=int(a["receipt"]["warm_hash"] == b["receipt"]["warm_hash"]),
                same_roi_hash=int(a["receipt"]["roi_hash"] == b["receipt"]["roi_hash"]),same_63_fields=int(not seg),
                first_stat_slice=seg,first_stat=field,first_stat_left=lv,first_stat_right=rv,first_stat_fields=fields_changed,
                first_hash_slice=first_difference(a["hashes"],b["hashes"]),
                first_feedback_slice=first_difference(a["data"]["feedback"],b["data"]["feedback"]),
                first_period_slice=first_difference(a["trace"]["periods"].split("|"),b["trace"]["periods"].split("|")),
                same_media_end=int(a["data"]["stream_end"] == b["data"]["stream_end"]),same_operational_endpoints=int(all(
                    {k:v for k,v in x.items() if k not in ("case",)} == {k:v for k,v in y.items() if k not in ("case",)}
                    for x,y in zip(a["endpoints"],b["endpoints"],strict=True))),
                left_total=n0,right_total=n1,delta_total=n1-n0,left_pass=left["passes"],right_pass=right["passes"],
                pct_if_both_pass=100*(n1-n0)/n0 if n0 and left["passes"] and right["passes"] else "",
                **{f"delta_{k}":right[k]-left[k] for k in keys})


def audit(batch,jobs):
    entries=csv_rows(batch/"manifest.csv")
    check(len(entries)==16 and all(r["status"]=="complete" for r in entries),"All sixteen runs must be complete")
    measured={}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        tasks={pool.submit(evaluate,batch,e):e for e in entries}
        for f in as_completed(tasks):
            row=tasks[f]
            measured[row["case"]]=value=f.result()
            print(f"AUDIT {row['case']} tiles={value['summary']['npu0_tiles']}+{value['summary']['npu1_tiles']} pass={value['summary']['passes']}",flush=True)
            atomic_csv(batch/"results-partial.csv",[v["summary"] for v in measured.values()])
    values=[measured[row["case"]] for row in entries]
    for label,key in (("results","summary"),("conservation","conserve"),("receipts","receipt")):
        atomic_csv(batch/f"{label}.csv",[v[key] for v in values])
    write_chunks(batch,"tracks",[v["trace"] for v in values],4)
    atomic_csv(batch/"tracks.csv",[v["trace"] for v in values])
    for name,key in (("row_counts","counters"),("row_stats","details"),("endpoints","endpoints")):
        rows=[r for v in values for r in v[key]]
        atomic_csv(batch/f"{name}.csv",rows)
        if name == "row_counts":
            write_chunks(batch,name,rows,16)
    atomic_csv(batch/"windows.csv",[w for v in values for w in v["windows"].values()])
    atomic_csv(batch/"raster.csv",[v["raster"] for v in values])
    losses=[r for v in values for r in v["losses"]]
    atomic_csv(batch/"loss_events.csv",losses,None if losses else ("case","source","index","event","raster_tick","roi_elapsed_us","interval"))
    atomic_csv(batch/"conservation_details.csv",[v["proof"] for v in values])
    (batch/"startup_and_end_state.json").write_text(json.dumps({v["summary"]["case"]:v["state"] for v in values},indent=2)+"\n",encoding="utf-8")
    comparisons,warm_effect=[],[]
    for phase in PHASES:
        for policy in POLICIES:
            by={key:measured[f"{phase}-{policy}-{key}"] for key in HISTORIES}
            comparisons.extend(contrast(by[a],by[b],"roi") for a,b in (("BB","BR"),("RB","RR")))
            warm_effect.extend(contrast(by[a],by[b],"warmup") for a,b in (("BB","RB"),("BR","RR")))
    atomic_csv(batch/"roi_pairs.csv",comparisons)
    atomic_csv(batch/"warmup_pairs.csv",warm_effect)
    refs=[v["regression"] for v in values if v["regression"]]
    atomic_csv(batch/"regression.csv",refs)
    check(len(refs)==8 and all(r["matches"] for r in refs),"The eight 4C regression receipts must match")
    print("ACCEPTED 16 main cases, 8 exact 4C controls, and 8 same-warmup pairs",flush=True)


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("batch",type=Path)
    view=p.add_mutually_exclusive_group()
    view.add_argument("--probes",action="store_true")
    view.add_argument("--only-case",help="Check one completed run while preserving the full-batch tables")
    p.add_argument("--jobs",type=int,default=4)
    a=p.parse_args()
    if a.probes:
        probes(a.batch.resolve())
    elif a.only_case:
        batch=a.batch.resolve()
        entry=one(csv_rows(batch/"manifest.csv"),case=a.only_case,status="complete")
        value=evaluate(batch,entry)
        if value["regression"]:
            check(value["regression"]["matches"],f"The 4C anchor differs: {a.only_case}")
        print(json.dumps({k:value[k] for k in ("summary","conserve","counters","regression")},indent=2))
    else:
        audit(a.batch.resolve(),a.jobs)
