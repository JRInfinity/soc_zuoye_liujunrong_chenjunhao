"""Window identity before the state change, using real event-before snapshots."""
from functools import lru_cache
from hashlib import sha256
import json

from audit_cases import START, marks, read_early
from native_support import US, drain, get_snapshots, residual, table, verify_interval
from runner_support import frozen, official, BATCH, arguments, digest
from schedule import ARM, G, HOLD

def read_series(run):
    coarse=get_snapshots(run)
    schema=json.loads((run/"probe_schema.json").read_text())
    return coarse,read_early(run,schema,coarse[0]),marks(run),schema

@lru_cache(maxsize=4)
def frozen_series(name):
    return read_series(frozen(name))

def prefix(case,run,series=None):
    name=f"{case.input}-B-t{case.onset_us:04d}"
    ordinary=f"{case.input}-A"
    dual=frozen(name)
    a=frozen_series(ordinary)
    b=series or read_series(run)
    both=frozen_series(name)
    absolute=START+case.onset_us*US
    a0,a1,am,asc=a
    b0,b1,bm,bsc=b
    q0,q1,qm,qsc=both
    assert asc==bsc==qsc,case.name
    assert b1.keys()==a1.keys()==q1.keys(),case.name
    ticks=[tick for tick in b1 if tick<=absolute]
    digest_source=sha256()
    diff_a=diff_both=0
    keys=set(b1[absolute])-{"edge","after"}
    mismatches=[]
    for tick in ticks:
        l,r,z=a1[tick],b1[tick],q1[tick]
        fields_a=sorted(k for k in keys if l[k]!=r[k])
        fields_both=sorted(k for k in keys if z[k]!=r[k])
        diff_a+=len(fields_a)
        diff_both+=len(fields_both)
        if fields_a or fields_both:
            mismatches.append(dict(tick=tick,vs_a=fields_a,vs_b01=fields_both))
        digest_source.update(repr({k:r[k] for k in sorted(keys)}).encode("ascii"))
    if mismatches:
        (run/"prefix_mismatch.json").write_text(json.dumps(mismatches,indent=2)+"\n")
        raise AssertionError((case.name,mismatches[:3]))
    coarse_n=sum(p["tick"]<absolute for p in b0)
    assert a0[:coarse_n]==b0[:coarse_n]==q0[:coarse_n]
    original_marks=[m for m in am if m["actual_tick"]<absolute]
    assert original_marks==[m for m in bm if m["actual_tick"]<absolute]==[m for m in qm if m["actual_tick"]<absolute]
    assert (run/"dma_layout.csv").is_file()
    from native_support import csv_rows
    geometry=lambda root:[{k:v for k,v in r.items() if k!="case"} for r in csv_rows(root/"dma_layout.csv")]
    assert geometry(run)==geometry(frozen(ordinary))==geometry(dual)
    launch=json.loads((run/"launch.json").read_text())
    assert launch["argv"]==arguments(case,run.__class__(launch["cwd"]))
    before=b1[absolute]
    steady=b1[absolute+G*US]
    end=b1[absolute+HOLD*US]
    mask,borrow=ARM[case.arm]
    assert before["after"]==[mask,int(borrow)] and end["after"]==[0,0]
    points=[p for t,p in b1.items() if absolute<=t<=end["tick"]]
    d=verify_interval(before,end)
    paused=0 if mask==1 else 1
    active=1-paused
    drained=drain(points,paused,True)
    raw=dict(case=case.name,input=case.input,t=case.onset_us,arm=case.arm,a_case=ordinary,b01_case=name,
        a_run=frozen(ordinary).relative_to(BATCH.parent).as_posix(),b01_run=dual.relative_to(BATCH.parent).as_posix(),
        prefix_shots=len(ticks),prefix_coarse=coarse_n,prefix_hard=sum(b1[t]["hard"] for t in ticks),
        compared_fields=len(ticks)*len(keys),diff_a=diff_a,diff_b01=diff_both,prefix_match=1,prefix_sha256=digest_source.hexdigest(),
        pre_marks=len(original_marks),onset_slot_offset_ps=before["gate"]["next_slot"]-absolute,
        release_slot_offset_ps=end["gate"]["next_slot"]-end["tick"],
        active_npu=active,paused_npu=paused,paused_new=d[f"grant{paused}"],active_new=d[f"grant{active}"],
        blocked=d[f"blocked{paused}"],replaced=d[f"borrowed{active}"],forced_idle=d["gate_idle"],
        natural_idle=d["natural_idle"],residual=int(any(residual(steady,paused))),
        residual_t=int(any(residual(before,paused))),residual_release=int(any(residual(end,paused))),**drained)
    fields=("inflight","retained","rd_pending","wr_pending","rd_column_left","wr_column_left","rd_data_left","wr_data_left")
    for label,shot in (("t",before),("g",steady),("release",end)):
        for i in range(2):
            raw.update({f"{label}_n{i}_{fld}":v for fld,v in zip(fields,residual(shot,i),strict=True)})
    assert raw["paused_new"]==0 and raw["blocked"]==raw["replaced"]+raw["forced_idle"]
    table(run/"prefix_audit.csv",[raw])
    return raw
