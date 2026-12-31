"""Audit offline MemCtrl counts, paired CPU intervals, and the Stage 2 ledger."""

import argparse
import math
from collections import Counter
from functools import lru_cache
from pathlib import Path

from check_run import l1d_read_sample, read_stats
from media_crossover_report import configuration
from media_order_cross_metrics import same_cpu_pair, snapshots
from phase_reversal_stage2_metrics import validate_hardware
from scale_metrics import SNAP
from memctrl_evidence_scan import (ACTIVITY, CORES, CPU, DEVICES, GLOBAL, MEM, PROJECT, Q_SAMPLE, REQUESTORS,
                                   SLICES, STEP, STAGES, check, digest, info, relative, rows, table)


COMPACT = ("read_bytes","write_bytes","rd_bursts","wr_bursts","rd_hits","wr_hits","rd_queue_ticks","rd_den","rd_latency_ticks",
           "rd_retry","wr_retry","rd_forwarded","wr_merged")
SOURCE_KIND = {**{f"{c}.data": "CPU cache downstream" for c in CORES},
               **{f"{c}.inst": "CPU instruction cache downstream" for c in CORES},
               "npu0":"NPU0 DMA","npu1":"NPU1 DMA","stream0":"ISP DMA","stream1":"Display DMA",
               "writebacks":"shared-path cache writeback"}
ORIGINAL_CASES = ("original-original-rt","original-original-guard1024","original-half-rt","original-half-guard1024")


def load_cache(batch, row):
    import json
    name = f"{row['stage']}--{row['case']}.json"
    part = json.loads((batch/"cache"/name).read_text(encoding="utf-8"))
    return part["stats"]


def integer_deltas(points):
    previous = {}
    incoming = Counter()
    for i,snapshot in enumerate(points,1):
        delta = {k:value-previous.get(k,0) for k,value in snapshot.items()}
        change = [k for k,value in delta.items() if value < 0]
        check(not change,f"Negative cumulative integer increment at slice {i}: {change}")
        incoming.update(delta)
        yield delta
        previous = snapshot
    check(dict(incoming)==points[-1],"Segment delta totals differ from the end snapshot")


def actual_stats(delta, burst_bytes):
    counts = {k:delta[v] for k,v in GLOBAL.items()}
    counts["rd_den"] = counts["rd_bursts"]
    check(counts["read_bytes"] == burst_bytes*counts["rd_bursts"] and counts["write_bytes"] == burst_bytes*counts["wr_bursts"] and
          counts["rd_hits"] <= counts["rd_bursts"] and counts["wr_hits"] <= counts["wr_bursts"] and
          counts["rd_queue_ticks"]+counts["rd_bus_ticks"] <= counts["rd_latency_ticks"],"DRAM totals are internally inconsistent")
    counts["rd_pending_delta"] = counts["rd_accepted_bursts"]-counts["rd_forwarded"]-counts["rd_bursts"]
    counts["wr_pending_delta"] = counts["wr_accepted_bursts"]-counts["wr_merged"]-counts["wr_bursts"]
    return counts


def requestors(sample):
    prefix = {MEM+v:k for k,v in REQUESTORS.items()}
    found = {}
    for key,value in sample.items():
        root,separator,name = key.partition("::")
        if root in prefix and separator and name not in ("total","samples"):
            found.setdefault(name,dict.fromkeys(REQUESTORS,0))[prefix[root]] = value
    return found


def queue_samples(sample, kind):
    name = MEM+kind+"::"
    observed = {int(k[len(name):]):v for k,v in sample.items() if k.startswith(name) and k[len(name):].isdigit()}
    return sum(observed.values()),sum(level*count for level,count in observed.items())


def pending_bound(segments, direction, cap):
    running = low = high = 0
    for row in segments:
        running += row[f"{direction}_pending_delta"]
        low,high = min(low,running),max(high,running)
    smallest,largest = -low,cap-high
    check(0 <= smallest <= largest <= cap, f"Pending burst bound impossible: {direction}/{cap}/{smallest}/{largest}")
    return {f"{direction}_pending_delta":running, f"{direction}_start_min":smallest, f"{direction}_start_max":largest,
            f"{direction}_end_min":smallest+running, f"{direction}_end_max":largest+running}


@lru_cache(maxsize=None)
def calibration(path):
    stats = read_stats(PROJECT/path/"stats.txt")
    expected = int(stats["simTicks"])
    check(expected == 20*STEP, f"Wrong feedback calibration window: {path}")
    return tuple(t/n for t,n in (l1d_read_sample(stats,c) for c in CORES))


def interval_rows(entry, raw, base_deltas, data, base_data):
    pure = entry["stage"] == "base"
    live = data["feedback"]
    replay = data["replay_periods"]
    check(not (live and replay) and len(live or replay) in (0,SLICES),f"Invalid feedback input {entry['case']}")
    kind = "live" if live else "replay" if replay else "cpu-only" if pure else "fixed"
    reference = calibration(Path(entry["calibration"])) if not pure else ()
    if not pure:
        check(same_cpu_pair(data,base_data),f"Changed workload or paired CPU window: {entry['case']}")
    requests, io = [], []
    for i,(delta,base) in enumerate(zip(integer_deltas(raw),base_deltas,strict=True),1):
        counts = actual_stats(delta,int(entry["burst_bytes"]))
        cpu = {name:delta[k] for name,k in CPU.items()}
        denom = {"base_"+key:base[k] for key,k in CPU.items() if key.endswith(("_inst","_cycles"))}
        check(all(cpu[c+"_cycles"] == denom["base_"+c+"_cycles"] == 100_000 and cpu[c+"_inst"] > 0 and
                  denom["base_"+c+"_inst"] > 0 and cpu[c+"_misses"] > 0 for c in CORES),f"CPU inactivity: {entry['case']}/{i}")
        ratio, mask, wait = {},0,{}
        for j,c in enumerate(CORES):
            inst,cycles,baseline,baseline_cycles = (cpu[c+"_inst"],cpu[c+"_cycles"],denom["base_"+c+"_inst"],denom["base_"+c+"_cycles"])
            ratio[c+"_ratio"] = (inst/cycles)/(baseline/baseline_cycles)
            if 10*inst*baseline_cycles < 9*baseline*cycles:
                mask |= 1<<j
            w = cpu[c+"_wait_ticks"]/cpu[c+"_misses"]
            wait[c+"_wait_ns"] = w/1000
            wait[c+"_wait_ratio"] = w/reference[j] if reference else ""
        worst = max(range(4),key=lambda j:wait[f"cpu{j}_wait_ratio"]) if reference else ""
        strength = wait[f"cpu{worst}_wait_ratio"] if reference else ""
        signal = ("U" if strength>1.12 else "D" if strength<1.05 else "H") if reference else ""
        period = live[i-1]["period_cycles"] if live else replay[i-1] if replay else data["budget_period"] if not pure else ""
        next_period = live[i-1]["next_period_cycles"] if live else ""
        tick = data["roi_start"]+i*STEP
        if live:
            check(live[i-1]["tick"]==tick and all(math.isclose(live[i-1]["core_wait_ratios"][j],wait[f"cpu{j}_wait_ratio"],rel_tol=1e-13) for j in range(4)) and
                  (i==SLICES or live[i]["period_cycles"]==next_period),f"Live feedback differs: {entry['case']}/{i}")
        values = {k.removeprefix("system."):delta.get(k,0) if not pure else "" for k in ACTIVITY}
        if not pure:
            check(sum(int(values[f"{d}.newRequests"]) for d in DEVICES.values()) == values["dma_budget.grants"] <= values["dma_budget.slots"],
                  f"Four-device grant totals differ: {entry['case']}/{i}")
        labels = dict(stage=entry["stage"],case=entry["case"],baseline_case=entry["baseline_case"],slice=i,end_tick=tick)
        req = requestors(delta)
        for metric,expected in (("rd_accepted_bursts","rd_accepted_bursts"),("wr_accepted_bursts","wr_accepted_bursts"),("rd_latency_ticks","rd_latency_ticks")):
            check(sum(r[metric] for r in req.values()) == counts[expected],f"Requester ledger differs {entry['case']}/{i}/{metric}")
        check(sum(r["rd_payload_bytes"] for r in req.values()) <= counts["read_bytes"] and
              sum(r["wr_payload_bytes"] for r in req.values()) <= counts["write_bytes"],f"Requester bytes exceed physical transfer {entry['case']}/{i}")
        for tag,r in req.items():
            if any(r.values()):
                requests.append(dict(**labels,requestor=tag,kind=SOURCE_KIND.get(tag,"unidentified"),**r))
        rd_q,wr_q = (queue_samples(delta,key) for key in Q_SAMPLE)
        check(rd_q[0] == counts["rd_accepted_bursts"]-counts["rd_forwarded"] and
              wr_q[0] == counts["wr_accepted_bursts"]-counts["wr_merged"],f"Histogram samples do not match actual enqueues {entry['case']}/{i}")
        io.append(dict(**labels,**counts,**cpu,**denom,**ratio,**wait,low_mask=f"{mask:x}",budget_origin=kind,period=period,
                       wait_signal=signal,max_wait_core=worst,max_wait_program=Path(data["binaries"][worst]).name if reference else "",
                       max_wait_ratio=strength,next_period=next_period,next_period_applied=int(bool(live) and i<SLICES),
                       rd_enqueue_samples=rd_q[0],rd_enqueue_depth_sum=rd_q[1],wr_enqueue_samples=wr_q[0],wr_enqueue_depth_sum=wr_q[1],**values))
    return io,requests


def span(entry, subset, name):
    metric = {k:sum(r[k] for r in subset) for k in (*GLOBAL,"rd_den","rd_enqueue_samples","rd_enqueue_depth_sum",
                                                   "wr_enqueue_samples","wr_enqueue_depth_sum")}
    labels = {k:entry[k] for k in ("stage","case","baseline_case")}
    width_us = len(subset)*100
    mask = [int(r["low_mask"],16) for r in subset]
    per_cpu = (sum(bool(v & (1<<i)) for v in mask) for i in range(4))
    result = dict(**labels,window=name,slices=len(subset),**metric,
                  read_MBps=metric["read_bytes"]/width_us,write_MBps=metric["write_bytes"]/width_us,
                  rd_queue_ns=metric["rd_queue_ticks"]/metric["rd_den"]/1000,rd_latency_ns=metric["rd_latency_ticks"]/metric["rd_den"]/1000,
                  rd_hit_rate=metric["rd_hits"]/metric["rd_bursts"],wr_hit_rate=(metric["wr_hits"]/metric["wr_bursts"] if metric["wr_bursts"] else ""),
                  rd_enqueue_depth=metric["rd_enqueue_depth_sum"]/metric["rd_enqueue_samples"],
                  wr_enqueue_depth=metric["wr_enqueue_depth_sum"]/metric["wr_enqueue_samples"],
                  low_mask="".join(r["low_mask"] for r in subset),**{f"low{i}":n for i,n in enumerate(per_cpu)},
                  low_slices=sum(v>0 for v in mask),low_core_slices=sum(v.bit_count() for v in mask),
                  worst_slice_ipc=min(r[c+"_ratio"] for r in subset for c in CORES))
    for c in CORES:
        inst,cycles,binst,bcycles = (sum(r[k] for r in subset) for k in (c+"_inst",c+"_cycles","base_"+c+"_inst","base_"+c+"_cycles"))
        result[c+"_ratio"] = (inst/cycles)/(binst/bcycles)
        result[c+"_wait_ns"] = sum(r[c+"_wait_ticks"] for r in subset)/sum(r[c+"_misses"] for r in subset)/1000
    result["min_ipc"]=min(result[c+"_ratio"] for c in CORES)
    for key,src in (("slots","dma_budget.slots"),("grants","dma_budget.grants"),("npu0_tiles","npu0.completedTiles"),("npu1_tiles","npu1.completedTiles"),
                    ("isp_loss","stream0.overflowLines"),("display_loss","stream1.underflowLines"),
                    ("isp_delivered","stream0.deliveredLines"),("display_delivered","stream1.deliveredLines")):
        result[key] = sum(r[src] for r in subset) if entry["stage"]!="base" else ""
    result.update(pending_bound(subset,"rd",int(entry["read_buffer_size"])) | pending_bound(subset,"wr",int(entry["write_buffer_size"])))
    return result


def stage2_ledger(entry, raw, intervals, proof):
    run = PROJECT/entry["run"]
    data, last = info(run),raw[-1]
    get = lambda source,field: last[f"system.{DEVICES[source]}.{field}"]
    slots,grants = (last[f"system.dma_budget.{name}"] for name in ("slots","grants"))
    req = {f"{s}_requests":get(s,"newRequests") for s in DEVICES}
    end = snapshots(run)
    output = dict(case=entry["case"],slots=slots,grants=grants,idle=slots-grants,**req)
    for i,s in enumerate(DEVICES):
        npu = s.startswith("npu")
        if npu:
            first,last_edge = (end[s,data[t]] for t in ("roi_start","roi_end"))
            counts = [(edge["inflight"],edge["retained"]) for edge in (first,last_edge)]
            measured = get(s,"completedTiles")
            partial = int(proof[f"{s}_input_partial_delta"])
            change = 4*(last_edge["fetching"]-first["fetching"]-measured)+partial+last_edge["output_credits"]-first["output_credits"]
            check(-3<=partial<=3 and measured==last_edge["completed"]-first["completed"] and
                  change==int(proof[f"{s}_unfinished_credit_delta"])==req[f"{s}_requests"]-20*measured,
                  f"NPU endpoint inventory differs in {run}/{s}")
            output[f"{s}_unfinished_credit_delta"] = int(proof[f"{s}_unfinished_credit_delta"])
        else:
            counts = [(e["inflight"]//64,e["retained"]//64) for e in
                      (dict(zip(SNAP,data[f"stream_{t}"][i],strict=True)) for t in ("start","end"))]
            output[f"{s}_deadlines"] = get(s,"rasterLines")
        pending,retained = counts[0]
        for row in intervals:
            a,p = (tuple(sum(row[f"{DEVICES[s]}.{d}{k}"] for d in ("read","write")) for k in ("Requests","Responses")) if npu else
                   tuple(row[f"{DEVICES[s]}.{k}"]//64 for k in ("issuedBytes","responseBytes")))
            d = DEVICES[s]
            queue_delta = row[f"{d}.newRequests"]-a
            check(queue_delta==row[f"{d}.rejected"]-row[f"{d}.retries"],f"Rejection balance differs {run}/{s}")
            pending,retained=pending+a-p,retained+queue_delta
            check(0<=pending<=8 and 0<=retained<=1,f"In-flight state outside capacity {run}/{s}")
        check((pending,retained)==counts[1],f"Transport end state disagrees with original snapshots {run}/{s}")
    check(all(int(proof[k])==v for k,v in output.items() if k!="case" and not k.endswith("_deadlines")) and
          output["isp_deadlines"]==output["display_deadlines"]==int(proof["deadlines_verified"]),f"Stage 2 ledger mismatch: {run}")
    return dict(**output,retry_and_inflight_match=1,tile_boundary_match=1,segments_checked=len(intervals))


def chunks(batch,stem,entries,n):
    for i in range(0,len(entries),n):
        filename = batch/f"{stem}-part{i//n+1}.csv"
        table(filename,entries[i:i+n])
        check(len(filename.read_text(encoding="utf-8"))<=14_000,f"Terminal output exceeds limit: {filename}")


def archived_equal(archive, summary, intervals):
    integers = ("slots","grants","npu0_tiles","npu1_tiles","isp_loss","display_loss")
    decimals = ("min_ipc","worst_slice_ipc",*(f"{c}_ratio" for c in CORES))
    return (all(int(archive[k])==summary[k] for k in integers) and
            all(math.isclose(float(archive[k]),summary[k],rel_tol=1e-13) for k in decimals) and
            int(archive["low_slices"])==sum(any(row[f"{c}_ratio"]<0.90 for c in CORES) for row in intervals) and
            int(archive["low_core_slices"])==sum(row[f"{c}_ratio"]<0.90 for row in intervals for c in CORES))


def export_case(batch,entry,raw,baseline,basemeta,archive):
    data = info(PROJECT/entry["run"])
    validate_hardware(configuration(PROJECT/entry["run"]),configuration(PROJECT/basemeta["run"]))
    calculated,by_requestor = interval_rows(entry,raw,baseline,data,info(PROJECT/basemeta["run"]))
    directory = batch/"analysis"/entry["stage"]/entry["case"]
    directory.mkdir(parents=True,exist_ok=True)
    table(directory/"increments_100us.csv",calculated)
    table(directory/"requestors_100us.csv",by_requestor)
    metrics = [span(entry,calculated[a:b],label) for a,b,label in ((0,SLICES,"full34"),(0,170,"first17"),(170,SLICES,"last17"))]
    check(archive is None or archived_equal(archive,metrics[0],calculated),f"Archived IPC/transport summary differs: {entry['case']}")
    definition = {k:entry[k] for k in ("stage","case","baseline_case")}
    grouped = requestors(raw[-1])
    for tag,values in grouped.items():
        measured = [r for r in by_requestor if r["requestor"]==tag]
        check(all(sum(r[k] for r in measured)==v for k,v in values.items()),f"Requester interval sum differs: {entry['case']}/{tag}")
    return calculated,metrics,[dict(**definition,requestor=tag,kind=SOURCE_KIND.get(tag,"unidentified"),**value)
                               for tag,value in grouped.items()],definition


def recompute(batch):
    provenance = rows(batch/"raw_provenance.csv")
    archives = {stage:{r["case"]:r for r in rows(path/"results.csv")} for stage,path in STAGES.items()}
    proof2 = {r["case"]:r for r in rows(STAGES["2"]/"conservation.csv")}
    baseline_meta = {r["case"]:r for r in provenance if r["stage"]=="base"}
    bases = {k:list(integer_deltas(load_cache(batch,v))) for k,v in baseline_meta.items()}
    stage2, outputs, windows, req, receipts, masks, graphs, ints, ties = ([] for _ in range(9))
    first,originals,regressions = {},{},{}
    for entry in provenance:
        stage,case = entry["stage"],entry["case"]
        print("AUDIT",stage,case,flush=True)
        raw = load_cache(batch,entry)
        base_case = entry["baseline_case"]
        archive = archives[stage][case] if stage in archives else None
        parts,summary,sources,labels = export_case(batch,entry,raw,bases[base_case],baseline_meta[base_case],archive)
        full = summary[0]
        windows.extend(summary)
        req.extend(sources)
        outputs.append(dict(stage=stage,case=case,**{k:full[k] for k in COMPACT}))
        receipts.append(dict(**labels,slices=len(parts),nonnegative=1,sums_to_endpoint=1,ipc_archive_match=1 if archive else "",
                             requester_ledger_match=1,read_burst_den_match=1,same_tick_duplicate_dumps=entry["same_tick_duplicate_dumps"]))
        if stage != "base":
            masks.append(dict(**labels,**{k:full[k] for k in ("low_mask","low0","low1","low2","low3","low_slices","low_core_slices")}))
            for segment in parts:
                for i,c in enumerate(CORES):
                    archived_low = segment[f"{c}_ratio"] < .90
                    strict_low = bool(int(segment["low_mask"],16) & (1<<i))
                    if archived_low != strict_low:
                        a,ac,b,bc = (segment[k] for k in (f"{c}_inst",f"{c}_cycles",f"base_{c}_inst",f"base_{c}_cycles"))
                        check(10*a*bc==9*b*ac and archived_low,f"Non-tie threshold mismatch: {case}/{c}")
                        ties.append(dict(**labels,slice=segment["slice"],cpu=c,inst=a,cycles=ac,base_inst=b,base_cycles=bc,
                                         strict_low=int(strict_low),archived_float_low=int(archived_low),float_ratio=segment[f"{c}_ratio"]))
        if stage=="2":
            stage2.append(stage2_ledger(entry,raw,parts,proof2[case]))
        if stage in ("1","2"):
            first[case] = parts
        if stage=="2" and case in ORIGINAL_CASES:
            originals[case.removeprefix("original-")] = (entry,raw)
            graphs.append(dict(case=case,**{k:"|".join(str(r[k]) for r in parts) for k in ("read_bytes","write_bytes","rd_queue_ticks","rd_den")}))
        if stage=="3" and case.startswith("confirm1-"):
            regressions[case.removeprefix("confirm1-")] = (entry,raw)
        if (stage=="2" and case in ORIGINAL_CASES) or (stage=="base" and case=="baseline-f75-c0-cpu-only-w34000"):
            for c in CORES:
                cycles = {r[f"{c}_cycles"] for r in parts}
                check(cycles=={100_000},f"Cycle compression cannot be used for {case}/{c}")
                ints.append(dict(case=case,cpu=c,inst="|".join(str(r[f"{c}_inst"]) for r in parts),cycles=100_000))
    table(batch/"full_window.csv",outputs)
    chunks(batch,"full-window",outputs,43)
    table(batch/"windows.csv",windows)
    table(batch/"requestors_34ms.csv",req)
    table(batch/"audit_cases.csv",receipts)
    table(batch/"audit_by_stage.csv",[dict(stage=stage,cases=sum(r["stage"]==stage for r in receipts),
          slices=sum(r["slices"] for r in receipts if r["stage"]==stage),nonnegative=1,endpoint_match=1,requestor_ledger_match=1,
          ipc_archive_matches=sum(r["ipc_archive_match"]==1 for r in receipts if r["stage"]==stage)) for stage in (*STAGES,"base")])
    table(batch/"low_masks.csv",masks)
    table(batch/"ipc_exact_threshold_ties.csv",ties)
    chunks(batch,"low-masks",masks,24)
    table(batch/"stage2_four_source.csv",stage2,("case","slots","grants","idle","isp_requests","display_requests","npu0_requests",
          "npu1_requests","npu0_unfinished_credit_delta","npu1_unfinished_credit_delta","isp_deadlines","display_deadlines",
          "retry_and_inflight_match","tile_boundary_match","segments_checked"))
    table(batch/"stage2_dram_graph.csv",graphs)
    chunks(batch,"stage2-dram-graph",graphs,1)
    table(batch/"stage2_cpu_increments.csv",ints)
    chunks(batch,"stage2-cpu-increments",ints,2)
    match_historical(batch,originals,regressions)
    compare(batch,windows,first)


def match_historical(batch,old,new):
    matched = []
    check(set(old)==set(new) and len(old)==4,"Four C1 pairs are required")
    for pair in old:
        (left,a),(right,b) = old[pair],new[pair]
        compare_stats = [k for k in a[-1] if k in b[-1]]
        same = sum(x==y for x,y in zip(a,b,strict=True))
        before,after = (info(PROJECT/r["run"]) for r in (left,right))
        keep = ("feedback","stream_start","stream_end","roi_start","roi_end")
        exact = all(before[k]==after[k] for k in keep)
        npu = snapshots(PROJECT/left["run"])==snapshots(PROJECT/right["run"])
        check(same==SLICES and exact and npu,f"Historical C1 replay does not match: {pair}")
        matched.append(dict(pair=pair,stage2_case=left["case"],stage3_case=right["case"],slices_matched=same,stats_keys_matched=len(compare_stats),
                            all_requestors_and_histograms_exact=1,feedback_and_media_exact=int(exact),npu_edges_exact=int(npu)))
    table(batch/"historical_c1_regression.csv",matched)


def compare(batch,all_windows,first):
    index = {(r["stage"],r["case"],r["window"]):r for r in all_windows}
    metrics = ("read_MBps","write_MBps","rd_queue_ns","rd_latency_ns","rd_hit_rate","wr_hit_rate","rd_retry","wr_retry","slots",
               "grants","min_ipc","worst_slice_ipc","low_slices","low_core_slices","npu0_tiles","npu1_tiles","isp_delivered","display_delivered")
    compared = []

    def pair(category, phase, stage1, case1, stage2, case2):
        for window in ("full34","first17","last17"):
            a,b = index[stage1,case1,window],index[stage2,case2,window]
            compared.append(dict(comparison=category,phase=phase,window=window,left_stage=stage1,left=case1,right_stage=stage2,right=case2,
                                 **{f"delta_{k}":b[k]-a[k] for k in metrics}))

    for phase in ("original","half"):
        for track,other in (("rt","guard1024"),("guard1024","rt")):
            prefix = "A" if track=="rt" else "B"
            other_prefix = "B" if track=="rt" else "A"
            left,right = f"{prefix}-{phase}-{track}-to-rt",f"{other_prefix}-{phase}-{track}-to-guard1024"
            check(all((a["period"],a["dma_budget.slots"])==(b["period"],b["dma_budget.slots"]) for a,b in
                      zip(first[left],first[right],strict=True)),f"Unequal replay schedule {left} / {right}")
            pair("same_track_G_minus_RT",phase,"1",left,"1",right)
        for policy in ("rt","guard1024"):
            pair("swapped_minus_original",phase,"2",f"original-{phase}-{policy}","2",f"swapped-{phase}-{policy}")
            pair("C2_minus_C1",phase,"3",f"confirm1-{phase}-{policy}","3",f"confirm2-{phase}-{policy}")
            pair("fixed36_minus_fixed24",phase,"3",f"fixed24-{phase}-{policy}","4S",f"development-f75-c256-{phase}-s0-{policy}-fixed36")
    for r in rows(STAGES["4S"]/"results.csv"):
        if r["mode"]!="fixed36":
            continue
        phase,policy=r["phase"],r["policy"]
        if r["scope"]=="development":
            pair("fixed36_minus_C2",phase,"3",f"confirm2-{phase}-{policy}","4S",r["case"])
            continue
        group = "hold" if r["scope"]=="holdout" else "reg"
        root=f"{group}-f{r['fps']}-c{r['cycles']}-s{r['seed_index']}-{policy}"
        pair("C2_minus_C1",phase,"4A",root+"-confirm1","4A",root+"-confirm2")
        pair("fixed36_minus_C2",phase,"4A",root+"-confirm2","4S",r["case"])
        pair("fixed36_minus_fixed24",phase,"4S",r["point"]+"-fixed24","4S",r["case"])
    table(batch/"matched_comparisons.csv",compared)
    context = []
    columns = ("case","slice","period","next_period","max_wait_core","max_wait_program","max_wait_ratio","wait_signal","read_bytes",
               "write_bytes","rd_hits","wr_hits","rd_queue_ticks","rd_den","rd_latency_ticks","rd_retry","wr_retry","low_mask",
               "dma_budget.slots","dma_budget.grants")
    for r in rows(STAGES["2"]/"first_divergence.csv"):
        location = int(r["first_decision_slice"])
        indices = set(range(max(1,location-3),location+5))|set(range(168,174))
        for policy in ("rt","guard1024"):
            for item in first[f"{r['layout']}-{r['phase']}-{policy}"]:
                if item["slice"] in indices:
                    context.append(dict(layout=r["layout"],phase=r["phase"],policy=policy,first_decision_slice=location,
                                        first_active_slice=r["first_active_slice"],**{k:item[k] for k in columns}))
    table(batch/"feedback_context.csv",context)


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("batch",type=Path)
    args=p.parse_args()
    recompute(args.batch.resolve())
