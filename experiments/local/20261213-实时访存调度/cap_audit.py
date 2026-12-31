"""Verify feedback clipping, timing, and independent capacity certificates."""
from __future__ import annotations

from itertools import product

from audit import bycase,eq,rows,DATA
from capacity_bound import RATES,ceiling,streams,analyze,Timing,self_test
from compare import write

POLICIES=("rt","slack4","guard1024")


def period(slots):
    # At 1 GHz a 100-us segment sees around 100000 / P opportunities.
    # Infer only when exactly one permitted interval fits the slot count.
    candidates=[p for p in range(8,97,4) if abs(slots-100000/p)<=2]
    assert len(candidates)==1, (slots,candidates)
    return candidates[0]


def total(r):
    return int(r["npu0_tiles"])+int(r["npu1_tiles"])


def key(r):
    return int(r["fps"]),r["policy"],int(r["cap"])


def load():
    main=bycase("cap_results.csv")
    ref=bycase("holdout_multi.csv")
    result={key(r):r for r in main.values()}
    assert set(result)=={(f,p,k) for f,p in product(RATES,POLICIES) for k in (96,ceiling(f))}
    assert len(result)==len(main)==30
    index={key(r):streams(r) for f in RATES for r in rows(f"cap_intervals_{f}.csv")}
    assert set(index)==set(result)
    for (f,p,limit),r in result.items():
        assert r["case"]==f"f{f}-c16-{p}-cap{limit}"
        assert r["origin"] == ("reused" if limit==96 and f!=120 else "new")
        ipcs=[float(r[f"cpu{i}_ratio"]) for i in range(4)]
        eq(r["min_ipc"],min(ipcs))
        assert 0<float(r["worst_slice_ipc"])<=min(ipcs)
        passed= min(ipcs)>=.9 and int(r["isp_loss"])==int(r["display_loss"])==0
        assert int(r["passes"])==int(passed)
        assert min(int(r[f"npu{i}_tiles"]) for i in (0,1))>0
        i,d,s=index[f,p,limit]
        assert sum(s)==int(r["slots"])>=int(r["grants"])>0
        periods=[period(x) for x in s]
        assert periods[0]==24 and max(periods)==int(r["peak_period"])<=limit
        assert all(abs(x-y)<=4 for x,y in zip(periods,periods[1:]))
        over=sum(Timing(f,x).mean_load>1 for x in periods)
        eq(r["overload_slices"],over)
        if limit<96:
            assert over==0
        if limit==96 and f!=120:
            old=ref[f"multi-f{f}-c16-{p}"]
            for k in ("min_ipc","worst_slice_ipc","npu0_tiles","npu1_tiles","max_gap0_us","max_gap1_us","passes"):
                eq(r[k],old[k])
            eq(r["isp_loss"],old["isp_lost_lines"])
            eq(r["display_loss"],old["display_lost_lines"])
    return result,index


def paired(main,data):
    checks=rows("cap_pairs.csv")
    assert len(checks)==15 and {key(r) for r in checks}=={(f,p,ceiling(f)) for f,p in product(RATES,POLICIES)}
    for r in checks:
        f,p,limit=key(r)
        x,y=main[f,p,96],main[f,p,limit]
        a,b=data[f,p,96][2],data[f,p,limit][2]
        num=int(r["matched_raw_slices"])
        assert a[:num]==b[:num] and int(r["raw_fields"])==63
        assert int(r["exact_full_window"])==int(num==340)
        assert r["first_clip_decision_slice"]==y["first_cap_slice"]
        eq(r["reference_peak"],x["peak_period"])
        eq(r["capped_peak"],y["peak_period"])
        for k in ("slots","grants","isp_loss","display_loss"):
            eq(r["delta_"+k],int(y[k])-int(x[k]))
        eq(r["delta_npu_tiles"],total(y)-total(x))
        if num<340:
            assert int(r["first_clip_decision_slice"])==num and int(r["first_changed_active_slice"])==num+1
            assert float(r["matching_input_max_wait_ratio"])>1.12
            assert int(r["first_clip_decision_us"])==num*100
            assert period(a[num])==int(r["reference_next_period"])>limit
            assert period(b[num])==int(r["capped_next_period"])==limit
        else:
            for k in ("npu0_tiles","npu1_tiles","isp_loss","display_loss","slots","grants","min_ipc","worst_slice_ipc"):
                eq(x[k],y[k])
    print("15 pairs matched through first clip, including",sum(r["exact_full_window"]=="1" for r in checks),"identical complete traces.")


def focus(data):
    entries=rows("cap_75_rt_focus.csv")
    assert len(entries)==34 and {(int(r["cap"]),int(r["slice"])) for r in entries}==set(product((68,96),range(305,322)))
    for r in entries:
        limit=int(r["cap"])
        i=int(r["slice"])-1
        a,b,s=data[75,"rt",limit]
        assert int(r["isp_raster_lines"])==a[i] and int(r["display_raster_lines"])==b[i]
        assert int(r["slots"])==s[i]
        assert (int(r["start_us"]),int(r["end_us"]))==(i*100,(i+1)*100)
        wait=float(r["max_wait_ratio"])
        assert 0<wait and r["max_wait_core"] in {f"cpu{j}" for j in range(4)}
        now=period(s[i])
        eq(now,r["period_cycles"])
        nxt=min(limit,now+4) if wait>1.12 else max(8,now-4) if wait<1.05 else now
        assert nxt==period(s[i+1])==int(r["next_period_cycles"])
        assert int(r["cap_clipped"])==int(wait>1.12 and now+4>limit)
    print("All 34 CPU feedback events in the paired 75 Hz neighborhoods agree.")


def report():
    self_test()
    main,traces=load()
    paired(main,traces)
    focus(traces)
    data=analyze()
    archive=rows("capacity_interval_checks.csv")
    independent={key(r):r for r in archive}
    assert set(independent)==set(main) and len(archive)==30
    checked=0
    for r in data:
        s=main[key(r)]
        loss=int(s["isp_loss"])+int(s["display_loss"])
        assert 0<=r["min_lost_events"]<=loss, (r,loss)
        test=independent[key(r)]
        assert int(test["intervals_checked"])==340*341//2 and int(test["violations"])==0
        checked+=int(test["intervals_checked"])
        eq(test["best_lower_bound"],r["single_lower_bound"])
        if r["single_lower_bound"]:
            eq(test["begin_us"],r["single_start_us"])
            eq(test["end_us"],r["single_end_us"])
        assert r["single_lower_bound"]<=int(test["actual_loss_in_interval"])<=loss
        r.update(isp_loss=int(s["isp_loss"]),display_loss=int(s["display_loss"]),
                 lost_line_events=loss,uncertified_events=loss-r["min_lost_events"])
        if loss:
            print(key(r),"lost",loss,"bound",r["min_lost_events"],"max witness",r["single_start_us"],r["single_end_us"])
    write("capacity_bounds.csv",data)
    print("30 trajectories of 340 slices each. Desktop verified",checked,"intervals, no violations. Local maxima agree.")
    return main,traces,data


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    report()
