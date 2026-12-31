"""Independent reconstruction of every online decision from archived counters."""
from fractions import Fraction
import json
from hashlib import sha256
from pathlib import Path

from audit_native import clocks, points, json_data
from native_support import table, residual, drain
from plan import BATCH,EPOCH,US,LIVE,REPLAY,WIDTHS,thresholds
from run import official

LIMIT=40_000
G=10
NORMAL_WIDTH=50


def cpu_delta(a,b):
    return [{k:x[k]-y[k] for k in x} for x,y in zip(b["cpu"],a["cpu"],strict=True)]


def wait_info(a,b,means):
    d=cpu_delta(a,b)
    ratios=[c["native_miss_ticks"]/c["native_misses"]/m if c["native_misses"] else None
            for c,m in zip(d,means,strict=True)]
    hi=max((x for x in ratios if x is not None),default=None)
    qualify=[i for i in range(4) if ratios[i] is not None and d[i]["targets"]>=32]
    owner=min(qualify,key=lambda i:(-ratios[i],i),default=-1)
    return hi is not None and hi>1.12,owner,ratios


def phase_states(marked,lo,hi,target_times=False):
    left,right=EPOCH+lo*US,EPOCH+hi*US
    states=[]
    for i in (1,3):
        rows=[(a,a,s) if target_times else (a,t,s) for a,t,s in marked[i]]
        state=next((s for _,t,s in reversed(rows) if t<=left),"await")
        states.append("/".join([state]+[s for _,t,s in rows if left<t<right]))
    return "|".join(states)


def reconstruct(case):
    run=official(case)
    rows={(p["tick"]-EPOCH)//US:p for p in points(run)}
    mode=case.mode
    actual=json_data(run/"control_events.json")
    assert list(rows)[0]==0 and list(rows)[-1]==LIMIT
    means=[]
    highs={}
    trig_info={}
    adaptive=mode in LIVE
    hybrid_mode=adaptive and mode not in WIDTHS
    stop_targets=thresholds()[mode] if hybrid_mode else None
    if adaptive:
        means=[r["wait_ps"]/r["misses"] for r in json_data(BATCH/f"cal-{case.seed}.json")]
        for t in range(100,LIMIT+1,100):
            signal,core,ratios=wait_info(rows[t-100],rows[t],means)
            highs[t]=int(signal)
            trig_info[t]=(core,ratios)
            if t<LIMIT:
                assert rows[t]["trigger"]==[int(signal),core,ratios],(case.name,t)
    replay_path=BATCH/"schedules"/f"{case.name}.json"
    replay=json_data(replay_path) if mode in REPLAY else []
    replay_by_t=dict(replay)
    assert len(replay)==len(replay_by_t)
    starts=[]
    if mode.startswith(("p","q")):
        starts=[t for t in range(100,LIMIT,int(mode[1:])) if t+G+NORMAL_WIDTH<=LIMIT]
    elif adaptive:
        cooldown=0
        bound=G+100
        for t in range(100,LIMIT,100):
            if t>=cooldown and highs[t] and t+bound<=LIMIT:
                starts.append(t)
                cooldown=t+1000
    else:
        starts=list(replay_by_t)
    assert len(actual)==len(starts) and [d["t"] for d in actual]==starts,case.name

    actions={0:(0,24)}
    metrics=[]
    hybrid=[]
    examples=[]
    detail=[]
    marked=clocks(case,run)
    for idx,(t,data) in enumerate(zip(starts,actual,strict=True)):
        if mode=="alert":
            assert data==dict(t=t,w=0,period=32,valid=0,pass5=0,target_cpu=-1,residual=None)
            actions[t]=(0,32)
            actions[t+1000]=(0,24)
            metrics.append((t,0,32,0,0,0))
            continue
        a=rows[t]
        atg=rows[t+G]
        res=[]
        for i in (0,1):
            v=residual(atg,i)
            res.append([*v[:4],*v[6:]])
        remains=int(any(y for x in res for y in x))
        assert data["residual"]==res,(case.name,t,res,data)
        target=trig_info[t][0] if adaptive else -1
        assert data["target_cpu"]==target
        width=WIDTHS.get(mode,NORMAL_WIDTH)
        counter={}
        if hybrid_mode:
            for width in (20,50,100):
                point=rows[t+G+width]
                trial=point["cpu"][target]["targets"]-atg["cpu"][target]["targets"] if target>=0 else None
                counter[str(width)]=trial
                if trial is not None and trial>=stop_targets:
                    break
            hybrid.append(dict(case=case.name,t=t,cpu=target,
                               **{f"count{w}":counter.get(str(w),"") for w in (20,50,100)},w=width))
        if mode in REPLAY:
            width=replay_by_t[t]
        assert width==data["w"] and counter==data["counts"]
        end=t+G+width
        before=cpu_delta(rows[t-width],a)
        after=cpu_delta(atg,rows[end])
        rows_per_core=[]
        eligible=[]
        qualifying=[]
        for i,(x,y) in enumerate(zip(before,after,strict=True)):
            pi,ai,pc,ac,pn,an=(x["inst"],y["inst"],x["cycles"],y["cycles"],x["targets"],y["targets"])
            rows_per_core.append([pi,ai,pc,ac,pn,an])
            if min(pi,ai)>0 and min(pn,an)>=32:
                assert pc==ac==width*1000
                value=Fraction(ai-pi,ai)
                eligible.append((i,value))
                if value>=Fraction(1,20):
                    qualifying.append(i)
            if adaptive and idx<5:
                examples.append(dict(case=case.name,t=t,cpu=i,w=width,pre_i=pi,post_i=ai,pre_n=pn,post_n=an))
        valid=sum(1<<i for i,_ in eligible)
        pass5=sum(1<<i for i in qualifying)
        winner=min(eligible,key=lambda x:(-x[1],x[0]))[0] if eligible else -1
        period=32 if qualifying and (mode.startswith("p") or adaptive) else 24
        assert (data["valid"],data["pass5"],data["winner"],data["period"],data["counts_per_core"])==(
                 valid,pass5,winner,period,rows_per_core)
        actions[t]=(3,24)
        actions[end]=(0,period)
        if adaptive:
            actions[t+1000]=(0,24)
        metrics.append((t,width,period,valid,pass5,remains))
        draining=[rows[x] for x in rows if t<=x<=end]
        tails={}
        for i in range(2):
            at_start=residual(a,i)
            at_g=residual(atg,i)
            stats=drain(draining,i,True)
            tails.update({f"npu{i}_{k}":v for k,v in stats.items()})
            for tag,v in (("start",at_start),("g",at_g)):
                tails.update({f"npu{i}_{tag}_{k}":y for k,y in zip(
                    ("inflight","retained","rd_pending","wr_pending","rd_column_ps","wr_column_ps","rd_data_ps","wr_data_ps"),v,strict=True)})
        lag={}
        for cpu in (1,3):
            previous=max((actual for _,actual,_ in marked[cpu] if actual<=a["tick"]),default=None)
            lag[f"cpu{cpu}_since_switch_ps"]=a["tick"]-previous if previous is not None else ""
        cooldown_end=(min(t+1000,LIMIT) if adaptive else
                      min(t+int(mode[1:]),LIMIT) if mode.startswith(("p","q")) else "")
        gate_a=a["gate"]
        gate_b=rows[end]["gate"]
        detail.append(dict(case=case.name,t=t,w=width,period=period,target=target,valid=valid,pass5=pass5,
            residual=remains,pre_phase=phase_states(marked,t-width,t),
            during_phase=phase_states(marked,t+G,end),nominal_pre_phase=phase_states(marked,t-width,t,True),
            nominal_during_phase=phase_states(marked,t+G,end,True),cooldown_end_us=cooldown_end,
            before_ps=a["tick"],effective_ps=atg["tick"],**lag,
            end_ps=rows[end]["tick"],slots=gate_b["slots"]-gate_a["slots"],
            remaining_grants=gate_b["grants"]-gate_a["grants"],
            gate_idle=gate_b["gate_idle"]-gate_a["gate_idle"],next_slot_at_t=gate_a["next_slot"],
            next_slot_at_end=gate_b["next_slot"],npu0_last_data_tail_ps=res[0][-1],npu1_last_data_tail_ps=res[1][-1],**tails))
    key_actions={k:v for k,v in actions.items() if k<LIMIT}
    assert all(t in rows for t in key_actions), (case.name,sorted(set(key_actions)-rows.keys()))
    state=(0,24)
    for t,p in rows.items():
        assert (p["gate"]["mask"],p["gate"]["period"])==state,(case.name,t,state,p["gate"])
        state=key_actions.get(t,state)
        assert (p["after"][0],p["after_period"])==state and p["after"][1]==0,(case.name,t,state,p["after"])
    summary=json_data(run/"audit.json")
    meta=json_data(run/"run.json")
    assert meta["probe_width_us"]==WIDTHS.get(mode,50)
    assert meta["probe_stop_targets"]==(stop_targets if hybrid_mode else 320)
    # Count each trigger producing a nonzero residence, even if two adjoining
    # alert cooldowns keep the setting at 32 across their common boundary.
    starts32=[t+G+w if w else t for t,w,period,*_ in metrics if period==32 and (t+G+w if w else t)<LIMIT]
    display_metrics=metrics if adaptive else [
        (t,w,p,0,0,res) for t,w,p,_,_,res in metrics]
    out=dict(case=case.name,input=case.input,mode=mode,g=G,w=NORMAL_WIDTH,starts=len(starts),
       on32=len(starts32),masked_us=summary["masked_ps"]//US,slow_us=summary["slow_ps"]//US,
       blocked=summary["blocked"],n0=summary["grant0"],n1=summary["grant1"],
       residual=sum(r[-1] for r in metrics),
       invalid=sum(v==0 for _,w,_,v,_,_ in metrics if w and adaptive),
       highs="".join(str(highs[t]) for t in sorted(highs)),
       schedule="|".join(":".join(map(str,m)) for m in display_metrics))
    assert summary["masked_ps"]//US==sum(G+w for _,w,*_ in metrics if w)
    if starts32:
        eligible_time=[(t if mode=="alert" else t+G+w,
              min(LIMIT,t+(int(mode[1:]) if mode.startswith("p") else 1000))) for
              t,w,p,_,_,_ in metrics if p==32 and (t+G+w if w else t)<LIMIT]
        assert sum(stop-begin for begin,stop in eligible_time)==out["slow_us"]
    else:
        assert not out["slow_us"]
    if detail:
        table(run/"pulses.csv",detail)
    if adaptive:
        target=BATCH/"schedules"/f"{case.input}-r{case.mode}.json"
        target.parent.mkdir(exist_ok=True)
        value=json.dumps([[m[0],m[1]] for m in metrics],separators=(",",":"))+"\n"
        if target.exists():
            assert target.read_text()==value,(case.name,"previous sealed replay differs")
        else:
            scratch=target.with_suffix(".tmp")
            scratch.write_text(value)
            scratch.replace(target)
    (run/"control_audit.json").write_text(json.dumps(dict(control=out,hybrid=hybrid,examples=examples),indent=2)+"\n")
    print(f"{case.name}: {len(starts)} validated starts, {out['on32']} with 32, {out['residual']} tails at g",flush=True)
    return out,hybrid,examples
