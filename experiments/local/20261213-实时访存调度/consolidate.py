"""Normalize only real-feedback runs into the same-load comparison.

Closed-loop case IDs in data/boundary.csv are relative to desktop FinalProject/runs.
Open-loop replays and synthetic estimates are intentionally kept in other files.
"""
from __future__ import annotations

import csv
from collections import Counter
from itertools import product

from audit import DATA, bycase, eq
from build_boundary import build, prepare
from holdout import add_suite

BASE = "media-boundary.public"
FIELDS = "scope,policy,fps,cycles,window_us,min_ipc,worst_slice_ipc,npu0_tiles,npu1_tiles,isp_lost_lines,display_lost_lines,origin".split(",")
OLD = ["rr", "rt", "slack", "slack-npu-rr"]
F = [30,60,75,90,105,120]
C = [800,256,64,16]


def passed(r):
    return float(r["min_ipc"])>=.90 and int(r["isp_lost_lines"])==int(r["display_lost_lines"])==0


def baseline():
    tables = {s: bycase(f"base_{s}.csv") for s in ("screen","long")}
    screen, long = tables.values()
    assert set(screen) == {f"f{f}-c{c}-{p}" for f,c,p in product(F,C,OLD)}
    assert set(long).issubset(screen) and len(long)==24
    assert len(set((r["fps"],r["cycles"]) for r in long.values()))==6
    points=[]
    for s,table in tables.items():
        stat=Counter(r["policy"] for r in table.values() if passed(r))
        assert [stat[p] for p in OLD] == ([8,24,24,24] if s=="screen" else [0,6,5,5]),stat
        for case,r in table.items():
            assert case==f'f{r["fps"]}-c{r["cycles"]}-{r["policy"]}'
            data={k:r[k] for k in FIELDS if k not in ("scope","origin")}
            data.update(scope=s,origin=BASE+("/long/" if s=="long" else "/")+case)
            points.append(data)
    failed={k for k in long if passed(screen[k]) and not passed(long[k])}
    assert failed=={"f30-c16-rr","f60-c16-rr","f75-c16-slack","f75-c16-slack-npu-rr"}
    assert not any(not passed(screen[k]) and passed(long[k]) for k in long)
    for case,b in bycase("closed_loop_9.csv").items():
        r=long[case]
        eq(b["min_ipc"],r["min_ipc"])
        eq(b["worst_slice"],r["worst_slice_ipc"])
        eq(b["isp_loss"],r["isp_lost_lines"])
        eq(b["display_loss"],r["display_lost_lines"])
        eq(b["tiles_s"],(int(r["npu0_tiles"])+int(r["npu1_tiles"]))*1e6/int(r["window_us"]))
    print("96 original screen + 24 original long, all unique, 4 reversals, 9 independent extracts matched.")
    return points


def development(points):
    variants={"service4":"slack","rt":"rt","service6":"service6","g512":"guard512","g1024":"guard1024"}
    for r in bycase("guard_closed.csv").values():
        policy=variants[r["variant"]]
        record=dict(scope="long", policy=policy, fps=r["fps"], cycles="16", window_us="17000",
                    min_ipc=r["min_ipc"],worst_slice_ipc=r["worst_100us_ipc"],
                    npu0_tiles=r["npu0_tiles"],npu1_tiles=r["npu1_tiles"],
                    isp_lost_lines=r["isp_loss"],display_lost_lines=r["display_loss"],origin=r["run"])
        if r["origin"]=="reused":
            match=next(p for p in points if p["scope"]=="long" and p["cycles"]=="16" and p["fps"]==r["fps"] and p["policy"]==policy)
            for key in FIELDS[2:-1]:
                eq(record[key],match[key])
        else:
            assert r["origin"]=="new" and policy not in OLD
            points.append(record)
    assert len(points)==129


def write_boundary(records, default="slack"):
    prepare(records)
    with (DATA / "boundary.csv").open("w",newline="",encoding="utf-8") as out:
        w=csv.DictWriter(out,fieldnames=FIELDS)
        w.writeheader()
        w.writerows(records)
    build(default=default)


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    points=baseline()
    development(points)
    add_suite(points)
    write_boundary(points,default="guard1024")


if __name__ == "__main__":
    main()
