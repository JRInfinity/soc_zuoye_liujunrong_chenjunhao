"""Reconcile the locked-parameter validation suite with the earlier experiments.

Rows that are references are checked and counted only once. A performance
comparison remains undefined whenever either policy missed a constraint.
"""
from __future__ import annotations

import math
from collections import Counter
from itertools import product

from audit import bycase, eq, rows

ROOT = "media-generalization.public"
POLICIES = {"rt":"rt","slack4":"slack","slack6":"service6","guard1024":"guard1024"}
F = (30,60,75,90,105,120)
C = (16,64,256,800)
RATES = (60,75,90,105)
TRIO = ("rt","slack4","guard1024")
ORIGINAL = {(90,64),(90,16),(75,16),(60,16),(120,16),(30,16)}
OLD_DEV = {(60,16),(75,16),(90,16)}
HELD = {(105,16),(75,256)}
FIELDS = "scope,policy,fps,cycles,window_us,min_ipc,worst_slice_ipc,npu0_tiles,npu1_tiles,isp_lost_lines,display_lost_lines,origin".split(",")


def expected(stage):
    if stage=="screen":
        return {(f,c,p):p=="guard1024" for f,c,p in product(F,C,TRIO)}
    if stage=="long":
        return {(f,c,p):((f,c) in HELD or ((f,c) not in OLD_DEV and p=="guard1024"))
                for f,c in ORIGINAL|HELD for p in (POLICIES if (f,c) in OLD_DEV|HELD else TRIO)}
    if stage=="multi":
        return {(f,16,p):True for f,p in product(RATES,POLICIES)}
    raise ValueError(stage)


def validate(stage):
    spec=expected(stage)
    incoming=bycase("holdout_"+stage+".csv")
    lookup={(int(r["fps"]),int(r["cycles"]),r["policy"]):r for r in incoming.values()}
    assert len(lookup)==len(incoming) and set(lookup)==set(spec), (stage,len(lookup),set(spec)^set(lookup))
    for (f,c,p),r in lookup.items():
        assert r["case"] == f"{stage}-f{f}-c{c}-{p}"
        duration={"screen":2000,"long":33400 if f==30 else 17000,"multi":34000}[stage]
        assert int(r["window_us"]) == duration
        assert r["origin"] == ("new" if spec[f,c,p] else "reused")
        low,worst = float(r["min_ipc"]), float(r["worst_slice_ipc"])
        assert 0 < worst <= low < math.inf
        isp,disp = (int(r[a+"_lost_lines"]) for a in ("isp","display"))
        assert 0 <= min(isp,disp) and max(isp,disp) <= math.ceil(duration*f*1080/1e6)
        assert int(r["passes"]) == int(low>=.90 and isp==disp==0)
        tiles = sum(int(r[f"npu{i}_tiles"]) for i in range(2))
        eq(r["tiles_s"],tiles * 1e6 / duration)
        for i in (0,1):
            assert int(r[f"npu{i}_tiles"])>0 and 0<float(r[f"max_gap{i}_us"])<=duration
        assert 0 <= int(r["guard_over_aging"]) <= int(r["guard_overrides"])
        if p!="guard1024":
            assert int(r["guard_overrides"])==0
    print(stage,len(incoming),"records,",sum(spec.values()),"new.",end=" ")
    print("Guard passes:",sum(int(r["passes"]) for r in incoming.values() if r["policy"]=="guard1024"))
    return incoming


def add_suite(points):
    existing={(p["scope"],int(p["fps"]),int(p["cycles"]),p["policy"]):p for p in points}
    assert len(existing)==len(points)==129
    for stage in ("screen","long","multi"):
        for r in validate(stage).values():
            policy=POLICIES[r["policy"]]
            key=(stage,int(r["fps"]),int(r["cycles"]),policy)
            record={k:r[k] for k in FIELDS[2:-1]}
            record.update(scope=stage,policy=policy,origin=f"{ROOT}/cases/{r['case']}")
            if r["origin"]=="reused":
                old=existing[key]
                for k in FIELDS[2:-1]:
                    eq(old[k],r[k])
            else:
                assert key not in existing
                points.append(record)
                existing[key]=record
    assert Counter(r["scope"] for r in points)==dict(screen=120,long=44,multi=16)
    assert len({p["origin"] for p in points})==len(points)==180
    return points


def check_multi():
    full=bycase("holdout_multi.csv")
    details=bycase("multi_detail.csv")
    mid=bycase("holdout_long.csv")
    assert set(details)==set(full) and len(full)==16
    for key,r in details.items():
        f=int(r["fps"])
        s=full[key]
        assert f==int(s["fps"]) and s["policy"]==r["policy"]
        cores=[float(r[f"cpu{i}_ratio"]) for i in range(4)]
        eq(min(cores),s["min_ipc"])
        for i,current in enumerate(cores):
            a,b = (float(r[f"{h}_cpu{i}_ratio"]) for h in ("pre17","post17"))
            assert min(a,b)-1e-9 <= current <= max(a,b)+1e-9
        for source in ("isp","display"):
            lines=int(r[source+"_raster_lines"])
            assert abs(lines-34000*f*1080/1e6)<=1.0001 and lines>=2160
            assert int(r[source+"_frame_ends"])>=2
            assert 1<=int(r[source+"_whole_frames"])<=lines//1080
            t=r[source+"_first_loss_us"]
            assert bool(t)==bool(int(s[source+"_lost_lines"]))
            if t:
                assert 0<=float(t)<=34000
                if float(t)!=17000:
                    assert (float(t)<17000)==(int(r[f"pre17_{source}_loss"])>0)
        for i in range(2):
            eq(r[f"max_gap{i}_us"],s[f"max_gap{i}_us"])
        assert 0<int(r["grants"])<=int(r["slots"])
        assert 0<=int(r["guard_from_npu"])<=int(s["guard_overrides"])<=int(r["guard_triggers"])<=int(r["grants"])
        early=mid[key.replace("multi-","long-")]
        for label,ck in (("npu0","npu0_tiles"),("npu1","npu1_tiles"),("isp_loss","isp_lost_lines"),
                         ("display_loss","display_lost_lines"),("guard_overrides","guard_overrides"),
                         ("guard_over_aging","guard_over_aging"),("slots","slots"),("guard_triggers","guard_triggers")):
            total=r[ck] if ck in r else s[ck]
            pre,post=(int(r[h+"_"+label]) for h in ("pre17","post17"))
            assert 0<=min(pre,post) and pre+post==int(total), (key,ck)
            if ck in early:
                eq(pre,early[ck])
        eq(min(float(r[f"pre17_cpu{i}_ratio"]) for i in range(4)),early["min_ipc"])
    print("Matched 16 paired 34 ms runs with the first and last 17 ms; checked CPU ratios, both NPUs, gate slots and line losses.")


def check_prefixes():
    p=rows("prefix_audit.csv")
    assert len({(r["short"],r["long"]) for r in p})==len(p)
    assert all(r["match"]=="1" and not r["first_different_slice"] and not r["first_field"] for r in p)
    metrics=Counter(r["comparison"] for r in p)
    assert len(p)==50 and metrics["cpu_only"]==10 and metrics["17ms_to_34ms"]==16,metrics
    assert all(int(r["fields"])>0 and int(r["intervals"]) in (20,170) for r in p)
    print("Validated prefix audit:",dict(metrics))


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    from consolidate import baseline, development
    records=baseline()
    development(records)
    add_suite(records)
    check_multi()
    check_prefixes()


if __name__=="__main__":
    main()
