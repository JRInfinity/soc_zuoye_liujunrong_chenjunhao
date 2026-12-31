
"""Read stable gem5 integer snapshots and independently check absolute workload clocks."""
from collections import defaultdict
from functools import lru_cache
from mmap import ACCESS_READ, mmap
from pathlib import Path
import csv
import json
import re
import sys
from prepare import DIR, PROJECT, EPOCH_PS, STEP, digest, write_csv

sys.path.insert(0,str(PROJECT))
from memctrl_evidence_scan import ACTIVITY, CORES, CPU, GLOBAL, SCAN
from memctrl_evidence_analyze import integer_deltas
from media_order_cross_metrics import MATCH, snapshots
from media_feedback_cap_metrics import GAPS

OPTIONAL = re.compile(rb"(?m)^(simTicks|" + b"|".join(re.escape(k.encode()) for k in GAPS) +
                      rb")[ \t]+(\d+)(?=[ \t\r\n])")

def info(run):
    return json.loads((run/"run.json").read_text())

@lru_cache(maxsize=8)
def points(run):
    expected=info(run)["roi_slices"]
    records={}
    with (run/"stats.txt").open("rb") as f,mmap(f.fileno(),0,access=ACCESS_READ) as data:
        for pattern in (SCAN,MATCH,OPTIONAL):
            stamp=None
            for item in pattern.finditer(data):
                key,number=(v for v in item.groups() if v is not None)
                key=key.decode()
                number=int(number)
                if key=="simTicks":
                    stamp=number
                    row=records.setdefault(stamp,{})
                assert stamp is not None and (key not in row or row[key]==number),(run,stamp,key)
                row[key]=number
    assert sorted(records)==list(range(STEP,(expected+1)*STEP,STEP)),run
    keys=set().union(*(set(r) for r in records.values()))
    assert set(GLOBAL.values()) <= keys,run
    return [{key:row.get(key,0) for key in sorted(keys)} for _,row in sorted(records.items())]

def markers(run, layout, window_ps):
    meta=info(run)
    begin,end=meta["roi_start"],meta["roi_end"]
    assert (begin,end,meta["dma_launch_tick"])==(EPOCH_PS,EPOCH_PS+window_ps,EPOCH_PS-50_000_000)
    with (run/"switches.tsv").open() as f:
        raw=list(csv.DictReader(f,delimiter="\t"))
    by_core=defaultdict(list)
    for r in raw:
        cpu,i,target,actual,error=(int(r[k]) for k in ("cpu","phase_index","target_tick","actual_tick","error_ps"))
        assert cpu in (1,3) and i==len(by_core[cpu]),(run,r)
        assert begin<=target<=actual<=end and error==actual-target and r["state"]==("stream" if i%2 else "compute"),(run,r)
        first_us=5000 if layout=="calibration" else 300 if layout=="A" and cpu==3 else 50
        interval_us=5000 if layout=="calibration" else 500
        expected=begin+((first_us+(i-1)*interval_us)*1_000_000 if i else 0)
        assert expected==target and error<min(first_us,interval_us)*1_000_000,(run,r)
        by_core[cpu].append(dict(cpu=cpu,phase_index=i,state=r["state"],target_ps=target,actual_ps=actual,error_ps=error))
    details=[]
    for cpu in (1,3):
        got=by_core[cpu]
        first_us=5000 if layout=="calibration" else 300 if layout=="A" and cpu==3 else 50
        step_us=5000 if layout=="calibration" else 500
        before_end=[r for r in got if r["target_ps"]<end]
        expected=[begin,*range(begin+first_us*1_000_000,end,step_us*1_000_000)]
        assert [r["target_ps"] for r in before_end]==expected,(run,cpu,len(got),len(expected))
        if window_ps==40_000_000_000:
            assert len(got)==81 and len(before_end)==81,(run,cpu,len(got))
        wall=dict(compute=0,stream=0)
        real=dict(compute=0,stream=0)
        for j,row in enumerate(before_end):
            next_item=before_end[j+1] if j+1<len(before_end) else None
            nom_end=next_item["target_ps"] if next_item else end
            real_end=next_item["actual_ps"] if next_item else end
            wall[row["state"]]+=nom_end-row["target_ps"]
            real[row["state"]]+=real_end-row["actual_ps"]
        if layout=="calibration" or window_ps==40_000_000_000:
            assert wall["compute"]==wall["stream"]==window_ps//2,(run,cpu,wall)
        details.append(dict(cpu=cpu,markers=len(before_end),first_compute_ps=got[0]["actual_ps"],
                            first_stream_ps=got[1]["actual_ps"] if len(got)>1 else "",
                            max_error_ps=max(r["error_ps"] for r in before_end),
                            nominal_compute_ps=wall["compute"],nominal_stream_ps=wall["stream"],
                            actual_compute_ps=real["compute"],actual_stream_ps=real["stream"],
                            entry_wait_ps=got[0]["actual_ps"]-begin))
    return by_core,details

def classify(clock, begin, end):
    result={}
    for cpu in (1,3):
        relevant=[r for r in clock[cpu] if r["actual_ps"]<end]
        previous=[r for r in relevant if r["actual_ps"]<=begin]
        interior=[r for r in relevant if begin<r["actual_ps"]<end]
        timeline=[(begin,previous[-1]["state"] if previous else "await")]
        timeline.extend((r["actual_ps"],r["state"]) for r in interior)
        durations={k:0 for k in ("await","stream","compute")}
        for j,(tick,state) in enumerate(timeline):
            next_tick=timeline[j+1][0] if j+1<len(timeline) else end
            durations[state]+=next_tick-tick
        assert sum(durations.values())==end-begin
        label="mixed" if len(timeline)>1 else timeline[0][1]
        result.update({f"cpu{cpu}_state":label,f"cpu{cpu}_interior":len(interior),
                       **{f"cpu{cpu}_{k}_ps":v for k,v in durations.items()}})
    a,b=(result[f"cpu{i}_state"] for i in (1,3))
    result["state"]="mixed" if "mixed" in (a,b) else a if a==b else "staggered"
    return result

def exact_low(a,b,core):
    inst,cycles=(CPU[f"{core}_{k}"] for k in ("inst","cycles"))
    return 10*a[inst]*b[cycles]<9*b[inst]*a[cycles]

def ratio(a,b,core):
    inst,cycles=(CPU[f"{core}_{k}"] for k in ("inst","cycles"))
    return (a[inst]/a[cycles])/(b[inst]/b[cycles])

def recorder(values, keys):
    return list(integer_deltas([{k:v.get(k,0) for k in keys} for v in values]))
