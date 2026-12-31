"""Audit calibration against native 4.1 output, then freeze four target means."""
from pathlib import Path
import json

from audit_probe import audit_one,csv_rows,table
from run_probe import BATCH,official,plan

case=next(c for c in plan() if c.kind=="calibration")
result,phase=audit_one(case)
assert result["original_slices_matched"]==100
raw=csv_rows(official(case)/"probe_l1d_coarse.csv")
cores=[]
for core in range(4):
    rows=[r for r in raw if int(r["cpu"])==core]
    assert len(rows)==100
    total=lambda k:sum(int(r[k]) for r in rows)
    n,native_wait=total("native_misses"),total("native_miss_ticks")
    target,wait=total("targets"),total("target_ticks")
    assert native_wait==wait and min(n,target,wait)>0
    cores.append(dict(cpu=core,miss=n,targets=target,wait=wait,native_wait=native_wait,
                      strict_cross=total("cross_targets"),strict_cross_wait=total("cross_ticks"),
                      native_mean_ps=wait/n,target_mean_ps=wait/target,native_wait_exact=1))
table(BATCH/"calibration.csv",cores)
target=BATCH/"target_calibration.json"
tmp=target.with_suffix(".tmp")
tmp.write_text(json.dumps(dict(case=case.name,window_us=10000,cores=cores,
                              original_reference=case.reference,exact_native_segments=100),indent=2)+"\n")
tmp.replace(target)
print("PASS old vs new calibration native counters, 100 segments, four exact target wait sums",flush=True)
