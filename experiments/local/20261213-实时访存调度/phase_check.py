"""Check the paired 34 ms phase study at the analytically limited gate."""
from __future__ import annotations

from fractions import Fraction
from itertools import product
from collections import Counter

from audit import rows, bycase, eq
from compare import write
from capacity_bound import ceiling

LOADS=((75,16),(105,16),(120,16),(75,256))
PHASES=("original","align","half")
POLICIES=("rt","guard1024")


def gap_ticks(f,delay):
    raster=Fraction(10**12,1080*f)
    d=(50_000_000-delay)%raster
    return min(d,raster-d)


def total(r):
    return int(r["npu0_tiles"])+int(r["npu1_tiles"])


def check_devices(r,dev,original,oldlong):
    # The first millisecond is excluded only for the spacing diagnostic.
    f,c,delay=[int(r[k]) for k in ("fps","cycles","isp_phase_ticks")]
    tick=10**12
    rate=1080*f
    pre=50_000_000-delay
    end=34_000_000_000
    def ordinal(t):
        return t*rate//tick
    def raster(n):
        return (n*tick+rate-1)//rate
    gaps=[]
    for n in range(ordinal(pre+10**9)+1,ordinal(pre+end)+1):
        line=raster(n)-pre
        j=ordinal(line)
        gaps.append(min(line-raster(j),raster(j+1)-line))
    assert (len(gaps),min(gaps),max(gaps))==tuple(int(dev[k]) for k in
                 ("measured_isp_lines","nearest_min_ticks","nearest_max_ticks"))
    assert int(dev["isp_raster_lines"])==ordinal(pre+end)-ordinal(pre)
    assert int(dev["display_raster_lines"])==ordinal(end)
    cpu=[f"cpu{i}_ratio" for i in range(4)]
    ratios=[float(dev[k]) for k in cpu]
    eq(min(ratios),r["min_ipc"])
    assert 0<float(r["worst_slice_ipc"])<=min(float(dev["pre_min_ipc"]),float(dev["post_min_ipc"]))
    for m in ("isp","display"):
        assert 0<=int(dev[m+"_start_buffered"])<=5760*3
        assert 0<=int(dev[m+"_start_queued"])<=3
        assert 0<=int(dev["pre_"+m+"_loss"])<=int(r[m+"_loss"])
    for i in (0,1):
        assert 0<int(dev[f"pre_npu{i}"])<int(r[f"npu{i}_tiles"])
    assert 0<int(dev["pre_grants"])<=int(dev["pre_slots"])<int(r["slots"])
    assert 0<int(r["grants"])-int(dev["pre_grants"])<=int(r["slots"])-int(dev["pre_slots"])
    if r["phase"]=="original" and c==16:
        for k in cpu:
            eq(dev[k],original[f,r["policy"]][k])
    if r["phase"]=="original" and c==256:
        old=oldlong["long-f75-c256-"+r["policy"]]
        for field,previous in [("pre_npu0","npu0_tiles"),("pre_npu1","npu1_tiles"),("pre_min_ipc","min_ipc"),
                               ("pre_isp_loss","isp_lost_lines"),("pre_display_loss","display_lost_lines")]:
            eq(dev[field],old[previous])
    return ratios.index(min(ratios))


def check_phase():
    source=bycase("phase_holdout.csv")
    devices=bycase("phase_devices.csv")
    assert set(devices)==set(source)
    oldlong=bycase("holdout_long.csv")
    prefix=bycase("phase_prefix.csv")
    assert set(prefix)=={f"f75-c256-original-{p}" for p in POLICIES}
    for rec in prefix.values():
        assert rec["matched_slices"]==rec["reference_slices"]=="170"
        assert rec["raw_fields"]=="61" and rec["first_clip_decision_slice"]==""
        assert rec["identical_17ms_counts"]=="1" and rec["cpu_only_prefix_differences"]=="0"
    remote={(int(r["fps"]),int(r["cycles"]),r["phase"]):r for r in rows("phase_remote_pairs.csv")}
    assert len(remote)==12
    original={(int(r["fps"]),r["policy"]):r for r in rows("cap_results.csv") if int(r["cap"])<96}
    group={(int(r["fps"]),int(r["cycles"]),r["phase"],r["policy"]):r for r in source.values()}
    assert len(source)==len(group)==24
    assert set(group)=={(f,c,ph,p) for (f,c),ph,p in product(LOADS,PHASES,POLICIES)}
    assert sum(r["origin"]=="new" for r in group.values())==18
    matched=[]
    worst={}
    for (f,c),ph in product(LOADS,PHASES):
        a,b=(group[f,c,ph,p] for p in POLICIES)
        eq(a["isp_phase_ticks"],b["isp_phase_ticks"])
        delay=int(a["isp_phase_ticks"])
        g=gap_ticks(f,delay)
        t=Fraction(10**12,1080*f)
        assert 0<=delay<t+1
        if ph=="original":
            assert delay==0
        elif ph=="align":
            assert g<=1
        else:
            assert abs(g-t/2)<=1
        for r in (a,b):
            worst[r["case"]]=check_devices(r,devices[r["case"]],original,oldlong)
            assert int(r["cap"])==ceiling(f) and 24<=int(r["peak_period"])<=ceiling(f)
            assert r["case"]==f"f{f}-c{c}-{ph}-{r['policy']}"
            assert 0<float(r["worst_slice_ipc"])<=float(r["min_ipc"])
            assert int(r["passes"])==int(float(r["min_ipc"])>=.90 and int(r["isp_loss"])==int(r["display_loss"])==0)
            assert 0<=int(r["guard_overrides"])<=int(r["grants"])<=int(r["slots"])
            assert r["policy"]=="guard1024" or int(r["guard_overrides"])==0
            assert all(int(r[f"npu{i}_tiles"])>0 and 0<float(r[f"max_gap{i}_us"])<=34000 for i in (0,1))
            if ph=="original" and c==16:
                assert r["origin"]=="reused"
                old=original[f,r["policy"]]
                for k in ("peak_period","slots","grants","min_ipc","worst_slice_ipc","npu0_tiles","npu1_tiles",
                          "max_gap0_us","max_gap1_us","isp_loss","display_loss","passes"):
                    eq(r[k],old[k])
            else:
                assert r["origin"]=="new"
        feasible=int(a["passes"]) and int(b["passes"])
        delta=round((total(b)/total(a)-1)*100,6) if feasible else ""
        direct=remote[f,c,ph]
        eq(direct["cap"],ceiling(f))
        eq(direct["both_pass"],feasible)
        for prefix,r in (("rt",a),("guard",b)):
            for field in ("min_ipc","isp_loss","display_loss","slots"):
                eq(direct[prefix+"_"+field],r[field])
            eq(direct[prefix+"_tiles"],total(r))
            eq(direct[prefix+"_pass"],r["passes"])
        if feasible:
            eq(direct["guard_minus_rt_tiles"],total(b)-total(a))
            eq(round(float(direct["guard_minus_rt_pct"]),6),delta)
        else:
            assert direct["guard_minus_rt_pct"]==direct["guard_minus_rt_tiles"]==""
        record=dict(fps=f,cycles=c,phase=ph,isp_delay_ticks=delay,nominal_gap_ns=round(float(g)/1e3,6),
                    cap=ceiling(f),rt_pass=a["passes"],guard_pass=b["passes"],rt_isp=int(a["isp_loss"]),
                    rt_display=int(a["display_loss"]),guard_isp=int(b["isp_loss"]),guard_display=int(b["display_loss"]),
                    rt_tiles=total(a),guard_tiles=total(b),guard_vs_rt_pct=delta,
                    rt_max_gap_us=max(float(a["max_gap0_us"]),float(a["max_gap1_us"])),
                    guard_max_gap_us=max(float(b["max_gap0_us"]),float(b["max_gap1_us"])))
        for name,r in zip(("rt","guard"),(a,b)):
            d=devices[r["case"]]
            record[name+"_worst_core"]=worst[r["case"]]
            record[name+"_min_ipc"]=r["min_ipc"]
            record[name+"_min_slice"]=r["worst_slice_ipc"]
            record[name+"_pre_tiles"]=int(d["pre_npu0"])+int(d["pre_npu1"])
            record[name+"_post_tiles"]=total(r)-record[name+"_pre_tiles"]
        for metric in ("isp_raster_lines","display_raster_lines","nearest_min_ticks","nearest_max_ticks"):
            assert devices[a["case"]][metric]==devices[b["case"]][metric]
            record[metric]=int(devices[a["case"]][metric])
        ds=int(b["slots"])-int(a["slots"])
        dg=int(b["grants"])-int(a["grants"])
        dt=total(b)-total(a)
        residual=ds-20*dt
        record.update(delta_slots=ds,delta_grants=dg,delta_unused=ds-dg,delta_tiles=dt,
                      slot_residual=residual,
                      guard_overrides=int(b["guard_overrides"]))
        assert record["delta_unused"]+dg-20*dt==residual
        record["phase_pre_delta"]=record["guard_pre_tiles"]-record["rt_pre_tiles"]
        record["phase_post_delta"]=record["guard_post_tiles"]-record["rt_post_tiles"]
        assert record["phase_pre_delta"]+record["phase_post_delta"]==dt
        record["winner_changed"]=int(record["phase_pre_delta"]*dt<0) if feasible else ""
        record["guard_faster_both_npus"]=int(all(int(b[f"npu{i}_tiles"])>int(a[f"npu{i}_tiles"]) for i in (0,1))) if feasible else ""
        matched.append(record)
        print(f"{f} x {c} {ph:8}: RT {total(a)} {a['isp_loss']}/{a['display_loss']}, "
              f"guard {total(b)} {b['isp_loss']}/{b['display_loss']}, delta {delta}.")
    write("phase_matched.csv",matched)
    for p in POLICIES:
        subset=[r for r in source.values() if r["policy"]==p]
        print(p,"min window IPC",min(float(r["min_ipc"]) for r in subset),
              "min 100us",min(float(r["worst_slice_ipc"]) for r in subset),
              "all 100us >=90%:",sum(float(r["worst_slice_ipc"])>=.9 for r in subset))
    paired=[r for r in matched if r["guard_vs_rt_pct"]!=""]
    print("Largest absolute difference between delta slots and 20 x delta tiles:",
          max(abs(r["slot_residual"]) for r in paired))
    print("17-to-34 ms changes of lead:",sum(r["winner_changed"] for r in paired))
    print("Worst CPU core IDs and counts:",Counter(worst.values()))
    print("No guard overrides during observation:",[r["case"] for r in source.values()
          if r["policy"]=="guard1024" and int(r["guard_overrides"])==0])
    print(len(paired),"jointly feasible pairs, signs of throughput and longest-gap improvements:",
          Counter((r["guard_vs_rt_pct"]>0,r["guard_max_gap_us"]<r["rt_max_gap_us"]) for r in paired))
    print("Checked 18 new and 6 reused observations.",Counter((r['policy'],r['passes']) for r in group.values()))
    return matched


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    check_phase()
