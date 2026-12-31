"""Audit true fixed gate schedules and compare the reused and new experiment arms."""

import argparse
import statistics
import time
from functools import lru_cache
from itertools import combinations, product
from pathlib import Path

from check_run import l1d_read_sample
from dram_forensics import command_from
from media_boundary import SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import GAPS, blocks, remove_options, window_metrics
from media_generalization_metrics import CORES
from media_order_cross_metrics import SOURCES, point_metrics, same_cpu_pair
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_stage1 import option
from phase_reversal_stage1_metrics import IDENTITY, WINDOWS, endpoints, longest_empty_slices, progress, region_lines, transport_slices
from phase_reversal_stage2_metrics import baselines, media_occupancy, validate_hardware
from phase_reversal_stage3_metrics import attempt_records
from phase_reversal_stage4a import DEADLINES, SLICES, STAGE3, phase_check
from phase_reversal_stage4a_metrics import mixed_binding, paired_controls
from phase_reversal_stage4a_static import CONTROL_OPTIONS, STAGE4A, design, history, point_name
from scale_metrics import check


SCOPES = ("development","holdout","regression")
MODES = ("confirm1","confirm2","fixed24","fixed36")
POINT_KEYS = ("scope","fps","cycles","phase","seed_index","policy","cap","isp_delay_ps")


def tags(entry):
    return {k: entry[k] for k in ("case","fps","cycles","phase","seed_index","policy","mode","scope","point","cap","isp_delay_ps")}


def manifest_rows(batch):
    rows = csv_rows(batch/"manifest.csv")
    check(len(rows) == len({r["case"] for r in rows}) == 36,"Wrong static matrix")
    check(sum(r["scope"] == "development" and r["mode"] == "fixed36" for r in rows) == 4 and
          sum(r["scope"] == "holdout" for r in rows) == 24 and sum(r["scope"] == "regression" for r in rows) == 8,"Wrong static matrix by scope")
    for row in rows:
        for field in ("fps","cycles","seed_index","cap","isp_delay_ps","fixed_period"):
            row[field] = int(row[field])
    return rows


@lru_cache(maxsize=None)
def calibrate(entry_scope,fps,seed,cal,base,binary):
    if entry_scope == "development":
        denominator,wait,rows = baselines("original",cal,base)
        check(all(r["prefix_slices_verified"] == 20 for r in rows),"Unpaired development CPU-only controls")
        return denominator,wait
    denominator,wait,_ = paired_controls(fps,seed,cal,base,binary)
    return denominator,wait


def effective(entry,run,template,new):
    period,fps,cycles,cap,delay = [entry[k] for k in ("fixed_period","fps","cycles","cap","isp_delay_ps")]
    reference = Path(entry["source"])
    cal,base = (Path(entry[k]) for k in ("calibration","baseline"))
    data,old,ipc = (info(p) for p in (run,reference,base))
    cfg,old_cfg = (configuration(p) for p in (run,reference))
    cmd = command_from(run)
    expected = {"--budget-period":str(period),"--stream-fps":str(fps),"--compute-cycles":str(cycles),"--compute-cycles-second":str(cycles),
                "--roi-slices":"340","--roi-ticks":"34000000000","--feedback-max-period":str(cap),"--dma-service":"4us",
                "--dma-policy":"rt" if entry["policy"] == "rt" else "slack"}
    check(successful(run) and not any(flag in cmd for flag in CONTROL_OPTIONS) and
          remove_options(cmd) == remove_options(template) and all(option(cmd,k) == v for k,v in expected.items()) and
          ("--warmup-ticks" not in cmd or option(cmd,"--warmup-ticks") == "50000000") and
          ("--stream-prefill" not in cmd or option(cmd,"--stream-prefill") == "50us"),f"Wrong frozen command: {run}")
    check(data["budget_period"] == period and not data["feedback"] and not data["replay_periods"] and
          all(data[k] == old[k] for k in IDENTITY if k != "budget_period") and same_cpu_pair(data,ipc) and same_cpu_pair(data,info(cal)) and
          data["roi_start"]-data["workbegin"] == 50_000_000 and data["roi_end"]-data["roi_start"] == 34_000_000_000 and
          data["clock_period_ticks"] == 1000 and data["npu_start_ticks"] == [data["workbegin"]]*2 and
          [s[-1] for s in data["stream_start"]] == [data["workbegin"]+delay,data["roi_start"]] and
          [s[-1] for s in data["stream_end"]] == [data["workbegin"]+delay,data["roi_start"]] and data["roi_end"] == ipc["roi_end"],
          f"Wrong baseline, effective period or time boundaries: {run}")
    binary = Path(old["binaries"][0])
    check(mixed_binding(run,binary) == data["binaries"] and region_lines(run) == region_lines(reference) and len(region_lines(run)) == 4,
          f"Different CPU binding or DMA map: {run}")
    validate_hardware(cfg,configuration(base))
    validate_hardware(cfg,old_cfg)
    check(cfg.sections() == old_cfg.sections() and cfg["system.dma_budget"].getint("period_cycles") == period,
          f"Changed hardware graph or fixed period: {run}")
    for section in cfg.sections():
        allowed = {"period_cycles"} if section == "system.dma_budget" else set()
        changes = {k for k in cfg[section].keys() | old_cfg[section].keys() if cfg[section].get(k) != old_cfg[section].get(k)}
        check(changes <= allowed,f"Unexpected config changed: {run}/{section}/{changes}")
    control = calibrate(entry["scope"],fps,entry["seed_index"],cal,base,binary)
    meta = dict(**tags(entry),origin="new" if new else "stage3",effective_period_cycles=period,
                calibration=str(cal),baseline=str(base),reference_c1=str(reference),run=str(run),workbegin_tick=data["workbegin"],
                roi_start_tick=data["roi_start"],roi_end_tick=data["roi_end"],
                **{f"{k[2:].replace('-','_')}_occurrences":cmd.count(k) for k in expected})
    return data,cfg,control,meta


def validate_ticks(entry,data,raw,refs,plan,rows):
    period,fps = (entry[k] for k in ("fixed_period","fps"))
    clock,workbegin,roi = (data[k] for k in ("clock_period_ticks","workbegin","roi_start"))
    spacing = period*clock
    check(workbegin%clock == 0,"DMA start is off the system clock edge")
    offset = spacing-(roi-workbegin)%spacing
    check(offset == (4_000 if period == 36 else 16_000),f"Wrong first opportunity offset: {entry['case']}")
    gate,previous = roi+offset,[(0,0)]*4
    for i,(a,plan_row,row) in enumerate(zip(raw,plan,rows,strict=True),1):
        start = roi+(i-1)*SLICE_TICKS
        end = roi+i*SLICE_TICKS
        current = [l1d_read_sample(a,core) for core in CORES]
        delta = [(n[0]-p[0],n[1]-p[1]) for n,p in zip(current,previous,strict=True)]
        check(all(t>0 and n>0 for t,n in delta), f"Missing demand-read observation: {entry['case']}/{i}")
        waits = [t/n/ref for (t,n),ref in zip(delta,refs,strict=True)]
        core = waits.index(max(waits))
        n = row["dma_budget.slots"]
        analytic = (end-workbegin)//spacing-(start-workbegin)//spacing
        future = gate+n*spacing
        check(n == analytic == plan_row["expected_slots"] > 0 and row["period_cycles"] == period and row["slice"] == i and
              start < gate <= end and future-spacing <= end < future and row["absolute_end_tick"] == end,
              f"Measured slots/gate carry mismatch: {entry['case']}/{i}")
        for j,media in enumerate(("isp","display")):
            epoch = data["stream_start"][j][-1]
            expected = ((end-epoch)*fps*1080//10**12)-((start-epoch)*fps*1080//10**12)
            actual = row[f"stream{j}.rasterLines"]
            check(actual == expected,f"Media line clocks differ: {entry['case']}/{i}/{media}")
            row[f"{media}_raster_lines"] = actual
        trigger,overrides,from_npu,over_aging = (row[f"dma_budget.mediaGuard{k}"] for k in ("Triggers","Overrides","FromNpu","OverAging"))
        check(0 <= from_npu <= overrides <= trigger <= row["dma_budget.grants"] and 0 <= over_aging <= overrides and
              (entry["policy"] == "guard1024" or trigger == 0),f"Bad guard counter: {entry['case']}/{i}")
        row.update(first_slot_tick=gate,carried_next_slot_tick=future,slots=n,grants=row["dma_budget.grants"],start_us=(i-1)*100,end_us=i*100,
                   signal="U" if waits[core] > 1.12 else "D" if waits[core] < 1.05 else "H",worst_core=core,max_wait_ratio=waits[core],
                   applied_up=0,applied_down=0,max_gap0_us_to_here=a[GAPS[0]]/1e6,max_gap1_us_to_here=a[GAPS[1]]/1e6,
                   **{f"wait{j}":value for j,value in enumerate(waits)},**{f"wait_ticks{j}":v[0] for j,v in enumerate(delta)},
                   **{f"wait_misses{j}":v[1] for j,v in enumerate(delta)})
        gate,previous = future,current
    return offset


def evaluate(batch,entry,run,template,new):
    attrs = tags(entry)
    data,cfg,(denominator,refs),meta = effective(entry,run,template,new)
    raw = blocks(run)
    periods = [entry["fixed_period"]]*SLICES
    plan = list(opportunities(periods,data))
    context = dict(**attrs,track=entry["mode"],isp_phase_ticks=entry["isp_delay_ps"])
    _,proof,rows = point_metrics(context,run,{**data,"replay_periods":periods},plan,SLICES,Path(entry["baseline"]))
    offset = validate_ticks(entry,data,raw,refs,plan,rows)
    transport_slices(rows,proof,run)
    media_occupancy(data,rows,run)
    raster,_ = rasters(context,run,data,rows)
    losses = miss_rows(run,entry["case"],cfg,data,rows,periods)
    deadlines = tuple(sum(r[f"{device}_raster_lines"] for r in rows) for device in ("isp","display"))
    stage_fps = entry["fps"]
    check(deadlines == DEADLINES[stage_fps] and len(losses) == sum(r["stream0.overflowLines"]+r["stream1.underflowLines"] for r in rows),
          f"Wrong deadlines or miss counts: {run}")
    if entry["phase"] == "quarter":
        check(all(abs(raster[k]-raster["line_period_ticks"]/4) <= 1 for k in ("nearest_min_ticks","nearest_max_ticks")),
              f"Changed quarter-line phase: {run}")
    windows = {}
    for key,begin,end in WINDOWS:
        sub = rows[begin:end]
        record = dict(**attrs,window=key,begin_us=begin*100,end_us=end*100,
                      **window_metrics(raw,denominator,rows,begin,end),**progress(sub))
        for idx in range(2):
            npu = f"npu{idx}"
            record[f"{npu}_max_empty_slices"] = longest_empty_slices(sub,f"{npu}.completedTiles")
            record[f"{npu}_tiles_per_ms"] = record[f"{npu}_tiles"]*10/(end-begin)
        windows[key] = record
    full,first,last = (windows[n] for n in ("full","first17","last17"))
    for k in ("slots","grants","npu0_tiles","npu1_tiles","isp_loss","display_loss","isp_raster_lines","display_raster_lines"):
        check(full[k] == first[k]+last[k],f"Half-window sum differs: {run}/{k}")
    w = min((r[f"{c}_ratio"],i,j) for i,r in enumerate(rows,1) for j,c in enumerate(CORES))
    summary = dict(**attrs,track=entry["mode"],fixed_period=entry["fixed_period"],first_slot_offset_ps=offset,
                   **{k:full[k] for k in ("slots","grants",*(f"{c}_ratio" for c in CORES),"min_ipc","worst_slice_ipc","low_slices",
                                          "low_core_slices","npu0_tiles","npu1_tiles")},
                   max_gap0_us=raw[-1][GAPS[0]]/1e6,max_gap1_us=raw[-1][GAPS[1]]/1e6,
                   **{k:full[k] for k in ("isp_loss","display_loss","guard_overrides")},
                   pre_slots=first["slots"],pre_npu0=first["npu0_tiles"],pre_npu1=first["npu1_tiles"],pre_isp_loss=first["isp_loss"],
                   pre_display_loss=first["display_loss"],passes=full["passes"],up_signals=sum(r["signal"] == "U" for r in rows),
                   down_signals=sum(r["signal"] == "D" for r in rows),applied_up=0,applied_down=0,filtered_up=0,upper_clamped=0,lower_clamped=0,
                   entered_upper=0,entered_lower=0,slowest_core=min(range(4),key=lambda i:full[f"cpu{i}_ratio"]),
                   worst_slice=w[1],worst_slice_core=w[2],peak_period=entry["fixed_period"],min_period=entry["fixed_period"])
    compact = dict(case=entry["case"],**{k:proof[k] for k in ("slots","grants","idle",*(f"{tag}_requests" for tag in SOURCES),
                   "npu0_unfinished_credit_delta","npu1_unfinished_credit_delta")},isp_deadlines=deadlines[0],display_deadlines=deadlines[1],
                   fixed_period_cycles=entry["fixed_period"],first_slot_offset_ps=offset,opportunities_match=1,retry_and_inflight_match=1,
                   tile_boundary_match=1,segments_checked=SLICES)
    proof_full = attrs | proof
    states = endpoints(context,run,data)
    folder = batch/"analysis"/entry["case"]
    folder.mkdir(parents=True,exist_ok=True)
    atomic_csv(folder/"absolute_100us.csv",[dict(slice=i,absolute_tick=data["roi_start"]+r["simTicks"],**r) for i,r in enumerate(raw,1)])
    atomic_csv(folder/"increments_100us.csv",rows)
    print(f"AUDIT {entry['case']} slots={summary['slots']} tiles={summary['npu0_tiles']}+{summary['npu1_tiles']} "
          f"IPC={summary['min_ipc']:.6f} loss={summary['isp_loss']}/{summary['display_loss']} pass={summary['passes']}",flush=True)
    outcomes = attrs | dict(**{f"cpu{i}_low_slices":sum(r[f"{c}_ratio"] < .9 for r in rows) for i,c in enumerate(CORES)},
                            first_isp_loss_us=next((r["roi_elapsed_us"] for r in losses if r["source"] == "isp"),""),
                            first_display_loss_us=next((r["roi_elapsed_us"] for r in losses if r["source"] == "display"),""))
    return dict(summary=summary,compact=compact,proof=proof_full,windows=windows,states=states,raster=attrs|raster,losses=losses,meta=meta,
                outcomes=outcomes)


def historic_points(batch):
    points,reused = {},[]
    for key,arms,cal,base in history():
        point = point_name(key)
        points[point] = {}
        for run_ref,result in arms:
            run = Path(run_ref["run"])
            data = info(run)
            check(successful(run) and same_cpu_pair(data,info(cal)) and same_cpu_pair(data,info(base)) and
                  data["roi_end"] == info(base)["roi_end"],f"Historical CPU-only pairing changed: {run}")
            shared = dict(case=result["case"],**key,point=point,mode=result["mode"],origin="historical",run=str(run),
                          calibration=str(cal),baseline=str(base))
            if result["mode"] == "fixed24":
                entry = shared | dict(source=arms[0][0]["run"],fixed_period=24)
                cmd = command_from(run)
                reference_cmd = command_from(Path(entry["source"]))
                check(remove_options(cmd,(*CONTROL_OPTIONS,"--budget-period")) ==
                      remove_options(reference_cmd,(*CONTROL_OPTIONS,"--budget-period")),f"Historical fixed24 used different inputs: {run}")
                evaluated = evaluate(batch,entry,run,cmd,False)
                summary = evaluated["summary"]
                fields = set(summary) & set(result) - {"case","phase","mode","policy","track"}
                check(all(float(summary[k]) == float(result[k]) for k in fields),f"Reused development fixed24 summary differs: {run}")
                reused.append(evaluated["compact"] | dict(old_summary_exact=1,run=str(run)))
                points[point]["fixed24"] = summary | shared
            else:
                check(len(data["feedback"]) == SLICES and int(result["passes"]) in (0,1),f"Historical dynamic arm missing: {run}")
                points[point][result["mode"]] = result | shared
    check(len(points) == 20 and len(reused) == 4,"Wrong historical pairing matrix")
    atomic_csv(batch/"reused_fixed24_audit.csv",reused)
    return points


def tiles(row):
    return int(row["npu0_tiles"])+int(row["npu1_tiles"])


def failure(row):
    reasons = [f"cpu{i}<0.90" for i in range(4) if float(row[f"cpu{i}_ratio"]) < .9]
    reasons += [k for k in ("isp_loss","display_loss") if int(row[k])]
    check(int(row["passes"]) == int(not reasons),f"Joint pass value differs: {row['case']}")
    return "|".join(reasons)


def pairs(points):
    output = []
    mode_pairs = (*combinations(MODES,2),)
    for key,modes in points.items():
        check(set(modes) == set(MODES),f"Incomplete four-arm count: {key}")
        for ref,test in mode_pairs:
            a,b = (modes[k] for k in (ref,test))
            agree = failure(a)==failure(b)==""
            diff = tiles(b)-tiles(a)
            quota = int(b["slots"])-int(a["slots"])
            output.append(dict(**{k:a[k] for k in POINT_KEYS},point=key,reference_mode=ref,comparison_mode=test,
                               ref_case=a["case"],cmp_case=b["case"],ref_origin=a["origin"],cmp_origin=b["origin"],
                               ref_pass=a["passes"],cmp_pass=b["passes"],both_pass=int(agree),
                               ref_failure=failure(a),cmp_failure=failure(b),ref_slots=a["slots"],cmp_slots=b["slots"],delta_slots=quota,
                               delta_slots_pct_if_both_pass=100*quota/int(a["slots"]) if agree else "",
                               ref_grants=a["grants"],cmp_grants=b["grants"],delta_grants=int(b["grants"])-int(a["grants"]),
                               ref_tiles=tiles(a),cmp_tiles=tiles(b),delta_tiles=diff,
                               tiles_pct_if_both_pass=100*diff/tiles(a) if agree and tiles(a) else "",
                               delta_min_ipc=float(b["min_ipc"])-float(a["min_ipc"]),
                               delta_worst_slice_ipc=float(b["worst_slice_ipc"])-float(a["worst_slice_ipc"]),
                               delta_low_slices=int(b["low_slices"])-int(a["low_slices"]),
                               delta_low_core_slices=int(b["low_core_slices"])-int(a["low_core_slices"]),
                               isp_loss_delta=int(b["isp_loss"])-int(a["isp_loss"]),display_loss_delta=int(b["display_loss"])-int(a["display_loss"])))
    return output


def group_statistics(panel,paired):
    cells,compares = [],[]
    for scope,mode in product(SCOPES,MODES):
        rows = [r for r in panel if r["scope"] == scope and r["mode"] == mode]
        slots = [int(r["slots"]) for r in rows]
        limits = [float(r["min_ipc"]) for r in rows]
        lows = [int(r["low_slices"]) for r in rows]
        passed = [tiles(r) for r in rows if not failure(r)]
        cells.append(dict(scope=scope,mode=mode,cases=len(rows),new_simulations=sum(r["origin"] == "new" for r in rows),
                          joint_pass=len(passed),cpu_pass=sum(x >= .90 for x in limits),
                          media_pass=sum(int(r["isp_loss"]) == int(r["display_loss"]) == 0 for r in rows),
                          slots_sum=sum(slots),slots_min=min(slots),slots_max=max(slots),grants_sum=sum(int(r["grants"]) for r in rows),
                          tiles_sum=sum(map(tiles,rows)),tiles_mean_joint_pass=statistics.mean(passed) if passed else "",
                          min_ipc_min=min(limits),min_ipc_max=max(limits),worst_slice_ipc_min=min(float(r["worst_slice_ipc"]) for r in rows),
                          low_slices_min=min(lows),low_slices_max=max(lows),low_slices_sum=sum(lows),
                          max_gap0_us=max(float(r["max_gap0_us"]) for r in rows),max_gap1_us=max(float(r["max_gap1_us"]) for r in rows),
                          isp_loss_sum=sum(int(r["isp_loss"]) for r in rows),display_loss_sum=sum(int(r["display_loss"]) for r in rows)))
    for scope,test in product(SCOPES,("fixed24","fixed36")):
        subset = [r for r in paired if r["scope"] == scope and r["reference_mode"] == "confirm2" and r["comparison_mode"] == test]
        qualified = [r for r in subset if r["both_pass"]]
        all_counts = [r["delta_slots"] for r in subset]
        growth = [r["tiles_pct_if_both_pass"] for r in qualified if r["tiles_pct_if_both_pass"] != ""]
        paired_slots_ref = sum(int(r["ref_slots"]) for r in qualified)
        paired_slots_test = sum(int(r["cmp_slots"]) for r in qualified)
        compares.append(dict(scope=scope,reference_mode="confirm2",comparison_mode=test,paired_cases=len(subset),both_pass_pairs=len(qualified),
                             slots_delta_min=min(all_counts),slots_delta_max=max(all_counts),slots_delta_total=sum(all_counts),
                             slots_pct_aggregate_if_both_pass=100*(paired_slots_test-paired_slots_ref)/paired_slots_ref if paired_slots_ref else "",
                             throughput_pct_min_if_both_pass=min(growth) if growth else "",throughput_pct_max_if_both_pass=max(growth) if growth else "",
                             delta_min_ipc_min=min(r["delta_min_ipc"] for r in subset),delta_min_ipc_max=max(r["delta_min_ipc"] for r in subset),
                             delta_low_slices_min=min(r["delta_low_slices"] for r in subset),delta_low_slices_max=max(r["delta_low_slices"] for r in subset)))
    return cells,compares


def request_ledger(batch):
    close = [r for r in csv_rows(batch/"paired_effects.csv") if r["reference_mode"] == "confirm2" and r["comparison_mode"] in ("fixed24","fixed36")]
    parts = (STAGE3/"conservation_summary.csv",STAGE4A/"conservation_summary.csv",batch/"conservation_summary.csv")
    counts = {r["case"]:r for path in parts for r in csv_rows(path)}
    rows = []
    for r in close:
        a,b = (counts[r[k]] for k in ("ref_case","cmp_case"))
        quantities = ("slots","grants","idle",*(f"{s}_requests" for s in SOURCES),"npu0_unfinished_credit_delta","npu1_unfinished_credit_delta")
        delta = {k:int(b[k])-int(a[k]) for k in quantities}
        credit = delta["npu0_unfinished_credit_delta"]+delta["npu1_unfinished_credit_delta"]
        traffic_for_tiles = delta["grants"]-delta["isp_requests"]-delta["display_requests"]-credit
        check(delta["slots"] == delta["grants"]+delta["idle"] and traffic_for_tiles == 20*int(r["delta_tiles"]) and
              traffic_for_tiles == delta["npu0_requests"]+delta["npu1_requests"]-credit,f"Pair traffic not conserved: {r['cmp_case']}")
        rows.append({k:r[k] for k in ("scope","point","reference_mode","comparison_mode","ref_case","cmp_case","both_pass","delta_tiles")} |
                    {f"delta_{k}":v for k,v in delta.items()} | dict(npu_packet_delta_after_boundary=traffic_for_tiles,packet_match=1))
    check(len(rows) == 40,"Missing request ledger comparisons")
    atomic_csv(batch/"request_ledger_vs_c2.csv",rows)


def exports(batch,values,points):
    results = [v["summary"] for v in values]
    atomic_csv(batch/"results.csv",results)
    for i in range(0,len(results),12):
        atomic_csv(batch/f"results-part{i//12+1}.csv",results[i:i+12])
    for file,k in (("conservation_summary.csv","compact"),("conservation_details.csv","proof"),("effective_parameters.csv","meta"),("raster_phase.csv","raster")):
        atomic_csv(batch/file,[v[k] for v in values])
    atomic_csv(batch/"windows.csv",[row for v in values for row in v["windows"].values()])
    atomic_csv(batch/"endpoint_states.csv",[dict(mode=v["summary"]["mode"],**item) for v in values for item in v["states"]])
    losses = [item for v in values for item in v["losses"]]
    atomic_csv(batch/"loss_events.csv",losses,list(losses[0]) if losses else ["case","source","index","event","raster_tick","roi_elapsed_us","interval"])
    incidents = []
    for v in values:
        r = v["summary"]
        incidents.append(v["outcomes"] | {k:r[k] for k in ("passes","min_ipc","worst_slice_ipc","low_slices","low_core_slices","isp_loss","display_loss")} |
                         dict(failure=failure(r)))
    atomic_csv(batch/"outcomes.csv",incidents)
    for v in values:
        row = v["summary"]
        points[row["point"]][row["mode"]] = row | {k:v["meta"][k] for k in ("origin","run","baseline","calibration")}
    panel = [point[m] for point in points.values() for m in MODES]
    paired = pairs(points)
    cells,compare = group_statistics(panel,paired)
    atomic_csv(batch/"four_arm_panel.csv",panel)
    atomic_csv(batch/"paired_effects.csv",paired)
    atomic_csv(batch/"group_summary.csv",cells)
    atomic_csv(batch/"group_vs_c2.csv",compare)
    atomic_csv(batch/"fixed36_vs_c2.csv",[r for r in paired if r["reference_mode"] == "confirm2" and r["comparison_mode"] == "fixed36"])
    request_ledger(batch)


def run(batch,follow):
    phase_check()
    templates = {r["case"]:cmd for r,cmd in design(batch/"system_confirm.py")}
    points = historic_points(batch)
    done = {}
    while True:
        rows = manifest_rows(batch)
        check(not any(r["status"] in ("failed","blocked") for r in rows),"Run failed; preserve the attempt and resume")
        if not follow:
            check(all(r["status"] == "complete" for r in rows),"All 36 simulations must finish before full audit")
        for e in rows:
            if e["status"] == "complete" and e["case"] not in done:
                done[e["case"]] = evaluate(batch,e,Path(e["run"]),templates[e["case"]],True)
                atomic_csv(batch/"results-partial.csv",[value["summary"] for value in done.values()])
        if len(done) == 36:
            attempt_records(batch,rows)
            exports(batch,[done[r["case"]] for r in rows],points)
            return
        time.sleep(10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("--follow",action="store_true")
    parser.add_argument("--ledger-only",action="store_true")
    args = parser.parse_args()
    if args.ledger_only:
        request_ledger(args.batch.resolve())
    else:
        run(args.batch.resolve(),args.follow)
