"""Paired CPU acceptance, blind-address effects, and machine-readable receipts."""
import argparse
from collections import defaultdict
from fractions import Fraction
from itertools import combinations
import hashlib
from pathlib import Path
import json

from plan import BATCH,B44,EPOCH,ONLINE,US,mains,preflights,probes
from run import digest,official
from native_support import csv_rows,table,open_raw
from audit_44c import get_logs,compact_hash
from audit_native import clocks

CORE=[f"cpu{i}_{k}" for k in ("inst","cycles") for i in range(4)]
VOTED=("bank","active","neutral","probe")


def load(path):
    return json.loads(path.read_text())


def longest(mask):
    current=record=0
    for v in mask:
        current=current+1 if v else 0
        record=max(record,current)
    return record


def fractional(x,y,i):
    a,c,b,d=[int(s[f"cpu{i}_{k}"]) for s,k in ((x,"inst"),(x,"cycles"),(y,"inst"),(y,"cycles"))]
    assert min(c,b,d)>0
    return Fraction(a*d,b*c)


def measured(c):
    run=official(c)
    if not run or not (run/"audit.json").exists():
        return None
    audit=load(run/"audit.json")
    stats=csv_rows(run/"segments_100us.csv")
    meta=load(run/"run.json")
    return run,audit,stats,meta


def paired(case,data,base):
    run,audit,segments,meta=data
    base_run,base_audit,reference,base_meta=base
    for k in ("binaries","workbegin_ticks","roi_start","roi_end","memory_channels","cpu_count","dma_launch_tick",
              "mapping_layout","first_dma_bases"):
        assert meta[k]==base_meta[k],(case.name,k)
    assert audit["mapping_sha256"]==base_audit["mapping_sha256"]
    for k in ("mapping.json",):
        assert (run/k).read_bytes()==(base_run/k).read_bytes()
    ratios=[fractional(audit,base_audit,i) for i in range(4)]
    values=[]
    bitmasks=[]
    for a,b in zip(segments,reference,strict=True):
        assert a["begin_tick"]==b["begin_tick"] and a["end_tick"]==b["end_tick"]
        r=[fractional(a,b,i) for i in range(4)]
        bitmasks.append(sum(1<<i for i,x in enumerate(r) if x<Fraction(9,10)))
        values.extend(r)
    pure=case.mode=="cpu-only"
    low=sum(map(bool,bitmasks))
    baseline_ticks=clocks(case,base_run)
    ticks=clocks(case,run)
    switch_delta=max(abs(x[1]-y[1]) for cpu in (1,3) for x,y in zip(ticks[cpu],baseline_ticks[cpu],strict=True))
    cpu_pass=all(v>=Fraction(9,10) for v in ratios)
    quality_pass=cpu_pass and audit["isp_loss"]==audit["display_loss"]==0
    info=dict(case=case.name,mode=case.mode,phase_us=500,run=run.relative_to(BATCH).as_posix(),
       base_case=case.base_case,base_run=base_run.relative_to(BATCH).as_posix(),calibration="",
       roi_start_ps=meta["roi_start"],roi_end_ps=meta["roi_end"],segments=len(segments),
       **{k:audit[k] for k in CORE},**{f"base_{k}":base_audit[k] for k in CORE},
       **{f"cpu{i}_ratio":float(v) for i,v in enumerate(ratios)},worst_short=float(min(values)),
       low_slices=low,low_core_slices=sum(v.bit_count() for v in bitmasks),longest_low_slices=longest(bitmasks),
       npu0_tiles=audit["npu0_tiles"],npu1_tiles=audit["npu1_tiles"],
       max_gap0_us="" if pure else audit["npu0_max_gap_ps"]/US,max_gap1_us="" if pure else audit["npu1_max_gap_ps"]/US,
       **{k:audit[k] for k in ("isp_loss","display_loss","isp_due","display_due","isp_delivered","display_delivered","slots","grants")},
       up=0,down=0,flips=0,missing_samples=sum(not any(int(row[f"cpu{i}_native_misses"]) for i in range(4)) for row in segments),
       no_desired_phases="",first_effective_us="",cpu_pass=int(cpu_pass),max_switch_error_ps=audit["max_error_ps"],
       max_switch_skew_ps=audit["max_skew_ps"],max_switch_delta_vs_baseline_ps=switch_delta,quality_pass="" if pure else int(quality_pass),
       seed=case.seed,layout=case.layout,hz=case.hz,input=case.input,addr=case.addr,
       low_target=int(10*low<=len(segments)),period_cycles=case.period)
    mask={k:info[k] for k in ("case","mode","phase_us")}
    mask.update(low_mask="".join(format(x,"x") for x in bitmasks),
                **{k:info[k] for k in ("seed","layout","hz","input","addr")})
    dose=dict(case=case.name,input=case.input,mode=case.mode,slots=audit["slots"],
              n0=audit["npu0_requests"],n1=audit["npu1_requests"],video=audit["isp_requests"]+audit["display_requests"],
              blocked=audit["gate_idle"],natural=audit["natural_idle"],
              **{k:audit[k] for k in ("mask0_us","mask1_us","mask0_slots","mask1_slots")})
    return info,mask,dose


def layout_rows(cases,data):
    rows=[]
    for c in cases:
        if c.mode!="cpu-only" or c.name not in data:
            continue
        run,_,_,meta=data[c.name]
        mp=load(run/"mapping.json")
        row=dict(input=c.input,addr=c.addr,pair="4.3C-cA75-fixed24" if c.addr=="O" else c.addr+"-a",
                 binary=Path(meta["binaries"][0]).name,cpu0_sha256=digest(Path(meta["binaries"][0]))[1],
                 cpu2_sha256=digest(Path(meta["binaries"][2]))[1],same_cpu0_cpu2=int(meta["binaries"][0]==meta["binaries"][2]),
                 cpu_va=mp["cpu_va"] or 0x11200,cached=int(mp["cached"] or c.addr=="O"),
                 mapped_pages=len(mp["cpu_pages"]),resident_sha256=compact_hash(mp["npu_pages"]),
                 first0=mp["npu_pages"][0][0],first1=mp["npu_pages"][1][0],
                 cpu0_pages_sha256=mp.get("cpu_map_sha256",""),run=run.relative_to(BATCH).as_posix())
        rows.append(row)
    return rows


def baseline_negative(cases,data):
    rows=[]
    for c in cases:
        if c.mode!="cpu-only" or c.name not in data:
            continue
        for why,other in (("Hz",f"{c.seed}75{c.addr}-cpu-only"),
                          ("page_owner",f"{c.seed}{c.hz}{c.addr[:-1]}n-cpu-only" if c.addr!="O" else c.name)):
            if other==c.name or other not in data:
                continue
            run,_,timed,meta=data[c.name]
            ref,_,baseline,orig=data[other]
            assert meta["binaries"]==orig["binaries"] and meta["workbegin_ticks"]==orig["workbegin_ticks"]
            assert (run/"switches.tsv").read_bytes()==(ref/"switches.tsv").read_bytes()
            diffs={k:sum(int(a[k])!=int(b[k]) for a,b in zip(timed,baseline,strict=True)) for k in CORE}
            assert not any(diffs.values()),(c.name,why,diffs)
            rows.append(dict(case=c.name,reference=other,axis=why,segments=len(timed),**diffs,match=1))
    return rows


def get_coarse(run,max_time=None):
    with open_raw(run,"probe.jsonl") as f:
        for line in f:
            row=json.loads(line)
            if max_time is not None and row["tick"]>EPOCH+max_time*US:
                break
            yield row


def prefix_rows(cases,data):
    loads=sorted({c.input for c in cases if c.name in data})
    rows=[]
    for who in loads:
        def path(mode):
            return data.get(f"{who}-{mode}",(None,))[0]
        for group,base,until in [("bank-initial","alt",1000),("active-neutral-initial","neutral",240),
                                 ("active-probe-initial","probe",240)]:
            candidate="bank" if base=="alt" else "active"
            if not path(candidate) or not path(base):
                continue
            x,y=(path(m) for m in (candidate,base))
            def freeze(run):
                gate=[p for p in get_logs(run,"edges.jsonl") if p[0]<=until]
                if gate[-1][0]==until:
                    gate[-1][2]=None
                coarse=list(get_coarse(run,until))
                if coarse[-1]["tick"]==EPOCH+until*US:
                    coarse[-1]["after"]=None
                return [gate,coarse]
            u,v=map(freeze,(x,y))
            assert u==v,(who,group)
            rows.append(dict(input=who,contrast=group,through_us=until,gate_rows=len(u[0]),coarse_rows=len(u[1]),
                             reference=base,candidate=candidate,match=1,sha256=compact_hash(u)))
        online=[m for m in ONLINE if path(m)]
        for a,b in combinations(online,2):
            ar,br=[data[f"{who}-{m}"][1] for m in (a,b)]
            if ar["transition_sha256"]!=br["transition_sha256"]:
                continue
            x,y=map(path,(a,b))
            assert (x/"switches.tsv").read_bytes()==(y/"switches.tsv").read_bytes()
            assert list(get_coarse(x))==list(get_coarse(y)),(who,a,b)
            assert data[f"{who}-{a}"][2]==data[f"{who}-{b}"][2]
            for key in ("isp_loss","display_loss","npu0_max_gap_ps","npu1_max_gap_ps"):
                assert ar[key]==br[key]
            rows.append(dict(input=who,contrast="identical-schedule",through_us=40000,
                             gate_rows="",coarse_rows=401,reference=a,candidate=b,match=1,sha256=ar["transition_sha256"]))
    return rows


def compare_roles(summary,doses):
    rows=[]
    indexes={(r["input"],r["mode"]):r for r in summary}
    disk={(r["input"],r["mode"]):r for r in doses}
    reference_pairs=(("probe","fixed24"),("neutral","probe"),("active","neutral"),("active","fixed24"),
                     ("neutral","alt"),("active","alt"),("bank","alt"),("one0","one1"),("both","alt"))
    for who in sorted({r["input"] for r in summary}):
        for new,ref in reference_pairs:
            if (who,new) not in disk or (who,ref) not in disk:
                continue
            a,b=(indexes[who,m] for m in (new,ref))
            da,db=(disk[who,m] for m in (new,ref))
            count,total=(d["n0"]+d["n1"] for d in (da,db))
            blocks0=a["npu0_tiles"]-b["npu0_tiles"]
            blocks1=a["npu1_tiles"]-b["npu1_tiles"]
            both=int(a["quality_pass"]==b["quality_pass"]==1)
            rows.append(dict(input=who,new=new,reference=ref,
                  npu_requests_new=count,npu_requests_reference=total,npu_request_delta=count-total,
                  npu_requests_within_1pct=int(abs(count-total)*100<=total),
                  tiles0_delta=blocks0,tiles1_delta=blocks1,total_tiles_delta=blocks0+blocks1,
                  min_ipc_delta=min(a[f"cpu{i}_ratio"] for i in range(4))-min(b[f"cpu{i}_ratio"] for i in range(4)),
                  low_slice_delta=a["low_slices"]-b["low_slices"],
                  gap0_delta_us=a["max_gap0_us"]-b["max_gap0_us"],
                  gap1_delta_us=a["max_gap1_us"]-b["max_gap1_us"],
                  new_pass=a["quality_pass"],ref_pass=b["quality_pass"],
                  new_isp_loss=a["isp_loss"],new_display_loss=a["display_loss"],
                  ref_isp_loss=b["isp_loss"],ref_display_loss=b["display_loss"],both_pass=both,
                  paired_total_pct=(blocks0+blocks1)*100/(b["npu0_tiles"]+b["npu1_tiles"]) if both else ""))
    return rows


def paired_direction(cases,data):
    rows=[]
    for c in cases:
        if c.mode!="one0" or not c.addr.endswith("n"):
            continue
        names=[f"{c.seed}{c.hz}{c.addr[:2]}{p}-{m}" for p in ("n","s") for m in ("one0","one1","cpu-only")]
        if not all(n in data for n in names):
            continue
        a,b,u,d,e,v=[data[name][1] for name in names]
        for i in range(4):
            k=f"cpu{i}_inst"
            n,s=Fraction(a[k]-b[k],u[k]),Fraction(d[k]-e[k],v[k])
            assert u[k]==v[k]
            rows.append(dict(seed=c.seed,hz=c.hz,layout=c.addr[:2],cpu=i,cpu_only=u[k],
                n_one0=a[k],n_one1=b[k],s_one0=d[k],s_one1=e[k],
                n_delta_pp=float(100*n),s_delta_pp=float(100*s),reverse=int(n*s<0),
                both_over_1pp=int(n*s<0 and min(abs(n),abs(s))>Fraction(1,100))))
    return rows


def receipts():
    entries=[]
    for c in (*mains(),*preflights(),*probes()):
        selected=official(c)
        for p in sorted((BATCH/"runs"/c.name).glob("attempt-*")):
            if not (p/"receipt.json").exists():
                continue
            receipt=load(p/"receipt.json")
            stats=next((v for v in receipt.get("raw",()) if v["raw_file"]=="stats.txt"),{})
            accepted=int(selected==p and (c.kind=="seed" or (p/"audit.json").exists()))
            entries.append(dict(case=c.name,kind=c.kind,attempt=p.name,accepted=accepted,exit=receipt["exit"],
              started=receipt["started"],ended=receipt["ended"],path=p.relative_to(BATCH).as_posix(),
              stats_bytes=stats.get("raw_bytes",""),stats_sha256=stats.get("raw_sha256",""),
              command_sha256=digest(p/"command.txt")[1],archive=receipt["archive"]))
    return entries


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--partial",action="store_true")
    args=p.parse_args()
    cases=mains()
    data={c.name:r for c in cases if (r:=measured(c))}
    if not args.partial:
        assert len(data)==len(cases)==280
    summary,masks,dose=[],[],[]
    checks=[]
    for c in cases:
        if c.name not in data or c.base_case not in data:
            continue
        v,m,d=paired(c,data[c.name],data[c.base_case])
        summary.append(v)
        masks.append(m)
        if c.mode!="cpu-only":
            dose.append(d)
        a=data[c.name][1]
        checks.append(dict(case=c.name,segments=a["memory_intervals"],edges=a["edges"],native_dram=1,transport=1,
                            tile_credit=1,video_raster=1,slots_exact=1,first_slot_offset_ps=a["first_slot_offset_ps"],
                            switch_slot_ties=a["same_tick_slots"],transitions=a["transitions"],
                            transition_sha256=a["transition_sha256"],joint_pass=v["quality_pass"]))
    stem="partial-" if args.partial else ""
    if summary:
        for name,rows in (("summary",summary),("low_masks",masks),("dose",dose),("quality",checks),
                          ("layout_fingerprints",layout_rows(cases,data)),("negative",baseline_negative(cases,data)),
                          ("prefix",prefix_rows(cases,data)),("contrasts",compare_roles(summary,dose)),
                          ("swap_direction",paired_direction(cases,data)),("attempts",receipts())):
            if rows:
                table(BATCH/(stem+name+".csv"),rows)
    if not args.partial:
        assert len(dose)==260
        assert len(baseline_negative(cases,data))==18
        for mode in ("bank","active"):
            rows=[r for c in cases if c.mode==mode for r in csv_rows(data[c.name][0]/"votes_compact.csv")]
            assert len(rows)==20*(39 if mode=="bank" else 40)
            table(BATCH/f"{mode}_votes.csv",rows)
        rows=[data[c.name][1]["probe_diag"] for c in cases if c.mode in ("active","neutral","probe")]
        assert len(rows)==60 and all(r["mask0"]==r["mask1"]==40 for r in rows)
        table(BATCH/"probe_diagnostics.csv",rows)
    print(f"{len(data)} audited main processes; {len(summary)} paired results",flush=True)


if __name__=="__main__":
    main()

