
"""Independently audit frozen feedback, CPU denominators, four DMA sources and DRAM."""
from collections import defaultdict
from configparser import ConfigParser
from itertools import pairwise
import csv
import json
import shlex
import sys
from prepare import DIR, PROJECT, V41, T, EPOCH_PS, STEP, archived, read_csv, write_csv
from run import command, official, plan
from audit_core import (ACTIVITY,CORES,CPU,GAPS,GLOBAL,classify,exact_low,info,markers,points,ratio,recorder,snapshots)

from memctrl_evidence_analyze import actual_stats, pending_bound, queue_samples, requestors
import media_order_cross_metrics as order
from phase_reversal_stage1_metrics import transport_slices
from media_qos_metrics import miss_rows
from scale_metrics import REGION, SNAP

order.blocks=points

def config(run):
    result=ConfigParser(interpolation=None)
    result.read(run/"config.ini")
    return result

def applied_periods(entry, raw, reference, data, mean_wait):
    samples=recorder(raw,CPU.values())
    bases=recorder(reference,CPU.values())
    live=entry.mode in ("c1","c2","c3p4","c3p8")
    cap=68 if entry.hz==75 else 56
    current=int(entry.mode[5:]) if entry.mode.startswith("fixed") else 24
    confirm=1 if entry.mode=="c1" else 2
    severe_step=int(entry.mode[-1]) if entry.mode.startswith("c3") else 0
    assert data["feedback_sample_us"]==data["snapshot_us"]==100
    assert len(data["feedback"])==len(samples) if live else not data["feedback"]
    assert data["budget_period"]==current,(entry,current)
    assert (data["feedback_severe_threshold"],data["feedback_severe_step"],data["feedback_severe_min_misses"])==(
        (T,severe_step,0) if severe_step else (None,None,0)),entry
    if live:
        assert data["feedback_confirmation"]==confirm and data["calibration_wait_ps"]==mean_wait,entry
    streak=0
    rows=[]
    for number,(a,b) in enumerate(zip(samples,bases,strict=True),1):
        n=[a[CPU[f"{c}_misses"]] for c in CORES]
        wait=[a[CPU[f"{c}_wait_ticks"]] for c in CORES]
        waits=[w/count/cal if count else None for w,count,cal in zip(wait,n,mean_wait,strict=True)]
        available=[(v,-i) for i,v in enumerate(waits) if v is not None]
        high,neg=max(available) if available else (None,None)
        dominant=-neg if neg is not None else None
        level=("M" if high is None else "D" if high<1.05 else "H" if high<=1.12 else "U" if high<=T else "S")
        streak=streak+1 if level in "US" else 0
        ordinary=4 if streak>=confirm else -4 if level=="D" else 0
        asked=(severe_step if severe_step and level=="S" else ordinary) if live else 0
        following=max(8,min(cap,current+asked)) if live else current
        end=EPOCH_PS+number*STEP
        if live:
            expected=dict(tick=end,period_cycles=current,core_wait_ratios=waits,next_period_cycles=following)
            assert expected==data["feedback"][number-1],(entry.case,number,expected,data["feedback"][number-1])
        mask=sum(1<<i for i,c in enumerate(CORES) if exact_low(a,b,c))
        assert all(a[CPU[f"{c}_cycles"]]==b[CPU[f"{c}_cycles"]]==100000 and
                   a[CPU[f"{c}_inst"]]>0 and b[CPU[f"{c}_inst"]]>0 for c in CORES),(entry,number)
        rows.append(dict(slice=number,begin_tick=end-STEP,end_tick=end,period=current,next_period=following,
            max_wait=high,dominant=dominant,dominant_misses=n[dominant] if dominant is not None else None,
            missing_cores=n.count(0),signal="U" if level=="S" else level,level=level,streak=streak,
            asked=asked,ordinary_asked=ordinary,boost=int(bool(live and severe_step and level=="S")),
            clamped=int(following!=current+asked),low_mask=format(mask,"x"),
            applied_delta=following-current if number<len(samples) else 0,
            **{k:a[v] for k,v in CPU.items()},**{f"base_{k}":b[v] for k,v in CPU.items()},
            **{f"{c}_ratio":ratio(a,b,c) for c in CORES}, **{f"{c}_wait_ratio":v for c,v in zip(CORES,waits,strict=True)}))
        current=following
    return rows

def availability(data, periods):
    initial=periods[0]*1000
    next_due=data["dma_launch_tick"]+((data["roi_start"]-data["dma_launch_tick"])//initial+1)*initial
    for i,p in enumerate(periods,1):
        end=data["roi_start"]+i*STEP
        slots=max(0,(end-next_due)//(p*1000)+1)
        start_due=next_due
        next_due+=slots*p*1000
        yield dict(slice=i,period_cycles=p,expected_slots=slots,first_due=start_due,next_due=next_due)

def max_run(rows,key):
    longest=length=0
    for r in rows:
        length=length+1 if key(r) else 0
        longest=max(longest,length)
    return longest

def preconditions(e,run,base,meta,base_meta,configuration):
    pure=e.mode=="cpu-only"
    assert meta["cause"]=="simulate() limit reached" and meta["roi_slices"]==400
    assert meta["roi_start"]==EPOCH_PS and meta["roi_end"]-meta["roi_start"]==40_000_000_000
    assert meta["cpu_count"]==4 and meta["npu_count"]==2 and meta["memory_channels"]==1
    assert meta["mode"]==("cpu-only" if pure else "performance") and meta["dma_policy"]=="rt"
    assert meta["dynamic_phase_us"]==500 and meta["blind_first_cpu3_us"]==(50 if e.layout=="S" else 300)
    assert order.same_cpu_pair(meta,base_meta)
    assert meta["roi_end"]==base_meta["roi_end"]
    assert meta["dynamic_phase_us"]==base_meta["dynamic_phase_us"] and meta["blind_first_cpu3_us"]==base_meta["blind_first_cpu3_us"]
    receipt=json.loads((run/"receipt.json").read_text())
    argv=shlex.split((run/"command.txt").read_text())
    assert argv==receipt["argv"]==command(e,receipt["local"]) and receipt["exit_code"]==0,e.case
    expected=config(archived(V41,"p500-c2"))
    for sec in ("system.clk_domain","system.membus","system.l2cache","system.mem_ctrl","system.mem_ctrl.dram",
                *(f"system.{c}.dcache" for c in CORES),*(f"system.{c}.icache" for c in CORES)):
        assert dict(configuration[sec])==dict(expected[sec]),(e.case,sec)
    b=configuration["system.dma_budget"]
    assert b.getboolean("real_time") and b.getint("period_cycles")==meta["budget_period"],e.case
    assert not b.getboolean("dynamic") and b.getint("media_guard_tail",fallback=0)==0,e.case
    for i in range(2):
        npu,media=configuration[f"system.npu{i}"],configuration[f"system.stream{i}"]
        assert [npu.getint(k) for k in ("compute_cycles","max_in_flight","output_ring_tiles")]==[256,8,64]
        assert [media.getint(k) for k in ("fps","phase","prefill","buffer_lines","width","height","pixel_bytes")]==[
            e.hz,0,50_000_000,3,1920,1080,3],(e.case,i)
    regions=REGION.findall((run/"simulation.log").read_text())
    assert regions==REGION.findall((base/"simulation.log").read_text()) and len(regions)==4
    layout=[]
    previous=0
    assert len({r[3] for r in regions})==4
    for address,size,src,requestor in sorted(regions,key=lambda r:int(r[0])):
        start,capacity=int(address),int(size)
        assert previous<=start and capacity>0
        previous=start+capacity
        layout.append(dict(case=e.case,source=src,requestor=requestor,base=start,bytes=capacity,end_exclusive=previous))
    for i in range(4):
        proc=configuration[f"system.cpu{i}.workload"]
        assert proc.getint("pid")==100+i and (configuration[f"system.cpu{i}"]["type"]=="BaseO3CPU" and configuration[f"system.cpu{i}.isa"]["type"]=="RiscvISA")
        assert proc["cmd"].split()==([meta["binaries"][i],str(i)] if i in (1,3) else [meta["binaries"][i]])
    write_csv(run/"dma_layout.csv",layout)

def audit(entry):
    run=official(entry.case,entry.kind)
    base_case=f"v-{entry.seed}-{entry.layout}-h{entry.hz}-cpu-only"
    base=official(base_case,"baseline")
    meta,base_meta=info(run),info(base)
    pure=entry.mode=="cpu-only"
    live=entry.mode in ("c1","c2","c3p4","c3p8")
    cfg=config(run)
    preconditions(entry,run,base,meta,base_meta,cfg)
    raw,ref=points(run),points(base)
    mean_wait=[float(r["mean_wait_ps"]) for r in read_csv(DIR/"calibration.csv") if r["seed"]==entry.seed]
    assert len(mean_wait)==4
    samples=applied_periods(entry,raw,ref,meta,mean_wait)
    schedule=list(availability(meta,[r["period"] for r in samples]))
    clock, clocks=markers(run,entry.layout,40_000_000_000)
    base_clock,_=markers(base,entry.layout,40_000_000_000)
    sw=[]
    for c in (1,3):
        for real,other in zip(clock[c],base_clock[c],strict=True):
            assert (real["target_ps"],real["state"])==(other["target_ps"],other["state"]),entry.case
            sw.append(dict(**real,baseline_actual_ps=other["actual_ps"],delta_vs_base_ps=real["actual_ps"]-other["actual_ps"]))
    write_csv(run/"switch_audit.csv",sw)
    if pure:
        assert not any(raw[-1].get(k,0) for k in ACTIVITY) and all(x is None for x in meta["npu_start_ticks"])
        proof=dict(case=entry.case,slots=0,grants=0,idle=0)
    else:
        periods=[r["period"] for r in samples]
        _,proof,transport=order.point_metrics(dict(case=entry.case,fps=entry.hz,policy="rt",track=entry.mode),
                                               run,meta|dict(replay_periods=periods),schedule,400,base)
        transport_slices(transport,proof,run)
        for r,t in zip(samples,transport,strict=True):
            r.update({k:v for k,v in t.items() if k=="idle" or k.endswith(("_retain_end","_inflight_end"))})
        for name in GAPS:
            g=[r[name] for r in raw]
            assert all(0<=a<=b for a,b in pairwise(g)) and g[-1]<=40_000_000_000
    deltas=recorder(raw,[k for k in raw[-1] if k not in GAPS])
    traffic=[]
    for r,delta,s in zip(samples,deltas,schedule,strict=True):
        r.update(classify(clock,r["begin_tick"],r["end_tick"]))
        r.update({k.removeprefix("system."):delta.get(k,0) for k in ACTIVITY})
        r.update(first_due_ps=s["first_due"] if not pure else "",next_due_ps=s["next_due"] if not pure else "",
                 expected_slots=s["expected_slots"] if not pure else 0)
        r.update(actual_stats(delta,64))
        callers=requestors(delta)
        for k in ("rd_accepted_bursts","wr_accepted_bursts","rd_latency_ticks"):
            assert sum(x[k] for x in callers.values())==r[k],(entry.case,r["slice"],k)
        for short,direction in (("rd","read"),("wr","write")):
            assert sum(x[f"{short}_payload_bytes"] for x in callers.values())<=r[f"{direction}_bytes"]
            number,depth=queue_samples(delta,short+"QLenPdf")
            eliminated=r["rd_forwarded"] if short=="rd" else r["wr_merged"]
            assert number==r[f"{short}_accepted_bursts"]-eliminated,(entry.case,r["slice"],short)
            r.update({f"{short}_queue_samples":number,f"{short}_queue_depth_sum":depth})
        traffic.extend(dict(slice=r["slice"],requestor=k,**d) for k,d in sorted(callers.items()) if any(d.values()))
    if not pure:
        for i in range(2):
            first,last=(dict(zip(SNAP,meta[f"stream_{k}"][i],strict=True)) for k in ("start","end"))
            epoch=last["epoch"]
            asof=lambda tick:max(0,(tick-epoch)*entry.hz*1080//10**12)
            prior=asof(meta["roi_start"])
            for r in samples:
                current=asof(r["end_tick"])
                assert r[f"stream{i}.rasterLines"]==current-prior,(entry,r["slice"],i)
                prior=current
            for key,stat in (("raster","rasterLines"),("delivered","deliveredLines"),
                             ("overflow","overflowLines"),("underflow","underflowLines")):
                assert last[key]-first[key]==raw[-1].get(f"system.stream{i}.{stat}",0),(entry,i,stat)
        losses=miss_rows(run,entry.case,cfg,meta,samples,[r["period"] for r in samples])
        write_csv(run/"media_losses.csv",losses,list(losses[0]) if losses else ["case","source","raster_tick"])
    write_csv(run/"segments_100us.csv",samples)
    write_csv(run/"snapshots_100us.csv",[dict(end_tick=EPOCH_PS+(i+1)*STEP,**r) for i,r in enumerate(raw)])
    write_csv(run/"requestors_100us.csv",traffic)
    write_csv(run/"conservation.csv",[proof])
    queues={}
    for direction in ("rd","wr"):
        field="read_buffer_size" if direction=="rd" else "write_buffer_size"
        queues.update(pending_bound(samples,direction,cfg["system.mem_ctrl.dram"].getint(field)))
    dram=[]
    for state in ("all","compute","stream","staggered","mixed"):
        rows=[r for r in samples if state=="all" or r["state"]==state]
        if rows:
            totals={k:sum(r[k] for r in rows) for k in (*GLOBAL,"rd_den","rd_queue_samples","wr_queue_samples",
                                                        "rd_queue_depth_sum","wr_queue_depth_sum")}
            dram.append(dict(case=entry.case,state=state,slices=len(rows),**totals,
                             read_MBps=totals["read_bytes"]/(100*len(rows)),write_MBps=totals["write_bytes"]/(100*len(rows)),
                             rd_mean_queue_ns=(totals["rd_queue_ticks"]/totals["rd_den"]/1000) if totals["rd_den"] else "",
                             **(queues if state=="all" else {})))
    write_csv(run/"dram_windows.csv",dram)

    responses=[]
    actions=[(r["end_tick"],r["applied_delta"]) for r in samples if r["applied_delta"]]
    if live:
        for cpu, sequence in sorted(clock.items()):
            for i,a in enumerate(sequence):
                start=a["actual_ps"]
                end=sequence[i+1]["actual_ps"] if i+1<len(sequence) else meta["roi_end"]
                sign=1 if a["state"]=="stream" else -1
                possible=[(t,d) for t,d in actions if start<=t<=end and sign*d>0]
                response=possible[0][0] if possible else None
                nominal_end=sequence[i+1]["target_ps"] if i+1<len(sequence) else meta["roi_end"]
                responses.append(dict(**a,actual_end_ps=end,nominal_end_ps=nominal_end,first_same_direction_ps=response,
                                      timely_actual=int(response is not None and response<end),
                                      timely_nominal=int(response is not None and response<nominal_end),
                                      at_next_target=int(response==nominal_end)))
        write_csv(run/"phase_response.csv",responses)

    edges=list(zip(clock[1],clock[3],strict=True))
    limits=raw[-1]
    result=dict(case=entry.case,mode=entry.mode,phase_us=500,run=run.relative_to(DIR).as_posix(),
        base_case=base_case,base_run=base.relative_to(DIR).as_posix(),calibration=f"cal-{entry.seed}",
        roi_start_ps=meta["roi_start"],roi_end_ps=meta["roi_end"],segments=len(samples),
        **{k:limits[v] for k,v in CPU.items() if k.endswith(("_inst","_cycles"))},
        **{f"base_{k}":ref[-1][v] for k,v in CPU.items() if k.endswith(("_inst","_cycles"))},
        **{f"{c}_ratio":ratio(limits,ref[-1],c) for c in CORES},
        worst_short=min(r[f"{c}_ratio"] for r in samples for c in CORES),
        low_slices=sum(r["low_mask"]!="0" for r in samples),
        low_core_slices=sum(int(r["low_mask"],16).bit_count() for r in samples),
        longest_low_slices=max_run(samples,lambda r:r["low_mask"]!="0"),
        npu0_tiles=limits.get("system.npu0.completedTiles",0),npu1_tiles=limits.get("system.npu1.completedTiles",0),
        max_gap0_us="" if pure else limits[GAPS[0]]/1e6,max_gap1_us="" if pure else limits[GAPS[1]]/1e6,
        isp_loss=limits.get("system.stream0.overflowLines",0),display_loss=limits.get("system.stream1.underflowLines",0),
        isp_due=limits.get("system.stream0.rasterLines",0),display_due=limits.get("system.stream1.rasterLines",0),
        isp_delivered=limits.get("system.stream0.deliveredLines",0),display_delivered=limits.get("system.stream1.deliveredLines",0),
        slots=proof["slots"],grants=proof["grants"],up=sum(d>0 for _,d in actions),down=sum(d<0 for _,d in actions),
        flips=sum(a[1]*b[1]<0 for a,b in pairwise(actions)),missing_samples=sum(r["max_wait"] is None for r in samples),
        no_desired_phases=sum(not r["timely_nominal"] for r in responses) if live else "",
        first_effective_us=(actions[0][0]-meta["roi_start"])/1e6 if actions else "",
        cpu_pass=int(not any(exact_low(limits,ref[-1],c) for c in CORES)),max_switch_error_ps=max(r["error_ps"] for r in sw),
        max_switch_skew_ps=max(abs(a["actual_ps"]-b["actual_ps"]) for a,b in edges),
        max_switch_delta_vs_baseline_ps=max(abs(r["delta_vs_base_ps"]) for r in sw),
        seed=entry.seed,layout=entry.layout,hz=entry.hz)
    result["quality_pass"]="" if pure else int(result["cpu_pass"] and not (result["isp_loss"] or result["display_loss"]))
    mask=dict(case=entry.case,mode=entry.mode,phase_us=500,low_mask="".join(r["low_mask"] for r in samples),
              seed=entry.seed,layout=entry.layout,hz=entry.hz)
    track={}
    if live:
        track=dict(case=entry.case,period_code="".join(format((r["period"]-8)//4,"x") for r in samples),
                   levels="".join(r["level"] for r in samples),
                   cores="".join("-" if r["dominant"] is None else str(r["dominant"]) for r in samples))
        assert all(len(track[k])==400 for k in ("period_code","levels","cores"))
    clock_row=dict(case=entry.case,cpu1_marks=clocks[0]["markers"],cpu3_marks=clocks[1]["markers"],
        cpu1_first_compute_ps=clocks[0]["first_compute_ps"],cpu3_first_compute_ps=clocks[1]["first_compute_ps"],
        cpu1_first_stream_ps=clocks[0]["first_stream_ps"],cpu3_first_stream_ps=clocks[1]["first_stream_ps"],
        cpu1_actual_compute_ps=clocks[0]["actual_compute_ps"],cpu3_actual_compute_ps=clocks[1]["actual_compute_ps"],
        cpu1_actual_stream_ps=clocks[0]["actual_stream_ps"],cpu3_actual_stream_ps=clocks[1]["actual_stream_ps"],
        max_error_ps=result["max_switch_error_ps"],raw_max_skew_ps=result["max_switch_skew_ps"],
        max_residual_skew_ps=max(abs((a["actual_ps"]-b["actual_ps"])-(a["target_ps"]-b["target_ps"])) for a,b in edges),
        mixed_slices=sum(r["state"]=="mixed" for r in samples),staggered_slices=sum(r["state"]=="staggered" for r in samples))
    quality=dict(case=entry.case,seed=entry.seed,layout=entry.layout,hz=entry.hz,base_case=base_case,segments=400,
                 cpu_integer_verified=1,feedback_verified=1,activation_and_layout_ok=1,media_clock_verified=1,
                 transport_verified=1,source_dram_verified=1,slots=proof["slots"],grants=proof["grants"],
                 short_goal=int(result["low_slices"]<=40),joint_pass=result["quality_pass"],
                 severe_eligible=sum(r["boost"] for r in samples[:-1]),
                 severe_applied=sum(r["boost"] and r["applied_delta"]>0 for r in samples[:-1]),
                 clipped=sum(r["clamped"] for r in samples[:-1]))
    export=dict(summary=result,mask=mask,track=track,clock=clock_row,quality=quality,proof=proof,dram=dram)
    out=run/"audit.json"
    temp=run/"audit.tmp"
    temp.write_text(json.dumps(export,indent=2)+"\n")
    temp.replace(out)
    return export
