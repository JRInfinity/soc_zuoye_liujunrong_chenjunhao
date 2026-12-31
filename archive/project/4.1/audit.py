"""Reconstruct the 4.1 workload phase, control, and physical traffic ledgers."""
import argparse
import csv
import io
import json
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from configparser import ConfigParser
from functools import lru_cache
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path

from prepare import DIR, PROJECT, OLD, EPOCH_NS, digest
from run import latest, plan

sys.path.insert(0,str(PROJECT))
from memctrl_evidence_scan import ACTIVITY, CORES, CPU, GLOBAL, SCAN, STEP, check, table
from memctrl_evidence_analyze import actual_stats, integer_deltas, pending_bound, queue_samples, requestors
from media_crossover import info, opportunities
from media_order_cross_metrics import point_metrics, same_cpu_pair, snapshots
from media_feedback_cap_metrics import GAPS
from phase_reversal_stage1_metrics import transport_slices
from media_qos_metrics import miss_rows
from scale_metrics import SNAP, REGION

EXTRA = re.compile(rb"(?m)^(" + b"|".join(re.escape(x.encode()) for x in
                  (*GAPS,"system.npu0.selectedWrites","system.npu1.selectedWrites")) + rb")[ \t]+(\d+)")
METHOD = re.compile(rb"(?m)^(simTicks)[ \t]+(\d+)|" + EXTRA.pattern.removeprefix(b"(?m)"))

@lru_cache(maxsize=6)
def points(run):
    path=run/"stats.txt"
    count=info(run)["roi_slices"]
    def scan(line_pattern):
        data={}
        with path.open("rb") as file, mmap(file.fileno(),0,access=ACCESS_READ) as buffer:
            for match in line_pattern.finditer(buffer):
                fields=[v for v in match.groups() if v is not None]
                key,value=fields[0].decode(),int(fields[1])
                if key=="simTicks":
                    stamp=value
                    raw=data.setdefault(stamp,{})
                else:
                    check(key not in raw or raw[key]==value,f"{run} repeated {stamp} {key}")
                    raw[key]=value
        return data
    records=scan(SCAN)
    optional=scan(METHOD)
    check(list(records)==list(range(STEP,(count+1)*STEP,STEP)),f"Incomplete snapshots {run}")
    for tick,r in records.items():
        r.update(optional[tick])
        r["simTicks"]=tick
    keys=set.union(*(set(r) for r in records.values()))
    check(set(GLOBAL.values())<=keys,f"Missing DRAM metrics {run}")
    return [{k:raw.get(k,0) for k in keys} for raw in records.values()]

def cfg(run):
    c=ConfigParser(interpolation=None)
    c.read(run/"config.ini")
    return c

def switches(run, meta):
    phase=meta["dynamic_phase_us"]
    start,end=meta["roi_start"],meta["roi_end"]
    check(start==EPOCH_NS*1000 and meta["dma_launch_tick"]==start-50_000_000,run)
    with (run/"switches.tsv").open() as src:
        rows=list(csv.DictReader(src,delimiter="\t"))
    grouped=defaultdict(dict)
    for r in rows:
        cpu,index,target,tick,error=map(int,(r[k] for k in ("cpu","phase_index","target_tick","actual_tick","error_ps")))
        check(cpu in (1,3) and 0<=error==tick-target<phase*1_000_000 and target==start+index*phase*1_000_000, r)
        check(index not in grouped[cpu] and r["state"]==("stream" if index%2 else "compute"),r)
        grouped[cpu][index]=r
    expected=list(range((end-start)//(phase*1_000_000)))
    for cpu in (1,3):
        check([i for i in grouped[cpu] if int(grouped[cpu][i]["target_tick"])<end]==expected,(run,cpu,len(rows)))
    for idx in expected:
        delay=abs(int(grouped[1][idx]["actual_tick"])-int(grouped[3][idx]["actual_tick"]))
        yield dict(phase_index=idx,target_tick=grouped[1][idx]["target_tick"],state=grouped[1][idx]["state"],
                   cpu1_tick=grouped[1][idx]["actual_tick"],cpu3_tick=grouped[3][idx]["actual_tick"],
                   cpu1_error_ps=grouped[1][idx]["error_ps"],cpu3_error_ps=grouped[3][idx]["error_ps"],skew_ps=delay)

def calibration():
    run=latest("calibration")
    meta=info(run)
    snap=points(run)[-1]
    check(meta["roi_slices"]==100 and meta["dynamic_phase_us"]==5000,meta)
    sample=[dict(cpu=core,wait_ticks=snap[CPU[f"{core}_wait_ticks"]],misses=snap[CPU[f"{core}_misses"]]) for core in CORES]
    for val in sample:
        val["mean_wait_ps"]=val["wait_ticks"]/val["misses"]
        val["run"]=str(run.relative_to(DIR))
    return sample

def cpu_keys(core):
    return (CPU[f"{core}_inst"],CPU[f"{core}_cycles"])

def exact_low(a,b,core):
    inst,cycles=cpu_keys(core)
    return 10*a[inst]*b[cycles] < 9*b[inst]*a[cycles]

def ipc_ratio(a,b,core):
    inst,cycles=cpu_keys(core)
    return (a[inst]/a[cycles])/(b[inst]/b[cycles])

def regression():
    run=latest("regression")
    recent, old=info(run),info(OLD)
    for key in recent:
        if key!="binaries":
            check(recent[key]==old[key],f"Regression metadata mismatch: {key}")
    a,b=points(run),points(OLD)
    check(a==b and snapshots(run)==snapshots(OLD),"Regression integer or endpoint mismatch")
    table(DIR/"regression_audit.csv",[dict(case="confirm1-original-rt",slices=len(a),keys=len(a[0]),
          matches=1,npu0_tiles=a[-1]["system.npu0.completedTiles"],npu1_tiles=a[-1]["system.npu1.completedTiles"],
          isp_loss=a[-1]["system.stream0.overflowLines"],display_loss=a[-1]["system.stream1.underflowLines"],
          slots=a[-1]["system.dma_budget.slots"],grants=a[-1]["system.dma_budget.grants"],
          source=str(OLD.relative_to(PROJECT)),run=str(run.relative_to(DIR)))])

def phase_summaries(case,phase,segments):
    per_state=defaultdict(list)
    for row in segments:
        per_state[row["state"]].append(row)
    result=[]
    for state,items in per_state.items():
        for core in CORES:
            t=sum(r[f"{core}_wait_ticks"] for r in items)
            n=sum(r[f"{core}_misses"] for r in items)
            result.append(dict(case=case,phase_us=phase,state=state,cpu=core,slices=len(items),misses=n,wait_ticks=t,
              mean_wait_ps=t/n if n else "",inst=sum(r[f"{core}_inst"] for r in items),
              cycles=sum(r[f"{core}_cycles"] for r in items),zero_miss_slices=sum(r[f"{core}_misses"]==0 for r in items)))
    return result

def compact_csv(filename, rows, split_size):
    if not rows:
        return
    for row in rows:
        check(all(str(x).isascii() and not any(c in str(x) for c in (",", "\r", "\n"))
                  for x in row.values()),f"Unsafe compact CSV field in {filename}")
    fields=list(dict.fromkeys(key for row in rows for key in row))
    table(DIR/filename,rows,fields)
    chunks=DIR/"terminal"
    chunks.mkdir(exist_ok=True)
    stem=Path(filename).stem
    for part,j in enumerate(range(0,len(rows),split_size),1):
        path=chunks/f"{stem}-part{part:02d}.csv"
        table(path,rows[j:j+split_size],fields)
        check(len(path.read_text())<=12500,path)

def probe_audit():
    allrows=[]
    allsw=[]
    for case in ("probe-cpu","probe-mixed"):
        run=latest(case)
        m=info(run)
        check(m["roi_slices"]==8,case)
        sw=list(switches(run,m))
        allsw.extend(dict(case=case,**r) for r in sw)
        stats=points(run)
        data=[{name:row[value] for name,value in CPU.items()} | {"state": "stream" if i%2 else "compute"}
              for i,row in enumerate(integer_deltas(stats))]
        states=phase_summaries(case,100,data)
        for core in ("cpu1","cpu3"):
            match={r["state"]:r for r in states if r["cpu"]==core}
            a,b=match["compute"]["misses"],match["stream"]["misses"]
            check(b>10*max(1,a),(case,core,a,b))
        allrows.extend(states)
    table(DIR/"probe_summary.csv",allrows)
    table(DIR/"probe_switches.csv",allsw)
    print("Short probes verified: common epoch, both cores transition in each phase, stream misses >10x compute",flush=True)


def audit_case(entry):
    case,mode,phase,slices=entry
    run=latest(case)
    meta=info(run)
    check((run/"status.txt").read_text().strip()=="0",case)
    base_case="probe-cpu" if case.startswith("probe-") else f"p{phase}-cpu-only"
    base=latest(base_case)
    baseline=info(base)
    check((base/"status.txt").read_text().strip()=="0",base_case)
    live=mode in ("c1","c2")
    pure=mode=="cpu-only"
    check(meta["cause"]=="simulate() limit reached" and meta["roi_slices"]==slices and
          meta["roi_end"]-meta["roi_start"]==slices*STEP and
          meta["dynamic_phase_us"]==phase and same_cpu_pair(meta,baseline),case)
    check(meta["dma_policy"]=="rt" and (len(meta["feedback"])==slices if live else not meta["feedback"]),case)
    configuration=cfg(run)
    expected=cfg(OLD)
    for sec in ("system.clk_domain","system.membus","system.l2cache","system.mem_ctrl","system.mem_ctrl.dram",
                *(f"system.{c}.dcache" for c in CORES),*(f"system.{c}.icache" for c in CORES)):
        check(dict(configuration[sec])==dict(expected[sec]),f"Unexpected hardware {case} {sec}")
    for i in range(2):
        npu,media=configuration[f"system.npu{i}"],configuration[f"system.stream{i}"]
        check(npu.getint("compute_cycles")==256 and media.getint("fps")==75 and media.getint("phase")==0 and
              media.getint("buffer_lines")==3 and media.getint("prefill")==50_000_000,case)
    period=24 if pure or live else int(mode[5:])
    check(configuration["system.dma_budget"].getint("period_cycles")==period and
          configuration["system.dma_budget"].getboolean("real_time"),case)
    regions=REGION.findall((run/"simulation.log").read_text())
    check(regions==REGION.findall((base/"simulation.log").read_text()) and len(regions)==4,case)
    layout=[]
    previous=0
    for address,size,source,requestor in sorted(regions,key=lambda r:int(r[0])):
        start,capacity=int(address),int(size)
        check(previous<=start and capacity>0 and len({r[3] for r in regions})==4,case)
        previous=start+capacity
        layout.append(dict(case=case,source=source,requestor=requestor,physical_base=start,bytes=capacity,end_exclusive=previous))
    for j,core in enumerate(CORES):
        proc=configuration[f"system.{core}.workload"]
        check(proc.getint("pid")==100+j and proc["cmd"].split()==
              ([meta["binaries"][j],str(j)] if j in (1,3) else [meta["binaries"][j]]),(case,proc["cmd"]))
    table(run/"dma_layout.csv",layout)
    observed_switches=list(switches(run,meta))
    base_switches=list(switches(base,baseline))
    check([(r["target_tick"],r["state"]) for r in observed_switches]==
          [(r["target_tick"],r["state"]) for r in base_switches],case)
    for row,ref in zip(observed_switches,base_switches,strict=True):
        for c in (1,3):
            row[f"cpu{c}_delta_vs_base_ps"]=int(row[f"cpu{c}_tick"])-int(ref[f"cpu{c}_tick"])
    table(run/"switch_audit.csv",observed_switches)
    raw,ref=points(run),points(base)
    raw_cpu=[{k:r.get(k,0) for k in CPU.values()} for r in raw]
    ref_cpu=[{k:r.get(k,0) for k in CPU.values()} for r in ref]
    cum_fields=[k for k in raw[-1] if k not in GAPS]
    raw_delta=list(integer_deltas([{k:r[k] for k in cum_fields} for r in raw]))
    ref_delta=list(integer_deltas(ref_cpu))
    calib=calibration()
    means=[r["mean_wait_ps"] for r in calib]
    if live:
        check(meta["calibration_wait_ps"]==means,case)
    streak=0
    aud=[]
    for i,(actual,denom) in enumerate(zip(raw_delta,ref_delta,strict=True),1):
        fields={k:actual.get(v,0) for k,v in CPU.items()}
        check(all(fields[f"{c}_cycles"]==100000 and fields[f"{c}_inst"]>0 for c in CORES),(case,i,fields))
        ratios=[fields[f"{c}_wait_ticks"]/fields[f"{c}_misses"]/b if fields[f"{c}_misses"] else None
                for c,b in zip(CORES,means,strict=True)]
        valid=[(v,j) for j,v in enumerate(ratios) if v is not None]
        top,dominant=max(valid,key=lambda p:(p[0],-p[1])) if valid else (None,None)
        signal="M" if top is None else "U" if top>1.12 else "D" if top<1.05 else "H"
        streak=streak+1 if signal=="U" else 0
        confirm=int(mode[1]) if live else 0
        next_period=period
        if live:
            if streak>=confirm:
                next_period=min(68,period+4)
            elif signal=="D":
                next_period=max(8,period-4)
            expect=meta["feedback"][i-1]
            check(expect==dict(tick=meta["roi_start"]+i*STEP,period_cycles=period,
                               core_wait_ratios=ratios,next_period_cycles=next_period),(case,i,expect,ratios))
        delta=next_period-period if i<slices else 0
        nominal=(i-1)//(phase//100)
        mask=sum(1<<j for j,c in enumerate(CORES) if exact_low(actual,denom,c))
        aud.append(dict(slice=i,phase_index=nominal,state="stream" if nominal%2 else "compute",
                        begin_tick=meta["roi_start"]+(i-1)*STEP,end_tick=meta["roi_start"]+i*STEP,
                        **fields,**{f"base_{k}":denom[v] for k,v in CPU.items()},
                        **{f"{c}_ratio":ipc_ratio(actual,denom,c) for c in CORES},
                        **{f"{c}_wait_ratio":r for c,r in zip(CORES,ratios,strict=True)},
                        max_wait=top,dominant=dominant,signal=signal,streak=streak,filtered=int(live and signal=="U" and streak<confirm),
                        clamped=int(live and ((signal=="D" and period==8) or (signal=="U" and streak>=confirm and period==68))),
                        period=period,next_period=next_period,applied_delta=delta,low_mask=format(mask,"x"),
                        **{name.removeprefix("system."):actual.get(name,0) for name in ACTIVITY},
                        **{name.removeprefix("system."):actual.get(name,0) for name in
                           ("system.npu0.selectedWrites","system.npu1.selectedWrites")},**actual_stats(actual,64),
                        **{f"{d}_{name}":count for d in ("rd","wr") for name,count in zip(
                           ("queue_samples","queue_depth_sum"),queue_samples(actual,d+"QLenPdf"),strict=True)}))
        period=next_period
    periods=[r["period"] for r in aud]
    if pure:
        check(not any(raw[-1].get(name,0) for name in ACTIVITY) and all(x is None for x in meta["npu_start_ticks"]),case)
        proof=dict(case=case,slots=0,grants=0,idle=0)
        losses=[]
    else:
        schedule=list(opportunities(periods,dict(meta,workbegin=meta["dma_launch_tick"])))
        _,proof,transport=point_metrics(dict(case=case,fps=75,track=mode,policy="rt"),run,
                                      dict(meta,replay_periods=periods),schedule,slices,base)
        transport_slices(transport,proof,run)
        for row,other in zip(aud,transport,strict=True):
            row.update({k:v for k,v in other.items() if "inflight_end" in k or "retain_end" in k or k=="idle"})
        losses=miss_rows(run,case,configuration,meta,aud,periods)
        for i in range(2):
            first,last=(dict(zip(SNAP,meta[k][i],strict=True)) for k in ("stream_start","stream_end"))
            epoch=last["epoch"]
            hz=75*1080
            asof=lambda tick:max(0,(tick-epoch)*hz//10**12)
            prior=asof(meta["roi_start"])
            for r in aud:
                current=asof(r["end_tick"])
                check(r[f"stream{i}.rasterLines"]==current-prior,(case,i,r["slice"],r[f"stream{i}.rasterLines"],current-prior))
                prior=current
            for k,stat in (("raster","rasterLines"),("delivered","deliveredLines"),("overflow","overflowLines"),("underflow","underflowLines")):
                check(last[k]-first[k]==raw[-1].get(f"system.stream{i}.{stat}",0),(case,i,k))
    table(run/"segments_100us.csv",aud)
    table(run/"snapshots_100us.csv",[dict(end_tick=meta["roi_start"]+(i+1)*STEP,**r) for i,r in enumerate(raw)])
    traffic=[]
    for i,(d,a) in enumerate(zip(raw_delta,aud,strict=True),1):
        callers=requestors(d)
        for key in ("rd_accepted_bursts","wr_accepted_bursts","rd_latency_ticks"):
            check(sum(values[key] for values in callers.values())==a[key],(case,i,key))
        for direction,operation in (("rd","read"),("wr","write")):
            check(sum(values[f"{direction}_payload_bytes"] for values in callers.values())<=a[f"{operation}_bytes"],
                  (case,i,direction))
            eliminated=a["rd_forwarded"] if direction=="rd" else a["wr_merged"]
            check(a[f"{direction}_queue_samples"]==a[f"{direction}_accepted_bursts"]-eliminated,(case,i,direction))
        for name,counts in sorted(callers.items()):
            if any(counts.values()):
                traffic.append(dict(slice=i,requestor=name,**counts))
    table(run/"requestors_100us.csv",traffic)
    mem=configuration["system.mem_ctrl.dram"]
    queues={k:v for direction,key in (("rd","read_buffer_size"),("wr","write_buffer_size"))
            for k,v in pending_bound(aud,direction,mem.getint(key)).items()}
    dram_rows=[]
    for state in ("full","compute","stream"):
        chosen=[r for r in aud if state=="full" or r["state"]==state]
        count=len(chosen)
        totals={k:sum(r[k] for r in chosen) for k in (*GLOBAL,"rd_den","rd_queue_samples","wr_queue_samples",
                                                     "rd_queue_depth_sum","wr_queue_depth_sum")}
        dram_rows.append(dict(case=case,phase_us=phase,mode=mode,state=state,slices=count,**totals,
                              read_MBps=totals["read_bytes"]/(100*count),write_MBps=totals["write_bytes"]/(100*count),
                              rd_mean_queue_ns=totals["rd_queue_ticks"]/totals["rd_den"]/1000 if totals["rd_den"] else "",
                              **(queues if state=="full" else {})))
    table(run/"dram_windows.csv",dram_rows)
    if losses:
        table(run/"loss_events.csv",losses)
    table(run/"conservation.csv",[proof])
    responses=[]
    for sw in observed_switches:
        j=sw["phase_index"]
        matching=[r for r in aud if r["phase_index"]==j]
        sign=1 if sw["state"]=="stream" else -1
        actions=[r for r in matching if r["applied_delta"]]
        desired=[r for r in actions if r["applied_delta"]*sign>0]
        responses.append(dict(case=case,phase_us=phase,**sw,first_action_tick=actions[0]["end_tick"] if actions else "",
                              first_desired_tick=desired[0]["end_tick"] if desired else "",no_desired=int(not desired),
                              first_desired_delay_ps=desired[0]["end_tick"]-int(sw["target_tick"]) if desired else "",
                              applied_in_same_phase=int(bool(desired) and desired[0]["end_tick"]<int(sw["target_tick"])+phase*1_000_000),
                              up=sum(r["applied_delta"]>0 for r in matching),down=sum(r["applied_delta"]<0 for r in matching),
                              low_slices=sum(r["low_mask"]!="0" for r in matching),
                              npu0_tiles=sum(r["npu0.completedTiles"] for r in matching),
                              npu1_tiles=sum(r["npu1.completedTiles"] for r in matching)))
    table(run/"phase_response.csv",responses)
    def longest(predicate):
        n=best=0
        for row in aud:
            n=n+1 if predicate(row) else 0
            best=max(n,best)
        return best
    active=[r["applied_delta"] for r in aud if r["applied_delta"]]
    last=raw[-1]
    summary=dict(case=case,mode=mode,phase_us=phase,run=str(run.relative_to(DIR)),base_case=base_case,
                 base_run=str(base.relative_to(DIR)),calibration="calibration-10ms",roi_start_ps=meta["roi_start"],
                 roi_end_ps=meta["roi_end"],segments=len(aud),
                 **{k:last.get(v,0) for k,v in CPU.items() if k.endswith(("_inst","_cycles"))},
                 **{f"base_{k}":ref[-1].get(v,0) for k,v in CPU.items() if k.endswith(("_inst","_cycles"))},
                 **{f"{c}_ratio":ipc_ratio(last,ref[-1],c) for c in CORES},
                 worst_short=min(r[f"{c}_ratio"] for r in aud for c in CORES),
                 low_slices=sum(r["low_mask"]!="0" for r in aud),
                 low_core_slices=sum(int(r["low_mask"],16).bit_count() for r in aud),
                 longest_low_slices=longest(lambda r:r["low_mask"]!="0"),
                 npu0_tiles=last.get("system.npu0.completedTiles",0),
                 npu1_tiles=last.get("system.npu1.completedTiles",0),
                 max_gap0_us="" if pure else last[GAPS[0]]/1e6,max_gap1_us="" if pure else last[GAPS[1]]/1e6,
                 isp_loss=last.get("system.stream0.overflowLines",0),display_loss=last.get("system.stream1.underflowLines",0),
                 isp_due=last.get("system.stream0.rasterLines",0),display_due=last.get("system.stream1.rasterLines",0),
                 isp_delivered=last.get("system.stream0.deliveredLines",0),display_delivered=last.get("system.stream1.deliveredLines",0),
                 slots=proof["slots"],grants=proof["grants"],up=sum(a>0 for a in active),down=sum(a<0 for a in active),
                 flips=sum(a!=b for a,b in zip(active,active[1:])),
                 missing_samples=sum(r["max_wait"] is None for r in aud),
                 no_desired_phases=sum(r["no_desired"] for r in responses) if live else "",
                 first_effective_us=next(((r["end_tick"]-meta["roi_start"])/1e6 for r in aud if r["applied_delta"]),""),
                 cpu_pass=int(not any(exact_low(last,ref[-1],c) for c in CORES)),
                 max_switch_error_ps=max(int(r[f"cpu{c}_error_ps"]) for r in observed_switches for c in (1,3)),
                 max_switch_skew_ps=max(r["skew_ps"] for r in observed_switches),
                 max_switch_delta_vs_baseline_ps=max(abs(r[f"cpu{c}_delta_vs_base_ps"]) for r in observed_switches for c in (1,3)))
    summary["quality_pass"]=int(summary["cpu_pass"] and not (summary["isp_loss"] or summary["display_loss"])) if not pure else ""
    print(f"Audited {case}, {slices} slices, pass={summary['quality_pass']}",flush=True)
    mask=dict(case=case,mode=mode,phase_us=phase,low_mask="".join(r["low_mask"] for r in aud))
    governor=dict(case=case,mode=mode,phase_us=phase,periods="|".join(str(r["period"]) for r in aud),
                  max_wait="|".join("" if r["max_wait"] is None else repr(r["max_wait"]) for r in aud),
                  cores="".join("-" if r["dominant"] is None else str(r["dominant"]) for r in aud),
                  signals="".join(r["signal"] for r in aud))
    return summary,proof,mask,governor if live else None,phase_summaries(case,phase,aud),responses


def receipts():
    rows=[]
    for f in sorted((DIR/"runs").glob("*/*/receipt.json")):
        r=json.loads(f.read_text())
        row={k:r[k] for k in ("case","mode","phase_us","slices","attempt","started","ended","exit_code","pid")}
        row["run"]=str(f.parent.relative_to(DIR))
        row["accepted"]=int(r["exit_code"]==0 and (f.parent/"run.json").is_file())
        for name in ("stats.txt","simulation.log","run.json","config.ini","command.txt","switches.tsv","system_used.py"):
            p=f.parent/name
            if not p.exists() and name=="system_used.py" and r["case"] in {x[0] for x in plan("probes")}:
                p=DIR/"system_before_zero_sample.py"
            if name=="system_used.py":
                row["config_snapshot"]=str(p.relative_to(DIR)) if p.is_file() else ""
            row[f"{name}_bytes"]=p.stat().st_size if p.is_file() else ""
            row[f"{name}_sha256"]=digest(p) if p.is_file() else ""
        rows.append(row)
    completed=[r for r in rows if r["accepted"]]
    table(DIR/"run_receipts.csv",completed)
    compact_csv("main_receipts.csv",[r for r in completed if r["case"].startswith(("p100-","p500-","p5000-"))],10)
    compact_csv("calibration_receipt.csv",[r for r in completed if r["case"]=="calibration"],1)
    compact_csv("probe_receipts.csv",[r for r in completed if r["case"] in ("regression","probe-cpu","probe-mixed")],3)
    compact_csv("failed_receipts.csv",[r for r in rows if not r["accepted"]],11)
    return rows

def deliver(accepted):
    summaries=[]; proofs=[]; masks=[]; governors=[]; phases=[]; transitions=[]
    for summary,proof,mask,governor,phase,response in accepted:
        summaries.append(summary)
        proofs.append(proof)
        masks.append(mask)
        phases.extend(phase)
        transitions.extend(response)
        if governor:
            governors.append(governor)
    compact_csv("summary.csv",summaries,12)
    compact_csv("conservation.csv",proofs,10)
    compact_csv("low_masks.csv",masks,21)
    compact_csv("governor_tracks.csv",governors,1)
    table(DIR/"phase_stats.csv",phases)
    for name in ("dram_windows.csv","dma_layout.csv"):
        all_rows=[]
        for r in summaries:
            with (DIR/r["run"]/name).open() as src:
                all_rows.extend(csv.DictReader(src))
        table(DIR/name,all_rows)
    table(DIR/"phase_response.csv",transitions)
    switch_groups=[]
    for r in summaries:
        p=DIR/r["run"]
        with (p/"switch_audit.csv").open() as src:
            records=list(csv.DictReader(src))
        switch_groups.append({k:r[k] for k in ("case","mode","phase_us","run","max_switch_error_ps","max_switch_skew_ps",
                                              "max_switch_delta_vs_baseline_ps")} | dict(
            transitions=len(records),first_target=records[0]["target_tick"],first_cpu1=records[0]["cpu1_tick"],
            first_cpu3=records[0]["cpu3_tick"],last_target=records[-1]["target_tick"],
            last_cpu1=records[-1]["cpu1_tick"],last_cpu3=records[-1]["cpu3_tick"]))
    compact_csv("switch_groups.csv",switch_groups,24)
    table(DIR/"quality_audit.csv",[dict(case=r["case"],mode=r["mode"],roi_slices=r["segments"],exact_ipc=1,
                                      same_phase_baseline=1,miss_delta_exact=1,conservation_checked=1,
                                      video_raster_checked=1,control_checked=1) for r in summaries])
    signatures=[]
    for p in sorted([*DIR.glob("*.csv"),*(DIR/"terminal").glob("*.csv")]):
        if p.name=="csv_fingerprints.csv":
            continue
        with p.open(newline="",encoding="utf-8-sig") as src:
            records=list(csv.reader(src))
        out=io.StringIO(newline="")
        csv.writer(out,lineterminator="\n").writerows(records)
        check(len({len(r) for r in records})==1,p)
        signatures.append(dict(file=str(p.relative_to(DIR)),rows=len(records)-1,columns=len(records[0]),
                               sha256=sha256(out.getvalue().encode()).hexdigest()))
    table(DIR/"csv_fingerprints.csv",signatures)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--jobs",type=int,default=4)
    parser.add_argument("--preflight",action="store_true")
    parser.add_argument("--case",action="append")
    args=parser.parse_args()
    if args.preflight:
        probe_audit()
        regression()
        compact_csv("calibration.csv",calibration(),4)
        values=points(latest("calibration"))
        records=[{name:row.get(value,0) for name,value in CPU.items()} | {"state":"compute" if i<50 else "stream"}
                 for i,row in enumerate(integer_deltas([{k:v for k,v in d.items() if k not in GAPS} for d in values]))]
        phases=phase_summaries("calibration",5000,records)
        full={r["cpu"]:r["mean_wait_ps"] for r in calibration()}
        for r in phases:
            r["mean_over_full_calibration"]=float(r["mean_wait_ps"])/full[r["cpu"]] if r["misses"] else ""
        compact_csv("calibration_phase.csv",phases,8)
        print("Regression and independent calibration both verified",flush=True)
        return
    choose=[entry for entry in plan("main") if not args.case or entry[0] in args.case]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        results=list(pool.map(audit_case,choose))
    if not args.case:
        probe_audit()
        regression()
        compact_csv("calibration.csv",calibration(),4)
        values=points(latest("calibration"))
        records=[{name:row.get(value,0) for name,value in CPU.items()} | {"state":"compute" if i<50 else "stream"}
                 for i,row in enumerate(integer_deltas([{k:v for k,v in d.items() if k not in GAPS} for d in values]))]
        phases=phase_summaries("calibration",5000,records)
        full={r["cpu"]:r["mean_wait_ps"] for r in calibration()}
        for r in phases:
            r["mean_over_full_calibration"]=float(r["mean_wait_ps"])/full[r["cpu"]] if r["misses"] else ""
        compact_csv("calibration_phase.csv",phases,8)
        receipts()
        deliver(results)

if __name__=="__main__":
    main()
