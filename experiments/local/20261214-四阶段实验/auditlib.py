"""Small standard-library checks shared by the four-stage analysis."""
import csv
import hashlib
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'


def eq(a,b,tol=1e-8):
    if not math.isclose(float(a),float(b),rel_tol=tol,abs_tol=tol):
        raise ValueError(f"Expected equal numeric values: {a}, {b}")


def read(name):
    with (DATA/name).open(encoding="utf-8-sig",newline="") as src:
        return tabulate(src,name)


def tabulate(stream,name):
    reader=csv.DictReader(stream,strict=True)
    keys=reader.fieldnames
    assert keys and all(keys) and len(set(keys))==len(keys), name
    records=list(reader)
    assert records and all(None not in r and None not in r.values() for r in records), name
    return records


def keyed(name,fields=("case",)):
    rows=read(name)
    idx={tuple(r[k] for k in fields) if len(fields)>1 else r[fields[0]]:r for r in rows}
    assert len(rows)==len(idx),f"Duplicate key in {name}"
    return idx


def write(name,rows):
    records=list(rows)
    assert records
    path=DATA/name
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8",newline="") as out:
        w=csv.DictWriter(out,fieldnames=list(records[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(records)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def passed(r):
    return float(r["min_ipc"])>=.9 and not int(r["isp_loss"]) and not int(r["display_loss"])


def tiles(r):
    return int(r["npu0_tiles"])+int(r["npu1_tiles"])


def gap(r):
    return max(float(r[f"max_gap{i}_us"]) for i in range(2))


def check_run(r,n=340):
    assert 0<int(r["grants"])<=int(r["slots"])
    assert int(r["isp_loss"])>=0 and int(r["display_loss"])>=0
    if all(f"cpu{i}_ratio" in r for i in range(4)):
        eq(r["min_ipc"],min(float(r[f"cpu{i}_ratio"]) for i in range(4)))
    if "worst_slice_ipc" in r:
        assert 0<=float(r["worst_slice_ipc"])<=float(r["min_ipc"])+1e-8
    if "low_slices" in r and "low_core_slices" in r:
        a,b=int(r["low_slices"]),int(r["low_core_slices"])
        assert 0<=a<=n and a<=b<=4*a
        assert (float(r["worst_slice_ipc"])<.90)==(a>0)
    assert 0<=gap(r)<=100*n
    assert all(int(r[f'npu{i}_tiles'])>=0 for i in range(2))
    assert int(r["passes"])==int(passed(r)),r["case"]


def compare(a,b):
    """Raw changes are available for diagnosis. Only pair compliant runs for speedups."""
    both=passed(a) and passed(b)
    return dict(left=a['case'], right=b['case'], left_pass=int(passed(a)),right_pass=int(passed(b)),
                left_tiles=tiles(a),right_tiles=tiles(b),tile_delta=tiles(b)-tiles(a),
                slot_delta=int(b['slots'])-int(a['slots']),left_gap_us=gap(a),right_gap_us=gap(b),
                speedup_pct=round(100*(tiles(b)/tiles(a)-1),6) if both and tiles(a)>0 else "",
                gap_change_pct=round(100*(gap(b)/gap(a)-1),6) if both and gap(a)>0 else "")


def check_transport(r,a,isp,display,n=340):
    """Balance the issuing budget, not event retries or the bytes of carry-in tiles."""
    assert r["case"]==a["case"] and int(r["slots"])==int(a["slots"])
    assert int(r["grants"])==int(a["grants"])
    assert int(a['isp_deadlines'])==isp and int(a['display_deadlines'])==display
    assert 0<=int(r['isp_loss'])<=isp and 0<=int(r['display_loss'])<=display
    for k in ('intervals','slices_verified','slices','segments_checked'):
        if k in a:assert int(a[k])==n
    for k in ('transport_matches','block_boundary_matches','retry_inflight_match','window_boundary_match',
              'opportunities_match','tile_boundary_match',
              'retry_and_inflight_match','endpoint_credit_match'):
        if k in a:assert int(a[k])==1
    total=int(a['slots'])
    grant=int(a['grants'])
    idle=int(a['idle'])
    media=int(a['isp_requests'])+int(a['display_requests'])
    packets=[int(a[f'npu{i}_requests']) for i in range(2)]
    assert min(idle,media,*packets)>=0 and total==idle+grant and grant==sum(packets)+media
    delta=0
    for i,q in enumerate(packets):
        c=q-20*int(r[f'npu{i}_tiles'])
        column=next(k for k in (f'npu{i}_unfinished_credit_delta',f'npu{i}_credit_delta') if k in a)
        assert c==int(a[column])
        delta+=c
    assert total==idle+media+20*tiles(r)+delta
    if 'npu_credit_delta' in a:assert delta==int(a['npu_credit_delta'])
    return dict(case=r['case'],slots=total,idle=idle,video_requests=media,
                unfinished_delta=delta,completed_requests=20*tiles(r),tiles=tiles(r),gap_us=gap(r),passes=int(passed(r)))
