"""Actual half-open samples and full 4.3B binary regression."""
import argparse
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from audit_cases import START, marks, read_early, audit
from native_support import US, csv_rows, drain, get_snapshots, residual, table, verify_interval
from runner_support import frozen, official, arguments, BATCH
from schedule import ARM,G,HOLD,extra,plan

@lru_cache(maxsize=8)
def series(run):
    coarse=get_snapshots(run)
    schema=json.loads((run/"probe_schema.json").read_text())
    return coarse,read_early(run,schema,coarse[0]),marks(run),schema

def at(data,t):
    return data[1][START+t*US]

def prefix(case,run):
    a_case=next(c for c in plan() if c.layout==case.layout and c.kind=="A")
    a=official(a_case)
    assert a and (a/"audit.json").is_file()
    a0,a1,am,schema=series(a)
    b0,b1,bm,new_schema=series(run)
    assert schema==new_schema and a1.keys()==b1.keys()
    absolute=START+case.onset_us*US
    keys=set(b1[absolute])-{"edge","after"}
    ticks=[tick for tick in b1 if tick<=absolute]
    hash_=sha256()
    mismatches=[]
    for tick in ticks:
        l,r=a1[tick],b1[tick]
        diffs=sorted(k for k in keys if l[k]!=r[k])
        if diffs:
            mismatches.append((tick,diffs))
        hash_.update(repr({k:r[k] for k in sorted(keys)}).encode("ascii"))
    if mismatches:
        (run/"prefix_mismatch.json").write_text(json.dumps(mismatches,indent=2)+"\n")
    assert not mismatches,(case.name,mismatches[:2])
    n=sum(p["tick"]<absolute for p in b0)
    assert a0[:n]==b0[:n]
    assert [m for m in am if m["actual_tick"]<absolute]==[m for m in bm if m["actual_tick"]<absolute]
    assert (run/"mapping.json").read_bytes()==(a/"mapping.json").read_bytes()
    launch=json.loads((run/"launch.json").read_text())
    assert launch["argv"]==arguments(case,Path(launch["cwd"]))
    mask,borrow=ARM[case.arm]
    pre,steady,end=(b1[absolute+off*US] for off in (0,G,HOLD))
    assert pre["after"]==[mask,int(borrow)] and end["after"]==[0,0]
    assert all(b1[absolute+off*US]["hard"] for off in (-100,0,G,HOLD,210))
    if not a1[absolute]["hard"]:
        raise AssertionError("Missing baseline bank sample")
    delta=verify_interval(pre,end)
    blocked=delta["blocked0"]+delta["blocked1"]
    replaced=delta["borrowed0"]+delta["borrowed1"]
    assert blocked==replaced+delta["gate_idle"] and not replaced
    points=[p for t,p in b1.items() if absolute<=t<=end["tick"]]
    drains={}
    for i in (0,1):
        if mask&(1<<i):
            assert delta[f"grant{i}"]==0
            d=drain(points,i,True)
            drains.update({f"npu{i}_{k}":v for k,v in d.items()})
        for prefix,shot in (("t",pre),("g",steady),("release",end)):
            drains.update({f"{prefix}_npu{i}_{k}":v for k,v in zip(
                ("inflight","retained","rd_pending","wr_pending","rd_column_left","wr_column_left","rd_tail_left","wr_tail_left"),
                residual(shot,i),strict=True)})
    result=dict(case=case.name,layout=case.layout,t=case.onset_us,arm=case.arm,a_case=a_case.name,
        a_run=a.relative_to(BATCH).as_posix(),prefix_shots=len(ticks),prefix_hard=sum(b1[t]["hard"] for t in ticks),
        prefix_coarse=n,diff_a=len(mismatches),prefix_match=1,prefix_sha256=hash_.hexdigest(),
        onset_slot_offset_ps=pre["gate"]["next_slot"]-absolute,release_slot_offset_ps=end["gate"]["next_slot"]-end["tick"],
        slots=delta["slots"],blocked=blocked,replaced=replaced,forced_idle=delta["gate_idle"],
        natural_idle=delta["natural_idle"],n0=delta["grant0"],n1=delta["grant1"],
        residual=int(any(mask&(1<<i) and any(residual(steady,i)) for i in (0,1))),**drains)
    table(run/"prefix_audit.csv",[result])
    return result

def regression():
    original=frozen("D-A")
    a0,a1,am,schema=series(original)
    results=[]
    for c in extra()[:2]:
        run=official(c)
        assert run,c.name
        n=audit(c)
        b0,b1,bm,new_schema=series(run)
        assert a0==b0 and a1==b1 and am==bm and schema==new_schema,c.name
        for file in ("segments_100us.csv","dram_sources_100us.csv","dram_banks_100us.csv","dram_evictions_100us.csv"):
            data=lambda p:[{k:v for k,v in r.items() if k!="case"} for r in csv_rows(p/file)]
            assert data(run)==data(original),(c.name,file)
        results.append(dict(case=c.name,reference=original.relative_to(BATCH.parent).as_posix(),
            coarse=len(a0),exact=len(a1),segments=n["intervals_checked"],memory=n["native_memory_segments"],result="PASS"))
    table(BATCH/"regression.csv",results)

if __name__=="__main__":
    regression()
