"""Audit the Stage 1 warmup supplement against the Stage 1 and Stage 4C archives."""

import argparse
import hashlib
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import lru_cache
from itertools import combinations, product
from pathlib import Path

from check_run import l1d_read_sample, read_stat_blocks, read_stats
from dram_forensics import command_from
from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, blocks, remove_options, window_metrics
from media_generalization_metrics import CORES, CORE_FIELDS
from media_order_cross_metrics import PER_TILE, SOURCES, cfg_equal, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_common_warmup import BUILD, STAGE1, TARGETS
from phase_reversal_stage1 import BASE, CALIBRATION, EXPECTED, PHASES, POLICIES, SLICES, option
from phase_reversal_stage1_metrics import IDENTITY, WINDOWS, endpoints, longest_empty_slices, progress, region_lines, ring_lines, same_track_balance, transport_slices
from phase_reversal_stage2_metrics import iter_short, media_occupancy, validate_hardware
from phase_reversal_stage3_metrics import COMPARED_HOST_STATS, merge_controls, reconstruct
from scale_metrics import SNAP, check


NEW_FLAGS = ("--trace-warmup","--unified-rt-warmup")
NEW_ARGS = ("--gem5-source","--feedback-up-confirm")
NEW_INFO = ("unified_rt_warmup","row_output","phase4c_dma_trace","trace_warmup")
NEW_CFG = ("unified_rt_warmup","trace_warmup","row_output","phase4c_trace")
NEW_STATS = {f"system.npu{i}.{k}" for i in range(2) for k in ("earlyWriteSelections","earlyWriteLeadTicks","outputRowsReady")}
BOUNDARY = ("tick","previous","next","turn","npu_turn","period","slots","grants","hash","ages")
LEGACY_RESULT = tuple(k for k in csv_rows(STAGE1/"results.csv")[0] if k not in ("case","phase","track","policy"))


def labels(entry):
    return {key:entry[key] for key in ("case","phase","track","policy","warmup")}


def strip_cfg(cfg):
    for section in cfg.sections():
        for key in NEW_CFG:
            cfg[section].pop(key,None)
    return cfg


def normal_command(cmd):
    return [arg for arg in remove_options(cmd[3:],NEW_ARGS) if arg not in NEW_FLAGS]


def validate(batch,entry):
    path,old = Path(entry["run"]),Path(entry["source"])
    state,ref = info(path),info(old)
    new_config = configuration(path)
    check(successful(path) and all(state[k] == ref[k] for k in IDENTITY) and same_cpu_pair(state,info(BASE)) and
          same_cpu_pair(state,info(CALIBRATION)) and state["roi_start"]-state["workbegin"] == 50_000_000 and
          state["roi_end"]-state["roi_start"] == SLICES*SLICE_TICKS and state["cause"] == "simulate() limit reached" and
          [s[-1] for s in state["stream_start"]] == [state["workbegin"]+PHASES[entry["phase"]],state["roi_start"]] and
          state["clock_period_ticks"] == 1000 and state["memory_channels"] == 1 and len(region_lines(path)) == 4 and
          region_lines(path) == region_lines(old),f"Topology, ROI, or DMA addresses changed: {path}")
    check(state["trace_warmup"] and not state["row_output"] and not state["phase4c_dma_trace"] and
          state["unified_rt_warmup"] == (entry["warmup"] == "common"),f"Unexpected new SimObject switches: {path}")
    check(cfg_equal(strip_cfg(configuration(path)),configuration(old)),f"A historical hardware parameter changed: {path}")
    validate_hardware(new_config,configuration(BASE))
    validate_hardware(new_config,configuration(CALIBRATION))
    cmd,archive = command_from(path),command_from(old)
    check(cmd[2] == str(batch/"system_common_warmup.py") and normal_command(cmd) == normal_command(archive) and
          "--trace-warmup" in cmd and "--row-output" not in cmd and
          all(new_config[f"system.npu{i}"].getint("compute_cycles") == 256 for i in range(2)),f"Command drift: {path}")
    if entry["track"] == "live":
        check(len(state["feedback"]) == SLICES and not state["replay_periods"] and option(cmd,"--feedback-up-confirm") == "1" and
              option(cmd,"--feedback-baseline") == str(CALIBRATION/"stats.txt") and option(cmd,"--feedback-max-period") == "68",
              f"Not running the original live controller: {path}")
    else:
        expected = (batch/"tracks"/f"{entry['phase']}-{entry['track']}.txt").read_text(encoding="ascii")
        check(not state["feedback"] and "--feedback-baseline" not in cmd and option(cmd,"--budget-track") == expected ==
              ",".join(map(str,state["replay_periods"])), f"Unexpected run track: {path}")
    return state,ref,new_config


@lru_cache(maxsize=1)
def calibration():
    a,b = info(CALIBRATION),info(BASE)
    check(same_cpu_pair(a,b) and len(a["workbegin_ticks"]) == 4 and a["roi_slices"] == 20 and b["roi_slices"] == SLICES,
          "Existing CPU-only pairing changed")
    validate_hardware(configuration(CALIBRATION),configuration(BASE))
    denom = blocks(BASE,baseline=True)
    check(len(denom) == SLICES and all(all(int(x[k]) == y[k] for k in ("simTicks",*CORE_FIELDS))
                                    for x,y in zip(iter_short(CALIBRATION),denom[:20],strict=True)),"2 ms calibration prefix drift")
    stat = read_stats(CALIBRATION/"stats.txt")
    return denom,tuple(delay/count for delay,count in (l1d_read_sample(stat,core) for core in CORES))


def fields(line):
    return dict(token.split("=",1) for token in line.split() if "=" in token)


def observe_start(entry,path,data):
    with (path/"simulation.log").open(encoding="utf-8") as stream:
        lines = [line.rstrip() for line in stream if line.startswith(("BUDGET_BOUNDARY ","BUDGET_ROI_SLOT ","DMA_PIPELINE ","DMA_PIPE_SLOT "))]
    bound, = [fields(line) for line in lines if line.startswith("BUDGET_BOUNDARY ")]
    first = next(fields(line) for line in lines if " first_slot=1 " in line)
    grant = next(fields(line) for line in lines if " first_grant=1 " in line)
    npu = [line for line in lines if line.startswith("DMA_PIPE")]
    check(len(npu) == 6 and int(bound["tick"]) == data["roi_start"] and int(bound["previous"]) == data["roi_start"]-8000 and
          int(bound["next"]) == int(first["tick"]) == data["roi_start"]+16000 and int(bound["slots"]) == 2084 and
          int(grant["source_code"]) in range(1,5) and first["rt"] == bound["target_rt"] and first["dynamic"] == bound["target_dynamic"] and
          first["guard"] == bound["target_guard"],f"Queued gate event or observed target changed: {path}")
    media = {name:dict(zip(SNAP,counts,strict=True)) for name,counts in zip(data["stream_types"],data["stream_start"],strict=True)}
    for tag,row in media.items():
        lines_at_start = row["admitted"] if tag == "isp" else row["queued"]+row["delivered"]
        row["unselected_fragments"] = 90*lines_at_start-row["grants"]
        check(row["underflow"] == row["discarded"] == 0 and row["unselected_fragments"] >= 0 and
              64*row["grants"]-row["accepted"] == row["retained"] and row["accepted"]-row["responded"] == row["inflight"],
              f"Warmup DMA byte counts do not balance: {path}/{tag}")
    key = f"warm-new-{entry['phase']}-{entry['policy']}-{'on' if entry['warmup'] == 'common' else 'off'}"
    short = next(r for r in short_initial() if r["case"] == key)
    check((bound,first,grant,npu,media,data["workbegin"],data["workbegin_ticks"]) ==
          (short["budget"],short["first_slot"],short["first_grant"],short["npu"],short["streams"],short["workbegin"],short["workbegin_ticks"]),
          f"Stage 4C short warmup and observed first slot differ: {path}")
    rt = next(r for r in short_initial() if r["case"] == f"warm-new-{entry['phase']}-rt-off")
    matched = all(bound[k] == rt["budget"][k] for k in BOUNDARY) and media == rt["streams"] and npu == rt["npu"]
    check(entry["warmup"] == "native" or matched,f"Common RT warmup failed to reproduce its source states: {path}")
    initial = dict(**labels(entry),workbegin=data["workbegin"],workbegin_ticks="|".join(map(str,data["workbegin_ticks"])),roi_start=bound["tick"],
                   warmup_hash=bound["hash"],short_warmup_hash=short["budget"]["hash"],pre_slots=bound["slots"],pre_grants=bound["grants"],
                   turn=bound["turn"],npu_turn=bound["npu_turn"],ages=bound["ages"],previous_slot=bound["previous"],next_slot=bound["next"],
                   next_offset_ps=16000,first_slot_tick=first["tick"],first_grant_tick=grant["tick"],first_grant_source=grant["source_code"],
                   matched_short=1,matched_same_phase_rt=int(matched),
                   **{f"{tag}_q_inflight_return_pending": "|".join(str(row[k]) for k in ("queued","inflight","responded","unselected_fragments"))
                      for tag,row in media.items()})
    for index in range(2):
        counters = fields(npu[index*3])
        restored = dict(zip(("in_flight","retained","completed"),[counters[k] for k in ("in_flight","retained","completed")],strict=True))
        output = [fields(npu[index*3+i]) for i in (1,2)]
        initial[f"npu{index}_inflight_retained_completed_pending"] = "|".join((*restored.values(),
                str(sum(int(x["y_ready"])-int(x["y_selected"]) for x in output))))
    return initial,dict(**labels(entry),budget=bound,first_slot=first,first_grant=grant,npu=npu,streams=media,workbegin=data["workbegin"],
                        workbegin_ticks=data["workbegin_ticks"])


@lru_cache(maxsize=1)
def short_initial():
    return json.loads((BUILD/"warmup_initial.json").read_text(encoding="utf-8"))


def statistical_match(path,old):
    ignored = {b.decode() for b in COMPARED_HOST_STATS}
    chunks,counts = 0,0
    for i,(a,b) in enumerate(zip(read_stat_blocks(path/"stats.txt"),read_stat_blocks(old/"stats.txt"),strict=True),1):
        aa = {k:v for k,v in a.items() if k not in ignored and k not in NEW_STATS}
        bb = {k:v for k,v in b.items() if k not in ignored}
        mismatch = [k for k in aa.keys()|bb.keys() if aa.get(k) != bb.get(k)]
        check(not mismatch,f"Old/new simulated statistics differ: {path} block {i} fields {mismatch[:12]}")
        chunks += 1
        counts += len(aa)
    check(chunks >= SLICES, f"Incomplete statistical regression: {path}")
    return chunks,counts


def sentinel(entry):
    return entry["track"] == "live" and (entry["policy"] == "rt" or entry["warmup"] == "native")


def regression(batch,entry):
    path,old = Path(entry["run"]),Path(entry["source"])
    data,ref,_ = validate(batch,entry)
    start,_ = observe_start(entry,path,data)
    cleaned = {k:v for k,v in data.items() if k not in NEW_INFO}
    check(cleaned == ref and snapshots(path) == snapshots(old) and ring_lines(path) == ring_lines(old) and blocks(path) == blocks(old),
          f"Closed loop or initial/end snapshots differ from original: {path}")
    dumps,counters = statistical_match(path,old)
    print(f"REGRESSION {entry['case']} {SLICES} exact slices and complete endpoint/trajectory match",flush=True)
    return dict(**labels(entry), intervals=SLICES,raw_fields=len(FIELDS),raw_sim_stat_values=counters,stat_dumps=dumps,
                roi_exact=1,feedback_exact=1,delivery_exact=1,device_endpoints_exact=1,matched_stage4c_short=start["matched_short"],
                initial_warmup_hash=start["warmup_hash"],old_case=old.parent.name,exit_code=0)


def replay_waits(data,raw,refs):
    previous = [(0,0)]*len(CORES)
    out = []
    for i,(r,period) in enumerate(zip(raw,data["replay_periods"],strict=True),1):
        now = [l1d_read_sample(r,c) for c in CORES]
        delta = [(x[0]-y[0],x[1]-y[1]) for x,y in zip(now,previous,strict=True)]
        check(all(t > 0 and n > 0 for t,n in delta),f"No CPU read-miss progress in replay slice {i}")
        wait = [t/n/ref for (t,n),ref in zip(delta,refs,strict=True)]
        core = wait.index(max(wait))
        out.append(dict(slice=i,period_cycles=period,end_tick=data["roi_start"]+r["simTicks"],live_feedback=0,
                        worst_core=core,max_wait_ratio=wait[core],signal="",next_period_cycles="",applied_next_period="",
                        **{f"wait{j}":w for j,w in enumerate(wait)},**{f"wait_ticks{j}":p[0] for j,p in enumerate(delta)},
                        **{f"wait_misses{j}":p[1] for j,p in enumerate(delta)}))
        previous = now
    return out


def windows_for(entry,raw,denom,increments,losses):
    windows = {}
    for name,start,stop in WINDOWS:
        region = increments[start:stop]
        row = dict(**labels(entry),window=name,start_us=start*100,end_us=stop*100,
                   **window_metrics(raw,denom,increments,start,stop),**progress(region))
        for tag,obj in SOURCES.items():
            row[f"{tag}_new_requests"] = sum(r[f"{obj}.newRequests"] for r in region)
            if tag in ("isp","display"):
                row[f"{tag}_delivered"] = sum(r[f"{obj}.deliveredLines"] for r in region)
        for tag in ("npu0","npu1"):
            row[f"{tag}_credit_delta"] = row[f"{tag}_new_requests"]-PER_TILE*row[f"{tag}_tiles"]
            row[f"{tag}_tiles_per_ms"] = row[f"{tag}_tiles"]*10/(stop-start)
            row[f"{tag}_max_empty_slices"] = longest_empty_slices(region,f"{tag}.completedTiles")
        row["total_tiles_per_ms"] = row["npu0_tiles_per_ms"]+row["npu1_tiles_per_ms"]
        for tag in ("isp","display"):
            row[f"{tag}_first_loss_elapsed_us"] = next((m["roi_elapsed_us"] for m in losses if m["source"] == tag and start < m["interval"] <= stop),"")
        check(row["grants"] == sum(row[f"{tag}_new_requests"] for tag in SOURCES) <= row["slots"],f"Grant windows disagree: {entry['case']}/{name}")
        windows[name] = row
    full,pre,post = (windows[name] for name,_,_ in WINDOWS)
    check(full["isp_raster_lines"] == full["display_raster_lines"] == 2754 and len(losses) == full["isp_loss"]+full["display_loss"],
          f"Media raster/loss entries differ: {entry['case']}")
    for k in ("slots","grants","isp_raster_lines","display_raster_lines","isp_delivered","display_delivered","isp_loss","display_loss",
              "npu0_tiles","npu1_tiles","npu0_credit_delta","npu1_credit_delta","guard_overrides"):
        check(full[k] == pre[k]+post[k],f"Half-window counts do not close: {entry['case']}/{k}")
    return windows


def evaluate(batch,entry):
    path = Path(entry["run"])
    data,_,cfg = validate(batch,entry)
    initial,state = observe_start(entry,path,data)
    denom,cal = calibration()
    raw = blocks(path)
    control = reconstruct(dict(entry,mode="confirm1"),data,raw,cal) if entry["track"] == "live" else replay_waits(data,raw,cal)
    periods = [r["period_cycles"] for r in control]
    check(len(periods) == SLICES and periods[0] == 24 and all(8 <= p <= 68 and not p%4 for p in periods), f"Invalid period trace: {path}")
    plan = list(opportunities(periods,data))
    meta = dict(entry,fps=75,cycles=256,isp_phase_ticks=PHASES[entry["phase"]])
    _,proof,increments = point_metrics(meta,path,{**data,"replay_periods":periods},plan,SLICES,BASE)
    merge_controls(entry,data,control,increments,raw,plan)
    transport_slices(increments,proof,path)
    media_occupancy(data,increments,path)
    check(int(initial["next_slot"]) == increments[0]["first_slot_tick"], f"First gate does not reconcile: {path}")
    if entry["track"] != "live":
        ideal = csv_rows(batch/"tracks"/f"{entry['phase']}-{entry['track']}.csv")
        check(proof["slots"] == EXPECTED[entry["phase"],entry["track"]][1] and all(
            r["slots"] == int(a["expected_slots"]) and r["period_cycles"] == int(a["period_cycles"]) for r,a in zip(increments,ideal,strict=True)),
            f"Frozen track opportunities diverged: {path}")
        if entry["policy"] == "rt":
            old = Path(entry["source"])
            check(raw == blocks(old) and ring_lines(path) == ring_lines(old) and
                  data["stream_start"] == info(old)["stream_start"] and data["stream_end"] == info(old)["stream_end"],
                  f"RT warmup affected an RT replay: {path}")
    for i,stat in enumerate(raw,1):
        prior = raw[i-2] if i>1 else {}
        check(all(stat[k] > prior.get(k,0) for k in CORE_FIELDS) and
              all(stat[f"system.{core}.numCycles"]-prior.get(f"system.{core}.numCycles",0) == 100_000 for core in CORES),
              f"CPU exited or clock changed at {path}/{i}")
    raster,_ = rasters(meta,path,data,increments)
    losses = miss_rows(path,entry["case"],cfg,data,increments,periods)
    windows = windows_for(entry,raw,denom,increments,losses)
    full,pre = windows["full"],windows["first17"]
    summary = dict(**labels(entry), **{k:full[k] for k in LEGACY_RESULT if k in full},
                   max_gap0_us=raw[-1][GAPS[0]]/1e6,max_gap1_us=raw[-1][GAPS[1]]/1e6,
                   pre_slots=pre["slots"],pre_npu0=pre["npu0_tiles"],pre_npu1=pre["npu1_tiles"],
                   pre_isp_loss=pre["isp_loss"],pre_display_loss=pre["display_loss"])
    compact = dict(case=entry["case"],**{k:proof[k] for k in ("slots","grants","idle",*(f"{tag}_requests" for tag in SOURCES),
                 "npu0_unfinished_credit_delta","npu1_unfinished_credit_delta","npu_credit_delta")},
                   isp_deadlines=full["isp_raster_lines"],display_deadlines=full["display_raster_lines"],
                   slices_verified=SLICES,transport_matches=1,block_boundary_matches=1,
                   final_signal=control[-1]["signal"],final_period=periods[-1],final_unapplied_decision=control[-1]["next_period_cycles"])
    timing = dict(case=entry["case"],periods="|".join(map(str,periods)),feedback="".join(r["signal"] for r in control),
                  worst_cores="".join(str(r["worst_core"]) for r in control)) if entry["track"] == "live" else None
    dst = batch/"analysis"/entry["case"]
    dst.mkdir(parents=True,exist_ok=True)
    atomic_csv(dst/"absolute_100us.csv",[dict(slice=i,absolute_tick=data["roi_start"]+r["simTicks"],**r) for i,r in enumerate(raw,1)])
    atomic_csv(dst/"increments_100us.csv",increments)
    endpoint_rows = [dict(r,warmup=entry["warmup"]) for r in endpoints(meta,path,data)]
    proof = dict(**labels(entry),**{k:v for k,v in proof.items() if k not in labels(entry)})
    print(f"AUDIT {entry['case']} {full['npu0_tiles']}+{full['npu1_tiles']} tiles; CPU={full['min_ipc']:.6f}; "
          f"loss={full['isp_loss']}/{full['display_loss']}; pass={full['passes']}",flush=True)
    return dict(summary=summary,windows=windows,initial=initial,state=state,compact=compact,proof=proof,endpoints=endpoint_rows,
                timing=timing,raster=dict(raster,warmup=entry["warmup"]),losses=losses,feedback=data["feedback"])


def tiles(row):
    return row["npu0_tiles"]+row["npu1_tiles"]


def difference(a,b):
    delta = tiles(b)-tiles(a)
    passed = a["passes"] and b["passes"]
    return dict(tiles_before=tiles(a),tiles_after=tiles(b),delta_tiles=delta,delta_slots=b["slots"]-a["slots"],
                delta_min_ipc=b["min_ipc"]-a["min_ipc"],delta_low_slices=b["low_slices"]-a["low_slices"],
                a_pass=a["passes"],b_pass=b["passes"],both_pass=int(passed),pct_if_both_pass=100*delta/tiles(a) if passed and tiles(a) else "")


def previous_windows():
    numeric = {"slots","grants","passes","low_slices","npu0_tiles","npu1_tiles","isp_loss","display_loss",*(f"{k}_new_requests" for k in SOURCES),
               "npu0_credit_delta","npu1_credit_delta"}
    return {(r["phase"],r["track"],r["policy"],r["window"]): {**r,**{k:int(r[k]) for k in numeric},"min_ipc":float(r["min_ipc"])}
            for r in csv_rows(STAGE1/"windows.csv")}


def comparisons(values):
    current = {(r["phase"],r["track"],r["policy"],r["warmup"],r["window"]):r for v in values for r in v["windows"].values()}
    old = previous_windows()
    fixed,closed,warmup,live_events,joined = [],[],[],[],[]
    for phase in PHASES:
        for win,_,_ in WINDOWS:
            def old_arm(track,policy):
                # Stage 1 verified the matching-policy tapes against the original live endpoints and counts.
                historical = policy if track == "live" and policy in POLICIES else track
                return old[phase,historical,policy,win]
            def arm(track,policy,warm="common"):
                return current[phase,track,policy,warm,win]
            for track in (*POLICIES,"live"):
                for a,b in combinations(TARGETS,2):
                    before,after = arm(track,a),arm(track,b)
                    old_a,old_b = old_arm(track,a),old_arm(track,b)
                    out = dict(phase=phase,window=win,track=track,contrast=f"{b}-{a}",old_delta_tiles=tiles(old_b)-tiles(old_a),
                               old_both_pass=int(old_a["passes"] and old_b["passes"]),**difference(before,after))
                    if track == "live":
                        closed.append(out)
                    else:
                        balances = same_track_balance(before,after)
                        same_track_balance(old_a,old_b)
                        fixed.append(dict(out, common_slots=before["slots"],**{f"delta_{k}":v for k,v in balances.items()}))
                for policy in TARGETS:
                    before,after = old_arm(track,policy),arm(track,policy)
                    if track != "live":
                        same_track_balance(before,after)
                    warmup.append(dict(phase=phase,window=win,track=track,policy=policy,origin="stage1_native",
                                       reference=before["case"],common_case=after["case"],**difference(before,after)))
            before,after = arm("live","guard1024","native"),arm("live","guard1024")
            warmup.append(dict(phase=phase,window=win,track="live",policy="guard1024",origin="new_native",
                               reference=before["case"],common_case=after["case"],**difference(before,after)))
            rr,gr,rg,gg = (arm(t,p) for t,p in product(POLICIES,POLICIES))
            order_rt,order_g = tiles(gr)-tiles(rr),tiles(gg)-tiles(rg)
            tape_rt,tape_g = tiles(rg)-tiles(rr),tiles(gg)-tiles(gr)
            diagonal = tiles(gg)-tiles(rr)
            check(diagonal == order_rt+tape_g == tape_rt+order_g,f"Warmup decomposition does not close: {phase}/{win}")
            joined.append(dict(phase=phase,window=win,order_on_rt=order_rt,order_on_guard1024=order_g,tape_for_rt=tape_rt,tape_for_guard1024=tape_g,
                               interaction=order_g-order_rt,diagonal_delta=diagonal,rt_slots=rr["slots"],g_slots=gg["slots"],
                               both_diagonal_pass=int(rr["passes"] and gg["passes"])))
    feedback = {(v["summary"]["phase"],v["summary"]["policy"],v["summary"]["warmup"]):v["feedback"] for v in values if v["timing"]}
    for phase in PHASES:
        for a,b in combinations([*( (m,"common") for m in TARGETS), ("guard1024","native")],2):
            for key in ("core_wait_ratios","next_period_cycles","period_cycles"):
                hit = next(((i,x[key],y[key]) for i,(x,y) in enumerate(zip(feedback[(phase,*a)],feedback[(phase,*b)],strict=True),1) if x[key] != y[key]),None)
                live_events.append(dict(phase=phase,from_arm="-".join(a),to_arm="-".join(b),first_changed_field=key,
                                        slice=hit[0] if hit else "",from_value=hit[1] if hit else "",to_value=hit[2] if hit else ""))
    return fixed,closed,warmup,joined,live_events


def attempts(batch,entries):
    result = []
    for entry in entries:
        for p in sorted((batch/"cases"/entry["case"]).glob("attempt-*")):
            cols = {}
            for key in ("status","started","ended","failure"):
                f = p/f"{key}.txt"
                cols[key] = f.read_text().strip() if f.exists() else ""
            result.append(dict(**labels(entry),attempt=p.name,accepted=int(str(p) == entry["run"]),**cols))
    return result


def export_stage3_conservation(batch):
    template = tuple(csv_rows(BUILD.parent/"phase-reversal-stage3.public/conservation_summary.csv")[0])
    manifest = {e["case"]:e for e in csv_rows(batch/"manifest.csv")}
    details = {r["case"]:r for r in csv_rows(batch/"conservation_details.csv")}
    rows = []
    for r in csv_rows(batch/"conservation_summary.csv"):
        e, proof = manifest[r["case"]],details[r["case"]]
        live = e["track"] == "live"
        final = int(r["final_unapplied_decision"]) if live else None
        active = int(r["final_period"])
        merged = {**r,**labels(e),"mode":"confirm1" if live else "replay", "final_decision_without_next_slice":final if live else "",
                  "final_unapplied_up":int(final>active) if live else "", "final_unapplied_down":int(final<active) if live else ""}
        rows.append(dict(**{k:merged[k] for k in template},track=e["track"],warmup=e["warmup"],
                         **{f"{tag}_{counter}_delta":int(proof[f"{tag}_{counter}_end"])-int(proof[f"{tag}_{counter}_start"])
                            for tag in SOURCES for counter in ("inflight","retain")}))
    atomic_csv(batch/"conservation_stage3_fields.csv",rows)


def final_exports(batch,entries,values):
    # The real state comparison uses the underlying snapshots and not their compact labels.
    for phase in PHASES:
        common = [v["state"] for v in values if v["state"]["phase"] == phase and v["state"]["warmup"] == "common"]
        reference = common[0]
        check(len(common) == 9 and all(all(v[k] == reference[k] for k in ("npu","streams","workbegin","workbegin_ticks")) and
              all(v["budget"][k] == reference["budget"][k] for k in BOUNDARY) for v in common),f"Case initial states diverged: {phase}")
    fixed,closed,warmup,joined,live_events = comparisons(values)
    live = [v["timing"] for v in values if v["timing"]]
    check(len(live) == 8,"Wrong number of real feedback tracks")
    rows = [v["summary"] for v in values]
    atomic_csv(batch/"results.csv",rows,(*labels(rows[0]),*LEGACY_RESULT))
    tables = {
        "warmup_start":[v["initial"] for v in values],"conservation_summary":[v["compact"] for v in values],
        "conservation_details":[v["proof"] for v in values],"endpoints":[r for v in values for r in v["endpoints"]],
        "windows":[r for v in values for r in v["windows"].values()],"raster_phase":[v["raster"] for v in values],
        "same_track":fixed,"closed_directions":closed,"warmup_only":warmup,"decomposition":joined,"feedback_first_difference":live_events,
        "same_track_full":[r for r in fixed if r["window"] == "full"],"closed_full":[r for r in closed if r["window"] == "full"],
        "warmup_full":[r for r in warmup if r["window"] == "full"],"real_feedback_tracks":live,
        "real_feedback_tracks_part1":live[:4],"real_feedback_tracks_part2":live[4:],"attempts":attempts(batch,entries),
    }
    for name,items in tables.items():
        atomic_csv(batch/f"{name}.csv",items)
    export_stage3_conservation(batch)
    losses = [r for v in values for r in v["losses"]]
    if losses:
        atomic_csv(batch/"loss_events.csv",losses)
    else:
        atomic_csv(batch/"loss_events.csv",[],("case","source","index","event","raster_tick","roi_elapsed_us","interval"))
    (batch/"warmup_state_by_source.json").write_text(json.dumps([v["state"] for v in values],indent=2)+"\n",encoding="utf-8")
    _,reference = calibration()
    atomic_csv(batch/"paired_cpu_baseline.csv",[dict(cpu=core,calibration_wait_ticks_per_miss=v,
            committed_instructions=blocks(BASE,baseline=True)[-1][f"system.{core}.commitStats0.numInsts"],
            cycles=blocks(BASE,baseline=True)[-1][f"system.{core}.numCycles"],confirm=1,up_threshold=1.12,down_threshold=1.05,
            initial_period=24,lower_period=8,upper_period=68,calibration_source=str(CALIBRATION),ipc_source=str(BASE))
            for core,v in zip(CORES,reference,strict=True)])


def wait_for(path,require,follow):
    while True:
        entries = csv_rows(path)
        check(len(entries) == 20 and len({entry["case"] for entry in entries}) == 20,"Incomplete or duplicate batch manifest")
        failed = [e for e in entries if e["status"] in ("failed","blocked")]
        check(not failed,f"Inspect retained failed attempts: {failed}")
        selection = [e for e in entries if require(e)]
        if all(e["status"] == "complete" for e in selection):
            return selection
        check(follow,"Some requested simulations have not exited")
        time.sleep(4)


def audit(batch,follow,jobs):
    manifest = batch/"manifest.csv"
    first = wait_for(manifest,sentinel,follow)
    check(len(first) == 4,"Need all four regression sentinels")
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        regression_rows = list(pool.map(regression,[batch]*len(first),first))
        atomic_csv(batch/"regression.csv",regression_rows)
        print("ACCEPTED four original live control/endpoint regressions",flush=True)
        values = {}
        pending = {}
        while len(values) < 20:
            entries = csv_rows(manifest)
            check(not any(e["status"] in ("failed","blocked") for e in entries), f"Review incomplete cases: {manifest}")
            for entry in entries:
                if entry["status"] == "complete" and entry["case"] not in values and entry["case"] not in pending.values():
                    pending[pool.submit(evaluate,batch,entry)] = entry["case"]
            if pending:
                future = next(as_completed(pending))
                values[pending.pop(future)] = future.result()
                atomic_csv(batch/"results-partial.csv",[v["summary"] for v in values.values()])
            elif follow:
                time.sleep(4)
            else:
                check(False,"Some simulations have not exited")
    final_exports(batch,entries,[values[e["case"]] for e in entries])
    print("ACCEPTED 20 cases and 18 common-state starts",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("--follow",action="store_true")
    parser.add_argument("--jobs",type=int,default=4)
    args = parser.parse_args()
    check(1 <= args.jobs <= 4,"Use at most four analysis processes")
    audit(args.batch.resolve(),args.follow,args.jobs)
