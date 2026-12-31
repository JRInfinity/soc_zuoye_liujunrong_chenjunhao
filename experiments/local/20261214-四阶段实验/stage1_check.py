"""Cross-check desktop exports against the frozen pre-run plan, independently."""
from auditlib import keyed,read,write,tiles,check_run,compare,passed,eq,gap
from itertools import product

R,G,S="rt","guard1024","slack4"
PHASES=("original","half")


def amount(r,window):
    pre=int(r["pre_npu0"])+int(r["pre_npu1"])
    return {"first17":pre,"last17":tiles(r)-pre,"full":tiles(r)}[window]


def decompose(t,phase,window):
    rr,gr,rg,gg=[amount(t[phase,tr,pol],window) for tr,pol in product((R,G),repeat=2)]
    diag=gg-rr
    order_r,order_g=gr-rr,gg-rg
    tape_r,tape_g=rg-rr,gg-gr
    assert diag==order_r+tape_g==tape_r+order_g
    assert order_g-order_r==tape_g-tape_r
    # Average the two paths only as an accounting identity, not a structural causal model.
    return dict(phase=phase,window=window,RT_on_RT=rr,G_on_RT=gr,RT_on_G=rg,G_on_G=gg,
                diagonal_G_minus_RT=diag,order_on_RT=order_r,order_on_G=order_g,
                tape_for_RT=tape_r,tape_for_G=tape_g,interaction=order_g-order_r,
                mean_order_tiles=(order_r+order_g)/2,mean_tape_tiles=(tape_r+tape_g)/2)


def analyze():
    plan=keyed("reference/first_batch.csv")
    historical=keyed("reference/phase_holdout.csv")
    more=keyed("reference/phase_devices.csv")
    jobs=keyed("s1_results.csv")
    starts=keyed("s1_initial.csv")
    diag=keyed("s1_diagonal.csv")
    transport=keyed("s1_conservation.csv")
    reported=keyed("s1_decomposition.csv",("phase","window"))
    assert len(plan)==14 and plan.keys()==jobs.keys()==starts.keys()==transport.keys()
    assert len(diag)==4 and len(reported)==6
    orig={}
    grid={}
    components=[]
    for name,r in jobs.items():
        step,ph,tr,pol=name[0],r["phase"],r["track"],r["policy"]
        p=plan[name]
        assert (step,ph)==(p["stage"],p["phase"])
        assert name==f"{step}-{ph}-{tr}"+("-to-" if step!="D" else "-")+pol
        assert (ph,tr,pol) not in grid
        grid[ph,tr,pol]=r
        check_run(r)
        assert 0<=int(r['guard_overrides'])<=int(r["grants"])
        assert pol==G or not int(r["guard_overrides"])
        initial={k:v for k,v in starts[name].items() if k not in ("case","track","policy","phase")}
        assert initial==orig.setdefault((ph,pol),initial)
        if step!="D":
            src=p["track_source"]
            assert src==f"f75-c256-{ph}-{tr}"
            assert p["expected_slots"]==r["slots"] and r["pre_slots"]==more[src]["pre_slots"]
        if step=="A":
            d=diag[name]
            assert int(d["core_fields"])>=61 and int(d["fields_with_gap"])>=63 and int(d["intervals"])==340
            assert d["exit_code"]=="0" and d["expected_slots"]==d["actual_slots"]==r["slots"]
            assert all(int(d[k])==1 for k in d if k.endswith("_match"))
            old={**historical[src],**more[src]}
            for k in set(old)&set(r)-{"case","phase","track","policy","stage"}:
                eq(r[k],old[k],tol=1e-10)
        a=transport[name]
        assert int(a["intervals"])==340 and int(a["isp_deadlines"])==int(a["display_deadlines"])==2754
        assert a["retry_inflight_match"]==a["window_boundary_match"]=="1"
        assert a["slots"]==r["slots"] and a["grants"]==r["grants"]
        idle=int(a["idle"])
        assert idle+int(r["grants"])==int(r["slots"])
        video=int(a["isp_requests"])+int(a["display_requests"])
        credit=[]
        for i in (0,1):
            x=int(a[f"npu{i}_requests"])-20*int(r[f"npu{i}_tiles"])
            assert x==int(a[f"npu{i}_unfinished_credit_delta"])
            credit.append(x)
        assert sum(credit)==int(a['npu_credit_delta'])
        assert 20*tiles(r)+sum(credit)+video+idle==int(r["slots"])
        components.append(dict(case=name,slots=r["slots"],idle=idle,video_requests=video,
                               unfinished_delta=sum(credit),completed_requests=20*tiles(r),
                               tiles=tiles(r),gap_us=gap(r),passes=int(passed(r))))
    assert len(orig)==6
    failed={k for k,r in jobs.items() if not passed(r)}
    miss=keyed('s1_losses.csv',('case','window'))
    assert set(miss)==set(product(failed,('full','first17','last17')))
    for k in failed:
        for device in ('isp','display'):
            field=device+'_loss'
            n=int(miss[k,'full'][field])
            assert n==int(jobs[k][field])==int(miss[k,'first17'][field])+int(miss[k,'last17'][field])
            assert int(miss[k,'first17'][field])==int(jobs[k]["pre_"+field])
    sg=read("s1_half_guard.csv")
    assert len(sg)==3
    for t in sg:
        a,b=(jobs[t[k]] for k in ('slack4_case','guard_case'))
        assert a["phase"]==b["phase"]=="half" and a["policy"]==S and b["policy"]==G
        assert t['slices']=='340' and t['all_nontrigger_counters_match']=='1'
        assert int(b["guard_overrides"])==0
        for k in set(a)-{"case","track","policy","phase"}:eq(a[k],b[k])
    diffs=[]
    paths=[]
    pairs=[]
    for ph in PHASES:
        for win in ("full","first17","last17"):
            a=decompose(grid,ph,win)
            for k in set(a)&set(reported[ph,win])-{"window","phase"}:
                eq(a[k],reported[ph,win][k])
            paths.append(a)
        for lhs,rhs in ((R,G),(S,G),(R,S)):
            for k,x in orig[ph,lhs].items():
                y=orig[ph,rhs][k]
                if x!=y:diffs.append(dict(phase=ph,source=lhs,target=rhs,field=k,before=x,after=y))
        def pair(kind,a,b):
            pairs.append(dict(phase=ph,kind=kind,**compare(grid[(ph,)+a],grid[(ph,)+b])))
        for tr in (R,G):
            pair("order_"+tr,(tr,R),(tr,G))
            pair("guard_"+tr,(tr,S),(tr,G))
            pair("liveS_"+tr,(tr,S),("live",S))
        for pol in (R,G,S):pair("track_"+pol,(R,pol),(G,pol))
        pair("diagonal",(R,R),(G,G))
        pair("G_vs_liveS",("live",S),(G,G))
        pair("liveS_vs_RT",(R,R),("live",S))
    write("s1_accounting.csv",components)
    write("s1_paths.csv",paths)
    write("s1_pairs.csv",pairs)
    if diffs:write("s1_initial_diffs.csv",diffs)
    print("Stage 1, simulated and meets criteria:",len(jobs),sum(map(passed,jobs.values())),
          "initial state differences:",len(diffs))
    for a in paths:
        if a["window"]=="full":
            print(a["phase"],"delta ",a["diagonal_G_minus_RT"],"order",a["mean_order_tiles"],"track",a["mean_tape_tiles"])
    return grid


if __name__=="__main__":
    if not __debug__:raise RuntimeError("Run without -O")
    analyze()
