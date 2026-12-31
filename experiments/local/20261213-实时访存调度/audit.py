"""Check portable gem5 results, without a gem5 installation.

Run with Python 3.10+ from any directory. It never launches gem5 or changes
case data. For full raw logs use the case identifiers in the desktop report.
"""
from __future__ import annotations

import csv
import math
from fractions import Fraction
from itertools import product
from pathlib import Path

from check_events import events, interventions
from timing import Timing, check

DATA = Path(__file__).resolve().parent / "data"


def rows(filename):
    with (DATA / filename).open(encoding="utf-8-sig", newline="") as f:
        data = list(csv.DictReader(f))
    assert data and not any(None in r or None in r.values() for r in data), filename
    return data


def bycase(filename):
    records = rows(filename)
    index = {r["case"]: r for r in records}
    assert len(index) == len(records), filename
    return index


def eq(a, b):
    assert math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9), (a, b)


def cross():
    base = bycase("closed_loop_9.csv")
    replay = bycase("cross_results.csv")
    checks = bycase("diagonal_checks.csv")
    modes = bycase("cross_loss_modes.csv")
    periods = rows("cross_loss_periods.csv")
    policies = ["slack", "slack-npu-rr"]
    assert set(base) == {f"f{f}-c16-{p}" for f,p in product((60,75,90),["rt",*policies])}
    assert set(replay) == {f"f{f}-{p}-track{d}" for p,f,d in product(policies,(75,90),(75,90))}
    assert set(replay) == set(modes)
    matching = {f"f{f}-{p}-track{f}" for p,f in product(policies,(75,90))}
    assert set(checks) == matching
    for case, row in checks.items():
        assert all(row[k] == "True" for k in ("warmup_snapshot_match","end_snapshot_match","match"))
        assert (int(row["intervals"]), int(row["fields_per_interval"])) == (170, 27)
    for name, r in replay.items():
        f,d = int(r["actual_fps"]),int(r["track_fps"])
        p = r["policy"]
        assert name == f"f{f}-{p}-track{d}" and int(r["changed_slice"]) == 0
        assert int(r["grants"]) <= int(r["slots"])
        eq(r["slots"],replay[f"f{d}-{p}-track{d}"]["slots"])
        eq(r["combined_tiles_s"],(int(r["npu0_tiles"])+int(r["npu1_tiles"]))/0.017)
        assert int(r["display_delivered"])+int(r["display_losses"]) == int(r["display_due"])
        assert int(r["display_due"]) == int(0.017*f*1080)
        # ISP starts the ROI with 3/2 pending in the original 75/90 Hz runs.
        assert (3 if f == 75 else 2) + int(r["isp_due"]) == sum(int(r[x]) for x in ("isp_delivered","isp_losses","isp_final_pending"))
        assert float(r["min_ipc"]) >= 0.90 > float(r["worst_100us_ipc"])
        if name in matching:
            b = base[f"f{f}-c16-{p}"]
            for k,l in (("min_ipc","min_ipc"),("worst_100us_ipc","worst_slice"),
                        ("combined_tiles_s","tiles_s"),("max_period","period_max"),
                        ("isp_losses","isp_loss"),("display_losses","display_loss")):
                eq(r[k],b[l])
        mode=modes[name]
        for source in ("isp","display"):
            found = [v for v in periods if v["case"]==name and v["source"]==source]
            lost = int(r[source+"_losses"])
            assert int(mode[source+"_lost"]) == lost and len(found) == int(lost>0)
            if found:
                item=found[0]
                assert int(item["count"])==lost==sum(int(z.split("/")[1]) for z in item["period_counts"].split("|"))
                start,end=map(int,r[source+"_first_loss_us"].split("–"))
                assert start < float(item["first_us"]) <= end and end-start == 100
        assert int(r["display_all_granted_at_miss"]) == int(mode["display_lost_all_granted"])
        assert int(r["display_losses"]) == int(mode["display_lost_all_granted"]) + int(mode["display_lost_incomplete_grants"])
    event_rows=list(events())
    for e in event_rows:
        point = next(r for r in periods if r["source"]=="display" and r["case"] == "f75-"+e["policy"]+"-track75")
        assert int(point["first_index"])==e["display_line_id"]
        eq(e["elapsed_us"],point["first_us"])
    assert list(rows("first_deadlines.csv")) == [{k:str(v) for k,v in e.items()} for e in event_rows]
    edited = list(interventions())
    assert rows("intervention_deadlines.csv") == [{k:str(v) for k,v in e.items()} for e in edited]
    for before, after in zip(event_rows, edited, strict=True):
        eq(before["elapsed_us"],after["elapsed_us"])
        eq(before["display_line_id"],after["display_line_id"])
        eq(before["final_response_ns"]-after["final_response_ns"],after["earlier_return_ns"])
        assert after["final_response_ns"] < 0 < before["final_response_ns"]
    print("Matched 9 baseline references, 8 crossover runs, 4 x 170 diagonal audit summaries and two first-miss traces.")
    for p in policies:
        for f in (75,90):
            a,b=(replay[f"f{f}-{p}-track{d}"] for d in (75,90))
            delta=100*(int(b["slots"])/int(a["slots"])-1)
            print(f'{p:12} {f}: track75 -> track90; slots {delta:+.2f}%  ISP {a["isp_losses"]}->{b["isp_losses"]}  Display {a["display_losses"]}->{b["display_losses"]}')


def pulse():
    before = bycase("cross_results.csv")
    edited = bycase("pulse_results.csv")
    focus = bycase("focus_lines.csv")
    effect = rows("pulse_effects.csv")
    assert len(edited) == 2 and len(focus) == 4 and len(effect) == 6
    for name, row in edited.items():
        policy = row["policy"]
        base = before[f"f75-{policy}-track75"]
        assert int(row["changed_slice"])-1 == int(row["matched_prefix_slices"])
        assert row["actual_fps"]==row["track_fps"]=="75"
        eq(row["combined_tiles_s"],(int(row["npu0_tiles"])+int(row["npu1_tiles"]))/0.017)
        for record, traced in ((row,interventions()),(base,events())):
            item = next(v for v in traced if v["policy"] == policy)
            t = focus[record["case"]]
            eq(t["display_line_index"],item["display_line_id"])
            eq(t["deadline_us"],item["elapsed_us"])
            for x,y in (("last_grant_us","last_grant_ns"), ("last_accept_us","last_accept_ns"),
                        ("last_response_us","final_response_ns")):
                eq(round((float(t[x])-float(t["deadline_us"]))*1000,3),item[y])
            assert int(t["deadline_received_bytes"]) == item["arrived_at_deadline"] * 64
            assert int(t["accept_before_deadline"])==int(t["grant_before_deadline"])==90
        group={x["scope"]:x for x in effect if x["policy"]==policy}
        assert set(group)=={"intervention","following_1ms","full_roi"}
        for s in group.values():
            for k in s:
                if k.endswith("_delta"):
                    assert int(s[k])==int(s[k[:-6]+"_pulse"])-int(s[k[:-6]+"_original"]), k
        ctrl=group["intervention"]
        assert int(ctrl["end_us"])==100*int(row["changed_slice"])
        assert int(ctrl["slots_delta"])==227 and int(ctrl["stream1.underflowLines_delta"])==-1
        assert int(group["following_1ms"]["end_us"])-int(ctrl["end_us"])==1000
        for k,col in (("stream0.overflowLines","isp_losses"),("stream1.underflowLines","display_losses"),
                      ("npu0_tiles","npu0_tiles"), ("npu1_tiles","npu1_tiles"), ("slots","slots"),("grants","grants")):
            eq(group["full_roi"][k+"_original"],base[col])
            eq(group["full_roi"][k+"_pulse"],row[col])
    print("Matched two interventions, all aggregate deltas, and four paired line timelines.")


def phase():
    data=bycase("phase_results.csv")
    replay=bycase("cross_results.csv")
    policies=["slack","slack-npu-rr"]
    seen=set()
    for key,r in data.items():
        hz,p,kind=int(r["fps"]),r["policy"],r["treatment"]
        assert key == f"f{hz}-{p}-{kind}"
        seen.add((hz,p,kind))
        t=Fraction(10**12,hz*1080)
        delay=int(r["isp_delay_ticks"])
        requested={"original":0,"service6":0,"align":round(50_000_000%t),
                   "half":round((50_000_000-t/2)%t),"one-line":round(t)}
        assert abs(delay-requested[kind]) <= 1
        eq(r["isp_epoch_tick"],18_445_144_000+delay)
        eq(r["display_epoch_tick"],18_495_144_000)
        residual=(50_000_000-delay)%t
        gap=min(residual,t-residual)
        assert abs(int(r["gap_min_ticks"])-gap) <= 1
        assert abs(int(r["gap_max_ticks"])-gap) <= 1
        for tag,dt in (("display",0),("isp",50_000_000-delay)):
            eq(r[tag+"_due"],int((17_000_000_000+dt)//t - dt//t))
            assert 0<=int(r[tag+"_loss_after_1ms"])==int(r[tag+"_loss"])<=int(r[tag+"_due"])
        assert int(r["service_us"]) == (6 if kind=="service6" else 4)
        assert int(r["display_all90_at_miss"])<=int(r["display_loss"])
        assert abs(float(r["combined_tiles_s"])-(int(r["npu0_tiles"])+int(r["npu1_tiles"]))/0.017)<0.006
        assert int(r["grants"])<=int(r["slots"])
        assert int(r["display_accept_B"])%64==0 and int(r["display_response_B"])%64==0
        orig=replay[f"f{hz}-{p}-track75"]
        eq(r["slots"],orig["slots"])
        if kind=="original":
            for k,l in (("isp_loss","isp_losses"),("display_loss","display_losses"),("grants","grants"),
                        ("npu0_tiles","npu0_tiles"),("npu1_tiles","npu1_tiles")):
                eq(r[k],orig[l])
            assert abs(float(r["min_ipc_pct"])-100*float(orig["min_ipc"]))<0.000051
    expected=set(product((75,90),policies,("original","align","half","one-line")))
    expected.update((f,"slack","service6") for f in [75,90])
    assert seen==expected and len(data)==18
    assert all(float(r["min_ipc_pct"])>=90>float(r["worst_100us_pct"]) for r in data.values())
    assert sum(int(r["display_loss"])==0 and int(r["isp_loss"])==0 for r in data.values())==5
    align=data["f90-slack-npu-rr-align"]
    default=data["f90-slack-npu-rr-original"]
    assert round(100*int(align["display_accept_B"])/int(default["display_accept_B"]),2)==99.48
    print("Matched 14 phase/service controls and 4 prior references; verified clock offsets, demand and slot totals.")


def guards():
    closed, fixed = bycase("guard_closed.csv"),bycase("guard_open.csv")
    assert len(fixed)==19 and len(closed)==15
    assert sum(int(r["passes"]) for r in fixed.values())==9
    assert sum(int(r["passes"]) for r in closed.values())==14
    assert set(closed)=={f"closed-f{f}-original-{v}" for f,v in
                        product((60,75,90),("rt","service4","service6","g512","g1024"))}
    all_cases=fixed|closed
    assert sum(r["origin"]=="new" for r in all_cases.values())==22
    assert {int(r["slots"]) for r in fixed.values()}=={404955}
    labels={"g1024":1024,"g512":512}
    for name,r in all_cases.items():
        v=r["variant"]
        assert int(r["guard_ns"])==labels.get(v,0)
        eq(min(float(r[f"cpu{i}_ratio"]) for i in range(4)),r["min_ipc"])
        assert int(r["passes"])==int(float(r["min_ipc"])>=.9 and int(r["isp_loss"])==int(r["display_loss"])==0)
        assert 0 < float(r["worst_100us_ipc"]) < .9 <= float(r["min_ipc"])
        eq(r["tiles_s"],(int(r["npu0_tiles"])+int(r["npu1_tiles"]))/0.017)
        a,b,c,d=(int(r["guard_"+k]) for k in ("Triggers","Overrides","FromNpu","OverAging"))
        assert 0<=max(c,d)<=b<=a<=int(r["grants"])<=int(r["slots"])
        if v not in labels:
            assert a==b==c==d==0
        if v=="g1024":
            assert int(r["passes"])==1
        if name in closed:
            assert int(r["npu0_empty_100us"])==int(r["npu1_empty_100us"])==0
        for i in (0,1):
            assert int(r[f"npu{i}_tiles"])>0
            assert float(r[f"npu{i}_max_gap_us"])>=int(r[f"npu{i}_empty_100us"])*100
    for k in ("slots","grants","npu0_tiles","npu1_tiles","isp_loss","display_loss","min_ipc","worst_100us_ipc"):
        eq(fixed["open-f75-original-disabled-regression"][k],fixed["open-f75-original-service4"][k])
        for v in ("g512","g1024"):
            eq(closed[f"closed-f60-original-{v}"][k],closed["closed-f60-original-service4"][k])
    for hz,expected in [(60,21.36),(75,-3.55),(90,-6.51)]:
        a,b=(float(closed[f"closed-f{hz}-original-{v}"]["tiles_s"]) for v in ("g1024","rt"))
        eq(round((a/b-1)*100,2),expected)
    print("Matched 19 fixed-budget and 15 closed-loop records, 22 new; tracked both NPU gaps and guard overrides.")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O, which disables assertions")
    check()
    estimates=rows("timing_estimates.csv")
    assert len(estimates)==54
    for row in estimates:
        model=Timing(int(row["fps"]),int(row["period_cycles"]))
        for k,v in model.row().items():
            eq(row[k],v)
    cross()
    pulse()
    phase()
    guards()


if __name__ == "__main__":
    main()
