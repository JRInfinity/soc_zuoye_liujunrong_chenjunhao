"""Collate exact performance thresholds, actual actions, clocks and matched effects."""
from fractions import Fraction
from itertools import pairwise
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

from audit_native import clocks,json_data
from native_support import config, csv_rows, table, SCOPE, DMA_REGION, open_raw
from plan import BATCH, BLIND, V41, V42, EPOCH, ONLINE, T, US, historical, mains
from run import official

BASE_FIELDS=tuple(csv_rows(BLIND/"summary.csv")[0])+("input",)
RAW_CORE=tuple(f"cpu{i}_{k}" for i in range(4) for k in ("inst","cycles"))


def run_for(c):
    return historical(c) if c.reuse else official(c)


def relative(path):
    return path.relative_to(BATCH).as_posix() if path.is_relative_to(BATCH) else "../"+path.relative_to(BATCH.parent).as_posix()


def load_case(c):
    run=run_for(c)
    assert run and run.is_dir(),c.name
    meta=json_data(run/"run.json")
    seg=csv_rows(run/"segments_100us.csv")
    clk=clocks(c,run)
    assert (meta["roi_start"],meta["roi_end"])==(EPOCH,EPOCH+40_000*US) and len(seg)==400
    if c.reuse:
        archived=V42 if c.mode=="c3p8" else V41
        row=next(r for r in csv_rows(archived/"summary.csv") if r["case"]==run.parent.name)
        result={f:row[f] for f in ("slots","grants","npu0_tiles","npu1_tiles","isp_loss","display_loss",
                "isp_due","display_due","isp_delivered","display_delivered")}
        result.update({f"npu{i}_max_gap_ps":round(float(row[f"max_gap{i}_us"])*US) if row[f"max_gap{i}_us"] else 0 for i in range(2)})
        for k in ("slots","grants"):
            assert int(row[k])==sum(int(x[f"dma_budget.{k}"]) for x in seg)
        return run,meta,seg,clk,result,row
    result=json_data(run/"audit.json")
    return run,meta,seg,clk,result,None


def exact_ratios(row,base):
    return [Fraction(int(row[f"cpu{i}_inst"])*int(base[f"cpu{i}_cycles"]),
                     int(row[f"cpu{i}_cycles"])*int(base[f"cpu{i}_inst"])) for i in range(4)]


def clocks_audit(c,trace,base,run):
    errors=[]
    same=[]
    rows=[]
    for i in (1,3):
        for a,b in zip(trace[i],base[i],strict=True):
            assert (a[0],a[2])==(b[0],b[2]),(c.name,i,a,b)
            errors.append(a[1]-a[0])
            same.append(abs(a[1]-b[1]))
            rows.append(dict(case=c.name,cpu=i,target=a[0],actual=a[1],state=a[2],offset=a[1]-a[0],
                             baseline=b[1],delta=a[1]-b[1]))
    if not c.reuse:
        table(run/"switch_audit.csv",rows)
    spans=[abs(a[1]-b[1]) for a,b in zip(trace[1],trace[3],strict=True)]
    residual=[abs((a[1]-a[0])-(b[1]-b[0])) for a,b in zip(trace[1],trace[3],strict=True)]
    return dict(case=c.name,input=c.input,cpu1_marks=len(trace[1]),cpu3_marks=len(trace[3]),
        first1_ps=trace[1][1][1],first3_ps=trace[3][1][1],max_error_ps=max(errors),
        max_switch_skew_ps=max(spans),max_switch_delta_vs_baseline_ps=max(same),
        max_residual_skew_ps=max(residual))


def match_hardware(run, base, c):
    one,two=[config(p/"config.ini") for p in (run,base)]
    sections=(*SCOPE,*(f"system.cpu{i}.{part}" for i in range(4) for part in ("icache","dcache","workload")))
    for section in sections:
        a,b=dict(one[section]),dict(two[section])
        if section.endswith(".workload"):
            a.pop("cwd")
            b.pop("cwd")
        if section=="system.dma_budget":
            a.pop("period_cycles")
            b.pop("period_cycles")
        assert a==b,(c.name,section,{k:(a.get(k),b.get(k)) for k in a.keys()|b.keys() if a.get(k)!=b.get(k)})
    geometry=[]
    for r in (run,base):
        with open_raw(r,"simulation.log") as f:
            geometry.append(DMA_REGION.findall(f.read()))
    assert len(geometry[0])==4 and sorted(geometry[0])==sorted(geometry[1]), (c.name,geometry)
    return 1


def action_rows(c,run,meta):
    if c.mode in ("c2","c3p8"):
        fs=meta["feedback"]
        return [(x["tick"],x["next_period_cycles"]-x["period_cycles"]) for x in fs[:-1]
                  if x["next_period_cycles"]!=x["period_cycles"]]
    if c.mode in ONLINE:
        return [(int(r["end"]),int(r["after_period"])-int(r["period_ps"])//1000)
            for r in csv_rows(run/"slot_intervals.csv")
            if int(r["after_period"])!=int(r["period_ps"])//1000]
    return []


def low_result(c, audit, base):
    run,meta,rows,clk,result,old=audit
    base_run,base_meta,ref,base_clk,_,_=base
    assert meta["binaries"]==base_meta["binaries"] and meta["workbegin_ticks"]==base_meta["workbegin_ticks"]
    assert all(meta[k]==base_meta[k] for k in ("roi_start","roi_end","cpu_count","memory_channels","clock_period_ticks",
                "stream_types","dynamic_phase_us","dma_launch_tick"))
    evidence=clocks_audit(c,clk,base_clk,run)
    evidence["paired_config_and_regions"]=match_hardware(run,base_run,c)
    a=sum_counts(rows)
    b=sum_counts(ref)
    ratios=exact_ratios(a,b)
    slices=[]
    low=[]
    empty=[]
    for i,(x,y) in enumerate(zip(rows,ref,strict=True),1):
        assert x["begin_tick"]==y["begin_tick"] and x["end_tick"]==y["end_tick"]
        r=exact_ratios(x,y)
        slices.extend(r)
        low.append(sum(1<<i for i,x in enumerate(r) if x<Fraction(9,10)))
        empty.append(not any(int(x.get(f"cpu{i}_native_misses",x.get(f"cpu{i}_misses",0))) for i in range(4)))
    streak=longest=0
    for v in low:
        streak=streak+1 if v else 0
        longest=max(longest,streak)
    grade=int(min(ratios)>=Fraction(9,10))
    pure=c.mode=="cpu-only"
    actions=action_rows(c,run,meta)
    transitions=0
    phase_rows=[]
    for i,marked in clk.items():
        for j,(target,start,state) in enumerate(marked):
            if target==meta["roi_end"]:
                continue
            next_target,next_actual=(marked[j+1][:2] if j+1<len(marked) else [meta["roi_end"]]*2)
            sign=1 if state=="stream" else -1
            first=next((tick for tick,d in actions if start<=tick<next_actual and sign*d>0),None)
            timely=first is not None and first<next_target
            transitions+=not timely
            phase_rows.append(dict(case=c.name,cpu=i,target=target,actual=start,next_target=next_target,
                next_actual=next_actual,state=state,first_same_direction=first or "",timely=int(timely),
                lag_ps=first-start if first else ""))
    if not c.reuse and actions:
        table(run/"phase_response.csv",phase_rows)
    names=("npu0_tiles","npu1_tiles","isp_due","display_due","isp_delivered","display_delivered",
           "isp_loss","display_loss","slots","grants")
    summary=dict(case=c.name,mode=c.mode,phase_us=c.phase,run=relative(run),base_case=c.input+"-cpu-only",
        base_run=relative(base_run),calibration="4.1-calibration-10ms" if c.seed=="original" else f"cal-{c.seed}",
        roi_start_ps=EPOCH,roi_end_ps=EPOCH+40_000*US,segments=400,
        **a,**{f"base_{k}":v for k,v in b.items()},
        **{f"cpu{i}_ratio":float(v) for i,v in enumerate(ratios)},worst_short=float(min(slices)),
        low_slices=sum(v!=0 for v in low),low_core_slices=sum(v.bit_count() for v in low),longest_low_slices=longest,
        **{k:int(result[k]) for k in names},max_gap0_us="" if pure else int(result["npu0_max_gap_ps"])/US,
        max_gap1_us="" if pure else int(result["npu1_max_gap_ps"])/US,
        up=sum(d>0 for _,d in actions),down=sum(d<0 for _,d in actions),flips=sum(a[1]*b[1]<0 for a,b in pairwise(actions)),
        missing_samples=sum(empty),no_desired_phases=transitions if actions else "",
        first_effective_us=(actions[0][0]-EPOCH)/US if actions else "",cpu_pass=grade,
        max_switch_error_ps=evidence["max_error_ps"],max_switch_skew_ps=evidence["max_switch_skew_ps"],
        max_switch_delta_vs_baseline_ps=evidence["max_switch_delta_vs_baseline_ps"],
        quality_pass="" if pure else int(grade and int(result["isp_loss"])==int(result["display_loss"])==0),
        seed=c.seed,layout=c.layout,hz=c.hz,input=c.input)
    if old is not None:
        for k in ("cpu_pass","quality_pass","low_slices","low_core_slices","worst_short",*names):
            a,b=summary[k],old[k]
            if k=="worst_short":
                assert abs(float(a)-float(b))<1e-13
            else:
                assert str(a)==b,(c.name,k,a,b)
    mask={k:summary[k] for k in ("case","mode","phase_us")}
    mask.update(low_mask="".join(f"{n:x}" for n in low),
                **{k:summary[k] for k in ("seed","layout","hz","input")})
    return summary,mask,evidence


def sum_counts(rows):
    return {k:sum(int(x[k]) for x in rows) for k in RAW_CORE}


def native_tracks(c, meta):
    track={"case":c.name,"period_code":"","levels":"","cores":""}
    assert len(meta["feedback"])==400
    for row in meta["feedback"]:
        eligible=[(v,i) for i,v in enumerate(row["core_wait_ratios"]) if v is not None]
        value,core=max(eligible,key=lambda x:(x[0],-x[1]),default=(None,None))
        code=("M" if value is None else "D" if value<1.05 else "H" if value<=1.12 else "U" if value<=T else "S")
        track["period_code"]+=format((row["period_cycles"]-8)//4,"x")
        track["levels"]+=code
        track["cores"]+=str(core) if core is not None else "-"
    return track


def effect(output):
    def tiles(r):return r["npu0_tiles"]+r["npu1_tiles"]
    def key(r):return r["input"],r["mode"]
    by={key(r):r for r in output}
    contrast=[]
    rankings=[]
    for i in dict.fromkeys(r["input"] for r in output):
        ref=by[i,"fixed24"]
        for full,only in (("p500","q500"),("p1000","q1000"),("p2000","q2000"),("demand","rd"),("hybrid","rh")):
            a,b=by[i,full],by[i,only]
            assert by[i,"cpu-only"]["case"]==a["base_case"]==b["base_case"]==ref["base_case"]
            delta=tiles(a)-tiles(ref)
            cost=tiles(b)-tiles(ref)
            policy=tiles(a)-tiles(b)
            assert delta==cost+policy
            contrast.append(dict(input=i,online=full,cost=only,reference="fixed24",fixed24_tiles=tiles(ref),
                 only_tiles=tiles(b),online_tiles=tiles(a),probe_delta_tiles=cost,control_delta_tiles=policy,total_delta_tiles=delta,
                 probe_delta_low=b["low_slices"]-ref["low_slices"],control_delta_low=a["low_slices"]-b["low_slices"],
                 total_delta_low=a["low_slices"]-ref["low_slices"],baseline_pass=ref["quality_pass"],
                 cost_pass=b["quality_pass"],online_pass=a["quality_pass"]))
        for a in [by[i,m] for m in ("p500","p1000","p2000","demand","hybrid","alert")]:
            for m in ("fixed24","fixed28","fixed32","fixed36","fixed40","c2","c3p8"):
                b=by[i,m]
                both=a["quality_pass"]==b["quality_pass"]==1
                rankings.append(dict(input=i,online=a["mode"],against=b["mode"],online_pass=a["quality_pass"],
                   against_pass=b["quality_pass"],both=int(both),online_tiles=tiles(a),against_tiles=tiles(b),
                   tile_delta=tiles(a)-tiles(b),matched_tile_ratio=tiles(a)/tiles(b) if both and tiles(b) else "",
                   online_short=a["low_slices"],against_short=b["low_slices"]))
    table(BATCH/"effect_decomposition.csv",contrast)
    table(BATCH/"paired_results.csv",rankings)


def hybrid_pairs(sources, stops):
    rows=[]
    for load in dict.fromkeys(r["case"].removesuffix("-hybrid") for r in stops):
        demand=sources[load+"-demand"]
        hybrid=sources[load+"-hybrid"]
        r_d=sources[load+"-rd"]
        r_h=sources[load+"-rh"]
        widths=[int(r["w"]) for r in stops if r["case"]==load+"-hybrid"]
        live=[json_data(x[0]/"control_events.json") for x in (demand,hybrid)]
        keys=lambda e:[(x["t"],x["w"],x["period"],x["valid"],x["pass5"]) for x in e]
        diff_count=sum(x!=y for x,y in zip(demand[2],hybrid[2],strict=True))
        cost_diff=sum(x!=y for x,y in zip(r_d[2],r_h[2],strict=True))
        rows.append(dict(input=load,w20=widths.count(20),w50=widths.count(50),w100=widths.count(100),
                         equal_live_decisions=int(keys(live[0])==keys(live[1])),
                         equal_live_native_segments=400-diff_count,equal_cost_native_segments=400-cost_diff))
    assert len(rows)==10
    table(BATCH/"hybrid_comparison.csv",rows)

def main():
    cases=mains()
    sources={c.name:load_case(c) for c in cases}
    output,masks,tracks,clockset,quality,aliases,controls,hybrid,examples,schedules=[],[],[],[],[],[],[],[],[],[]
    for c in cases:
        base=sources[c.input+"-cpu-only"]
        data=sources[c.name]
        row,mask,clock=low_result(c,data,base)
        output.append(row)
        masks.append(mask)
        clockset.append(clock)
        if c.reuse:
            aliases.append(dict(case=c.name,input=c.input,mode=c.mode,source_case=data[0].parent.name,
                                source=relative(data[0]),baseline=relative(base[0]),run_json_sha256=sha256((data[0]/"run.json").read_bytes()).hexdigest()))
        if c.mode in ("c2","c3p8"):
            tracks.append(native_tracks(c,data[1]))
        res=data[4]
        quality.append(dict(case=c.name,input=c.input,mode=c.mode,origin="reuse" if c.reuse else "new",base_case=row["base_case"],
             segments=400,paired_config_and_regions=clock["paired_config_and_regions"],slots=row["slots"],grants=row["grants"],cpu_exact=1,deadline_match=1,
             transport=1,dram_native=1,slot_max_difference=res.get("max_slot_difference",0),
             same_tick_switch_slots=res.get("same_tick_switch_slots",""),masked_slots=res.get("masked_slots",""),slow_slots=res.get("slow_slots",""),
             short_goal=int(row["low_slices"]<=40),joint_pass=row["quality_pass"],
             npu0_credit_delta=res.get("npu0_unfinished_delta",""),npu1_credit_delta=res.get("npu1_unfinished_delta","")))
        if c.mode in ONLINE:
            log=json_data(data[0]/"control_audit.json")
            controls.append(log["control"])
            hybrid.extend(log["hybrid"])
            examples.extend(log["examples"])
        if c.mode in ("rd","rh"):
            target=BATCH/"schedules"/f"{c.name}.json"
            donor=c.input+("-demand" if c.mode=="rd" else "-hybrid")
            expected=json_data(sources[donor][0]/"control_audit.json")["control"]["schedule"]
            donor_events=[entry.split(":")[:2] for entry in expected.split("|") if entry]
            assert json_data(target)==[[int(x),int(y)] for x,y in donor_events]
            actual_events=json_data(data[0]/"control_events.json")
            assert json_data(target)==[[x["t"],x["w"]] for x in actual_events]
            schedules.append(dict(case=c.name,donor=donor,widths=len(donor_events),
                                  schedule_file=target.relative_to(BATCH).as_posix(),
                                  schedule_sha256=sha256(target.read_bytes()).hexdigest(),same_time_and_width=1))
    assert (len(output),len(masks),len(tracks),len(controls),len(schedules),len(aliases))==(190,190,20,110,20,16)
    table(BATCH/"summary.csv",output,BASE_FIELDS)
    for name,values in (("low_masks",masks),("feedback_tracks",tracks),("condition_clocks",clockset),("condition_audit",quality),
      ("aliases",aliases),("control",controls),("hybrid_stops",hybrid),("probe_examples",examples),("schedule_replay",schedules)):
        table(BATCH/f"{name}.csv",values)
    hybrid_pairs(sources,hybrid)
    effect(output)
    print("PASS 190 paired entries, 20 feedback tracks, 110 intervention records and 20 sealed replays",flush=True)


if __name__=="__main__":
    main()
