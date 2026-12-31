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

from analysis_plan import *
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
            first=case.first3_us if cpu==3 else case.first1_us
            estimate=EPOCH+((first+(i-1)*500)*US if i else 0)
            assert target==estimate and error<min(first,500)*US,(case.name,row)
            assert row["state"]==("compute" if i%2==0 else "stream")
            details[cpu].append((target,actual,row["state"]))
    for cpu,marks in details.items():
        first=case.first3_us if cpu==3 else case.first1_us
        expected=[EPOCH,*range(EPOCH+first*US,end,500*US)]
        assert [m[0] for m in marks if m[0]<end]==expected,(case.name,cpu)
    return details


def cfg_check_cpu0(run,case):
    if case.version<=2:return len(config(run/"config.ini")["system.cpu0.workload"]["cmd"].split())==1
    from schedule import SCENES
    s=config(run/"config.ini")
    assert s["system.cpu0.workload"]["cmd"].split()[-1]==str(SCENES[case.layout][2])
    return True

def hardware(case,run,meta):
    assert meta["cause"]=="simulate() limit reached" and meta["roi_slices"]==case.window_us//100
    assert (meta["roi_start"],meta["roi_end"],meta["dma_launch_tick"])==(EPOCH,EPOCH+case.window_us*US,EPOCH-50*US)
    assert meta["clock_period_ticks"]==1000 and meta["ticks_per_second"]==10**12
    assert meta["cpu_count"]==4 and meta["npu_count"]==2 and meta["memory_channels"]==1
    assert meta["stream_types"]==["isp","display"] and meta["dma_policy"]=="rt"
    assert meta["online_mode"]==(case.mode if case.mode in ONLINE else None)
    cmd=json_data(run/"launch.json")["argv"]
    expect=arguments(case,Path(json_data(run/"launch.json")["cwd"]))
    if case.group=="R":expect[2]=str(PREV/"system_direction.py")
    assert cmd==expect,(case.name,cmd,expect)
    assert cfg_check_cpu0(run,case)
    cfg=config(run/"config.ini")
    cfg_budget=cfg["system.dma_budget"]
    assert cfg_budget["real_time"]=="true" and cfg_budget["dynamic"]=="false"
    assert cfg_budget["period_cycles"]==str(case.period)
    for i in range(2):
        props=cfg[f"system.npu{i}"]
        assert props["compute_cycles"]=="256" and props["max_in_flight"]=="8"
        assert props["reserved_pages"]=="17" and props["output_ring_tiles"]=="64"
    for i,binary in enumerate(meta["binaries"]):
        assert cfg[f"system.cpu{i}.workload"]["cmd"].split()[0]==binary
    assert meta["npu_start_ticks"]==([None,None] if case.mode=="cpu-only" else [EPOCH-50*US]*2)
    return cfg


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


