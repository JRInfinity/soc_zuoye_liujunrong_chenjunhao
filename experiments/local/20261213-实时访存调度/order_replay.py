"""Recompute same-traffic effects and conservation from the arbiter replays.

Each row is one observed window. The first 17 ms of a 34 ms replay is not
counted as a second execution. The two axes are frozen feedback history and
the DMA arbiter currently making decisions.
"""
from __future__ import annotations

import itertools
from collections import defaultdict

from audit import bycase, eq, rows
from compare import write

RT, G = "rt", "guard1024"
SOURCES = ("npu0","npu1","isp","display")
QUOTA = 4 + 16


def n(r):
    return int(r["npu0_tiles"])+int(r["npu1_tiles"])


def credits(r):
    return int(r["npu0_requests"])+int(r["npu1_requests"])-QUOTA*n(r)


def pass_pair(a,b):
    return int(a["passes"]) and int(b["passes"])


def check_row(r, f, c, us):
    p,t = r["policy"],r["track"]
    assert p in (RT,G) and t in (RT,G)
    assert r["case"] == f"f{f}-c{c}-{p}-on-{t}"
    assert int(r["window_us"])==us
    assert 0<=float(r["worst_slice_ipc"])<=float(r["min_ipc"])
    assert int(r["passes"])==int(float(r["min_ipc"])>=.9 and int(r["isp_loss"])==int(r["display_loss"])==0)
    assert 0<=int(r["guard_overrides"])<=int(r["grants"])<=int(r["slots"])
    assert p==G or not int(r["guard_overrides"])
    issued=[int(r[s+"_requests"]) for s in SOURCES]
    assert min(issued)>0 and sum(issued)==int(r["grants"]),r["case"]
    assert min(int(r["npu0_tiles"]),int(r["npu1_tiles"]))>0


def check_diagonal(r, closed):
    for a,b in (("min_ipc","min_ipc"),("worst_slice_ipc","worst_slice_ipc"),("npu0_tiles","npu0_tiles"),
                ("npu1_tiles","npu1_tiles"),("isp_loss","isp_lost_lines"),("display_loss","display_lost_lines"),
                ("guard_overrides","guard_overrides"),("passes","passes")):
        eq(r[a],closed[b])


def compare_pair(x,y,common,t):
    assert x["track"]==y["track"]==t and x["policy"]==RT and y["policy"]==G
    slots=int(x["slots"])
    eq(slots,y["slots"])
    idle_x=slots-int(x["grants"])
    idle_y=slots-int(y["grants"])
    extra_media=sum(int(y[k+"_requests"])-int(x[k+"_requests"]) for k in ("isp","display"))
    delta_credit=credits(y)-credits(x)
    delta=n(y)-n(x)
    assert (idle_x-idle_y)-extra_media-delta_credit == QUOTA*delta
    good=pass_pair(x,y)
    return dict(**common,track=t,slots=slots,delta_idle=idle_y-idle_x,delta_isp_display_requests=extra_media,
                rt_unfinished_delta=credits(x),guard_unfinished_delta=credits(y),
                delta_unfinished=delta_credit,delta_tiles=delta,both_pass=good,
                delta_pct=round((n(y)/n(x)-1)*100,6) if good else "")


def check():
    groups=defaultdict(dict)
    counter=0
    for file,c,us in (("order_17.csv",16,17000),("order_34.csv",16,34000),("order_75_256.csv",256,17000)):
        bykey=bycase(file)
        loadset = {75} if c==256 else {60,75,90,105}
        assert {int(row["fps"]) for row in bykey.values()}==loadset and len(bykey)==4*len(loadset)
        stage="multi" if us==34000 else "long"
        closed=bycase("holdout_"+stage+".csv")
        for r in bykey.values():
            f=int(r["fps"])
            check_row(r,f,c,us)
            t,p=r["track"],r["policy"]
            groups[f,c,us][t,p]=r
            if t==p:
                check_diagonal(r,closed[f"{stage}-f{f}-c{c}-{p}"])
                counter+=1
    assert len(groups)==9 and counter==18
    effects,account=[],[]
    for (f,c,us),group in sorted(groups.items(),key=lambda k:(k[0][2],k[0][0],k[0][1])):
        assert set(group)==set(itertools.product((RT,G),repeat=2))
        a,b,e,d=(group[x] for x in [(RT,RT),(RT,G),(G,RT),(G,G)])
        common=dict(fps=f,cycles=c,window_us=us)
        account.extend((compare_pair(a,b,common,RT),compare_pair(e,d,common,G)))
        one,two,three,four=n(b)-n(a),n(d)-n(b),n(e)-n(a),n(d)-n(e)
        assert one+two==three+four==n(d)-n(a)
        row = dict(**common, rt_on_rt=n(a),guard_on_rt=n(b),rt_on_guard=n(e),guard_on_guard=n(d),
                   diagonal_delta=n(d)-n(a), direct_on_rt_track=one,track_given_guard=two,track_given_rt=three,
                   direct_on_guard_track=four,interaction=four-one,rt_track_pass_pair=pass_pair(a,b),
                   guard_track_pass_pair=pass_pair(e,d),diagonal_pass_pair=pass_pair(a,d),
                   all_four_pass=int(all(int(r["passes"]) for r in (a,b,e,d))))
        effects.append(row)
        print(f"{us:5}us {f:3}Hz {c:3} cycles   {n(a)} {n(b)} {n(e)} {n(d)}   "
              f"passes {''.join(str(r['passes']) for r in (a,b,e,d))}   "
              f"direct {one:+d}/{four:+d}   total {n(d)-n(a):+d}.")
    original={(int(d["fps"]),int(d["cycles"]),int(d["window_us"])):d for d in rows("order_remote_decomposition.csv")}
    assert len(original)==len(effects)
    for r in effects:
        d=original[r["fps"],r["cycles"],r["window_us"]]
        for k in ("rt_on_rt","guard_on_rt","rt_on_guard","guard_on_guard","diagonal_delta","interaction"):
            eq(r[k],d[k])
        for k,h in (("direct_on_rt_track","direct_rt_track"),("track_given_guard","track_under_guard"),
                    ("track_given_rt","track_under_rt"),("direct_on_guard_track","direct_guard_track"),
                    ("diagonal_pass_pair","joint_diagonal")):
            eq(r[k],d[h])
    full=bycase("order_diagonal.csv")
    assert set(full)=={f"f{f}-c16-{p}-on-{p}" for f,p in itertools.product((60,75,90,105),(RT,G))}
    for d in full.values():
        assert [int(d[k]) for k in ("matched_slices","absolute_fields","initial_and_final_match","matched_17ms_slices")]==[340,61,1,170]
    write("order_effects.csv",effects)
    write("order_accounting.csv",account)
    print("20 distinct replays, 16 shorter prefixes, 18 diagonal observations and 18 fixed-budget comparisons checked.")
    return effects,account


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    check()
