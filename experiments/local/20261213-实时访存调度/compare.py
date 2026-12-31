"""Compare only like-for-like feedback runs; never turn a failure into a speedup."""
from __future__ import annotations

import csv
from collections import Counter
from itertools import groupby, combinations

from audit import DATA, rows
from build_boundary import NAMES, STAGES, prepare


def ok(r):
    return r["min"]>=.9 and not r["isp"] and not r["disp"]


def tiles(r):
    return r["n0"]+r["n1"]


def metric(r):
    return dict(pass_cpu=int(r["min"]>=.90),pass_media=int(not r["isp"] and not r["disp"]),
                joint_pass=int(ok(r)),min_ipc_pct=round(100*r["min"],6),worst_100us_pct=round(100*r["sub"],6),
                isp_overflow=r["isp"],display_underflow=r["disp"],npu0_tiles=r["n0"],npu1_tiles=r["n1"],
                tiles_total=tiles(r),tiles_per_sec=round(tiles(r)*1e6/r["us"],6))


def group_key(r):
    return (list(STAGES).index(r["scope"]),r["hz"],r["cy"],r["us"])


def contrasts(data):
    for _,g in groupby(sorted(data,key=group_key),key=group_key):
        policies = {r["p"]:r for r in g}
        for x,y in combinations([n for n in NAMES if n in policies],2):
            a,b = policies[x],policies[y]
            # Keep each pair in one direction. The units are the same for both sides.
            pair = dict(scope=a["scope"],fps=a["hz"],cycles=a["cy"],window_us=a["us"],
                        baseline=x,candidate=y)
            for prefix,r in (("base",a),("test",b)):
                pair.update({f"{prefix}_{k}":v for k,v in metric(r).items()})
            jointly_feasible=ok(a) and ok(b)
            pair["both_pass"]=int(jointly_feasible)
            pair["delta_pct"]=round((tiles(b)/tiles(a)-1)*100,6) if jointly_feasible else ""
            yield pair


def transitions(data):
    for _,g in groupby(sorted(data,key=lambda x:(x["p"],x["hz"],x["cy"],x["us"])),
                        key=lambda x:(x["p"],x["hz"],x["cy"])):
        group=list(g)
        for a,b in zip(group,group[1:]):
            assert a["us"] < b["us"]
            yield dict(policy=a["p"],fps=a["hz"],cycles=a["cy"],from_scope=a["scope"],to_scope=b["scope"],
                       from_us=a["us"],to_us=b["us"],from_pass=int(ok(a)),to_pass=int(ok(b)),
                       pass_to_fail=int(ok(a) and not ok(b)),fail_to_pass=int(not ok(a) and ok(b)),
                       from_isp=a["isp"],to_isp=b["isp"],from_display=a["disp"],to_display=b["disp"])


def write(name,items):
    assert items
    with (DATA/name).open("w",newline="",encoding="utf-8") as out:
        writer=csv.DictWriter(out,fieldnames=list(items[0]))
        writer.writeheader()
        writer.writerows(items)


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    data = prepare(rows("boundary.csv"))
    pairs = list(contrasts(data))
    shifts = list(transitions(data))
    for d in data:
        assert 0 < d["sub"] <= d["min"] and min(d["n0"],d["n1"]) > 0
    for p in pairs:
        assert (p["delta_pct"]!="") == (p["base_joint_pass"]==1 and p["test_joint_pass"]==1)
    assert len(set((p["scope"],p["fps"],p["cycles"],p["baseline"],p["candidate"]) for p in pairs)) == len(pairs)
    for scope in STAGES:
        cases=[d for d in data if d["scope"]==scope]
        if not cases:
            continue
        counts=Counter(d["p"] for d in cases)
        passes=Counter(d["p"] for d in cases if ok(d))
        print(scope," ".join(f"{p} {passes[p]}/{counts[p]}" for p in NAMES if counts[p]))
        print(f"  minimum whole-window CPU {min(d['min'] for d in cases):.4%}, "
              f"minimum slice {min(d['sub'] for d in cases):.4%}.")
        select=[p for p in pairs if p["scope"]==scope and p["candidate"]=="guard1024" and p["baseline"]=="rt"]
        a=[p["delta_pct"] for p in select if p["both_pass"]]
        if a:
            print(f"  guard vs RT: {len(a)} jointly passing out of {len(select)}, "
                  f"win/tie/loss={sum(x>0 for x in a)}/{a.count(0)}/{sum(x<0 for x in a)}.")
    write("pairwise.csv",pairs)
    write("window_transitions.csv",shifts)
    print(f"Exported {len(pairs)} same-load pairs and {len(shifts)} adjacent-window comparisons.")
    for q in shifts:
        if q["pass_to_fail"] or q["fail_to_pass"]:
            print(f"  flip: {q['policy']} {q['fps']} Hz x {q['cycles']}, "
                  f"{q['from_us']} to {q['to_us']} us, pass={q['from_pass']} to {q['to_pass']}.")


if __name__ == "__main__":
    main()
