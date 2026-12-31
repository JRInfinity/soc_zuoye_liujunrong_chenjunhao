"""Audit raw counters and actual boundaries of new 4.3C runs."""
from collections import defaultdict
from fractions import Fraction
import gzip
import json
import csv
import re
from pathlib import Path
import os
import tempfile

from plan import BATCH, BINARY, BLIND, CAL_OLD, EPOCH, ONLINE, REGULAR, T, US, arguments, historical
from run import official,digest
from native_support import (CORE, DMA_REGION, SCOPE, before_after_banks, config, core_native, csv_rows,
                            diff, open_raw, parse_stats, result_rows, table, unpack, verify_interval)

NPU_NATIVE={"new":"newRequests","rejected":"rejected","retries":"retries","rd_accepted":"readRequests",
    "wr_accepted":"writeRequests","rd_returned":"readResponses","wr_returned":"writeResponses","complete_lifetime":"completedTiles"}
MEDIA_NATIVE={"new":"newRequests","rejected":"rejected","retries":"retries","raster":"rasterLines",
    "delivered":"deliveredLines","accepted_bytes":"issuedBytes","response_bytes":"responseBytes",
    "overflow":"overflowLines","underflow":"underflowLines"}
STEP=100*US


def json_data(path):
    return json.loads(path.read_text())


def points(run):
    schema=json_data(run/"probe_schema.json")
    with open_raw(run,"probe.jsonl") as f:
        for line in f:
            raw=json.loads(line)
            yield unpack(raw,schema)|{"after_period":raw["after_period"],"trigger":raw.get("trigger")}


def clocks(case,run):
    source=run/"switches.tsv"
    end=EPOCH+case.window_us*US
    details={1:[],3:[]}
    with source.open(newline="") as f:
        for row in csv.DictReader(f,delimiter="\t"):
            cpu,i,target,actual,error=(int(row[k]) for k in ("cpu","phase_index","target_tick","actual_tick","error_ps"))
            assert cpu in (1,3) and i==len(details[cpu]) and target<=actual<=end and error==actual-target
            first=case.phase if case.layout=="sync" else 300 if case.layout=="A" and cpu==3 else 50
            estimate=EPOCH+((first+(i-1)*case.phase)*US if i else 0)
            assert target==estimate and error<min(first,case.phase)*US,(case.name,row)
            assert row["state"]==("compute" if i%2==0 else "stream")
            details[cpu].append((target,actual,row["state"]))
    for cpu,marks in details.items():
        first=case.phase if case.layout=="sync" else 300 if case.layout=="A" and cpu==3 else 50
        expected=[EPOCH,*range(EPOCH+first*US,end,case.phase*US)]
        assert [m[0] for m in marks if m[0]<end]==expected,(case.name,cpu)
    return details


def hardware(case,run,meta):
    assert meta["cause"]=="simulate() limit reached" and meta["roi_slices"]==case.window_us//100
    assert (meta["roi_start"],meta["roi_end"],meta["dma_launch_tick"])==(EPOCH,EPOCH+case.window_us*US,EPOCH-50*US)
    assert meta["clock_period_ticks"]==1000 and meta["ticks_per_second"]==10**12
    assert meta["cpu_count"]==4 and meta["npu_count"]==2 and meta["memory_channels"]==1
    assert meta["stream_types"]==["isp","display"] and meta["dma_policy"]=="rt"
    assert meta["online_mode"]==(case.mode if case.mode in ONLINE else None)
    cmd=json_data(run/"launch.json")["argv"]
    expect=arguments(case,Path(json_data(run/"launch.json")["cwd"]))
    assert cmd==expect and cmd[0]==str(BINARY),(case.name,cmd,expect)
    cfg=config(run/"config.ini")
    cfg_budget=cfg["system.dma_budget"]
    assert cfg_budget["real_time"]=="true" and cfg_budget["dynamic"]=="false"
    assert cfg_budget["period_cycles"]==str(int(case.mode[5:]) if case.mode.startswith("fixed") else 24)
    for i in range(2):
        props=cfg[f"system.npu{i}"]
        assert props["compute_cycles"]=="256" and props["max_in_flight"]=="8"
        assert props["reserved_pages"]=="17" and props["output_ring_tiles"]=="64"
    for i,binary in enumerate(meta["binaries"]):
        assert cfg[f"system.cpu{i}.workload"]["cmd"].split()[0]==binary
    assert meta["npu_start_ticks"]==([None,None] if case.mode=="cpu-only" else [EPOCH-50*US]*2)
    return cfg


def action_feedback(case,coarse,meta):
    fb=meta["feedback"]
    if case.mode not in ("c2","c3p8"):
        assert not fb
        return []
    assert len(fb)==len(coarse)-1==400
    calibrated=meta["calibration_wait_ps"]
    cal=json_data(BATCH/f"cal-{case.seed}.json")
    assert calibrated==[d["wait_ps"]/d["misses"] for d in cal]
    streak=0
    previous=24
    for i,(a,b,f) in enumerate(zip(coarse,coarse[1:],fb)):
        wait=[]
        for j,(x,y) in enumerate(zip(a["cpu"],b["cpu"],strict=True)):
            d=y["native_misses"]-x["native_misses"]
            wait.append((y["native_miss_ticks"]-x["native_miss_ticks"])/d/calibrated[j] if d else None)
        hi=max((r for r in wait if r is not None),default=None)
        streak=streak+1 if hi is not None and hi>1.12 else 0
        if case.mode=="c3p8" and hi is not None and hi>T:
            decision=min(previous+8,68 if case.hz==75 else 56)
        elif streak>=2:
            decision=min(previous+4,68 if case.hz==75 else 56)
        elif hi is not None and hi<1.05:
            decision=max(previous-4,8)
        else:
            decision=previous
        assert (f["tick"],f["period_cycles"],f["core_wait_ratios"],f["next_period_cycles"])==(
                b["tick"],previous,wait,decision),(case.name,i)
        assert b["gate"]["period"]==previous
        previous=decision
    return fb


def slot_intervals(case,points_all,feedback):
    applied={f["tick"]:f["next_period_cycles"] for f in feedback[:-1]}
    max_difference=same_any=0
    tally=defaultdict(int)
    rows=[]
    for a,b in zip(points_all,points_all[1:]):
        d=verify_interval(a,b)
        first=a["gate"]["next_slot"]
        period=applied.get(a["tick"],a["after_period"])*1000
        dt=b["tick"]-a["tick"]
        slots=0 if not first or first>b["tick"] else 1+(b["tick"]-first)//period
        assert dt>0 and (not first or first>a["tick"])
        assert b["gate"]["period"]==period//1000 and b["gate"]["mask"]==a["after"][0]
        assert b["gate"]["next_slot"]==(first+slots*period if first else 0),(case.name,a["tick"],b["tick"],first,slots)
        max_difference=max(max_difference,abs(d["slots"]-slots))
        mask=bool(a["after"][0])
        same=bool(slots and first+(slots-1)*period==b["tick"])
        same_any+=int(same and (a["after"]!=b["after"] or b["after_period"]!=b["gate"]["period"]))
        tally["masked_ps"]+=dt if mask else 0
        tally["slow_ps"]+=dt if period==32000 and case.mode in ONLINE else 0
        tally["masked_slots"]+=slots if mask else 0
        tally["slow_slots"]+=slots if period==32000 and case.mode in ONLINE else 0
        tally["blocked"]+=d["gate_idle"]
        rows.append(dict(case=case.name,begin=a["tick"],end=b["tick"],first_slot=first,
            period_ps=period,mask=int(mask),boundary_slot=int(same),after_period=b["after_period"],
            after_mask=b["after"][0],planned_slots=slots,**d))
    assert max_difference==0,case.name
    return dict(tally,max_slot_difference=max_difference,same_tick_switch_slots=same_any),rows


def verify_dram_and_sources(case,coarse,native,run):
    segments=[]
    filename=run/"dram_sources_100us.csv.gz"
    with gzip.open(filename,"wt",encoding="utf-8",newline="") as f:
        writer=None
        for j,(a,b) in enumerate(zip(coarse,coarse[1:]),1):
            initial=coarse[0]
            k=b["tick"]-EPOCH
            previous=native.get(k-STEP,{})
            snap=native[k]
            src,_,_=before_after_banks(a,b,previous,snap,case.name,j)
            if writer is None:
                writer=csv.DictWriter(f,fieldnames=list(src[0]),lineterminator="\n")
                writer.writeheader()
            writer.writerows(src)
            row=dict(slice=j,begin_tick=a["tick"],end_tick=b["tick"])
            for i in range(4):
                new=b["cpu"][i]
                assert [new[k] for k in ("inst","cycles","native_misses","native_miss_ticks")]==core_native(snap,i)
                assert new["target_ticks"]-initial["cpu"][i]["target_ticks"]==new["native_miss_ticks"]
                core=diff(a["cpu"][i],new,CORE)
                assert core["cycles"]==100_000
                row.update({f"cpu{i}_{k}":v for k,v in core.items()})
            for typ,fields in (("npu",NPU_NATIVE),("stream",MEDIA_NATIVE)):
                for i in range(2):
                    for key,name in fields.items():
                        fld=f"system.{typ}{i}.{name}"
                        v=b[typ][i][key]-initial[typ][i][key]
                        assert v==snap.get(fld,0),(case.name,j,key,v,snap.get(fld,0))
                        row[f"{typ}{i}.{name}"]=b[typ][i][key]-a[typ][i][key]
                    if typ=="stream":
                        epoch=b[typ][i]["epoch"]
                        if not epoch:
                            assert case.mode=="cpu-only" and not b[typ][i]["raster"]
                        else:
                            raster=lambda t:max(0,(t-epoch)*(1080*case.hz)//10**12)
                            assert b[typ][i]["raster"]-a[typ][i]["raster"]==raster(b["tick"])-raster(a["tick"])
            for key in ("slots","grants"):
                orig=snap.get(f"system.dma_budget.{key}",0)
                assert b["gate"][key]==orig and b["gate"][key]>=a["gate"][key]
                row[f"dma_budget.{key}"]=b["gate"][key]-a["gate"][key]
            segments.append(row)
    return segments


def validate(case,force=False):
    run=official(case)
    assert run,case.name
    output=run/"audit.json"
    if output.is_file() and not force:
        return json_data(output)
    meta=json_data(run/"run.json")
    cfg=hardware(case,run,meta)
    markers=clocks(case,run)
    with open_raw(run,"simulation.log") as f:
        log=f.read()
    schema=json_data(run/"probe_schema.json")
    region=sorted((int(addr),int(size),name,int(req)) for addr,size,name,req in DMA_REGION.findall(log))
    assert len(region)==4
    for i,(addr,size,name,req) in enumerate(region):
        assert addr%4096==size%4096==0 and (not i or addr>=region[i-1][0]+region[i-1][1])
        assert schema["requestors"][req]==name.removeprefix("system.")
    table(run/"dma_layout.csv",[dict(case=case.name,address=a,size=b,name=c,requestor=d) for a,b,c,d in region])
    all_points=list(points(run))
    coarse=[p for p in all_points if p["hard"]]
    assert len(all_points)==meta["probe_rows"]
    assert [p["tick"] for p in coarse]==list(range(EPOCH,meta["roi_end"]+1,STEP))
    assert (coarse[0]["gate"]["next_slot"]==0)==(case.mode=="cpu-only")
    fb=action_feedback(case,coarse,meta)
    slot_metrics,slots=slot_intervals(case,all_points,fb)
    old=historical(case) if case.kind=="regression" else None
    old_rows=csv_rows(old/"snapshots_100us.csv") if old else []
    keys=set(old_rows[0])-{"end_tick"} if old else set()
    native=parse_stats(run,keys)
    assert list(native)==list(range(STEP,(case.window_us+100)*US,STEP)),(case.name,len(native))
    segments=verify_dram_and_sources(case,coarse,native,run)
    result=result_rows(case,run,coarse,native,meta,log)
    result.update(slot_metrics,input=case.input,native_keys=len(keys),seed=case.seed,layout=case.layout,hz=case.hz,
                  max_mark_error_ps=max(t1-t0 for cores in markers.values() for t0,t1,_ in cores))
    result.setdefault("masked_ps",0)
    result.setdefault("slow_ps",0)
    result.setdefault("blocked",0)
    result.setdefault("masked_slots",0)
    result.setdefault("slow_slots",0)
    result.update({f"grant{i}":coarse[-1]["gate"][f"grant{i}"]-coarse[0]["gate"][f"grant{i}"] for i in range(2)})
    assert all(result[f"grant{i}"]==result[f"npu{i}_requests"] for i in range(2))
    if old:
        for i,(sample,row) in enumerate(zip(native.values(),old_rows,strict=True),1):
            differences=[(k,int(row[k] or 0),sample.get(k,0)) for k in keys if int(row[k] or 0)!=sample.get(k,0)]
            assert not differences,(case.name,i,differences[:10])
        reference=json_data(old/"run.json")
        for key in ("feedback","stream_start","stream_end","workbegin_ticks","binaries","npu_start_ticks","cause"):
            assert meta[key]==reference[key],(case.name,key)
        assert (run/"switches.tsv").read_bytes()==(old/"switches.tsv").read_bytes()
        old_cfg=config(old/"config.ini")
        for k in SCOPE:
            assert dict(old_cfg[k])==dict(cfg[k]),(case.name,k)
        result["historical_segments"]=400
    table(run/"segments_100us.csv",segments)
    table(run/"slot_intervals.csv",slots)
    output.write_text(json.dumps(result,indent=2)+"\n")
    print(f"{case.name}: {len(coarse)-1} native/DRAM, {len(all_points)} snapshots, exact slots, {len(keys)} old keys",flush=True)
    return result
