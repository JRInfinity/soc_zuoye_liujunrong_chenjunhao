"""Audit every run and compare live controls and old-trajectory signals."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from itertools import groupby
import json
from pathlib import Path

from audit_probe import (CORE, STEP, US, audit_one, config, csv_rows, diff,
                         exact_ratio_preserved, get_snapshots, table)
from run_probe import BATCH, REFERENCE, official, plan

A=BATCH.parent/"4.3A"
D=BATCH.parent/"4.2D"
T=5.349676061813812
PHASES=(5000,500,100)
MODES=("c2","c3p8","c3ref")
ORIGIN100=A/"runs/regression-p100-c2/attempt-01"


def delta_counts(path):
    rows=csv_rows(path/"probe_l1d_coarse.csv")
    assert len(rows)==1600
    series=[]
    for offset in range(0,len(rows),4):
        segment=rows[offset:offset+4]
        assert [(int(r["slice"]),int(r["cpu"])) for r in segment]==[
            (offset//4+1,cpu) for cpu in range(4)]
        counters=[dict(miss=int(r["native_misses"]),targets=int(r["targets"]),
                       cross=int(r["cross_targets"]),wait=int(r["target_ticks"]),
                       cross_wait=int(r["cross_ticks"])) for r in segment]
        assert all(int(r["native_miss_ticks"])==c["wait"] for c,r in zip(counters,segment))
        series.append(counters)
    return series


def signal(group,denominator,means):
    ratios=[r["wait"]/r[denominator]/means[cpu] if r[denominator] else None
            for cpu,r in enumerate(group)]
    top=max((v for v in ratios if v is not None),default=None)
    return ratios,top,ratios.index(top) if top is not None else None


def level(maximum,threshold):
    if maximum is None:
        return "M"
    if maximum<1.05:
        return "D"
    if maximum<=1.12:
        return "H"
    return "S" if maximum>threshold else "U"


def track_old(audits):
    refs={int(p["owner_phase_us"]): official(next(c for c in plan() if c.name==r["case"]))
          for r,p in audits if r["kind"]=="regression"}
    refs[100]=ORIGIN100
    cal=csv_rows(BATCH/"calibration.csv")
    old_mean=[float(r["native_mean_ps"]) for r in cal]
    new_mean=[float(r["target_mean_ps"]) for r in cal]
    counters,flips,core_totals,ref_receipts, signals_all = ([] for _ in range(5))
    for phase in PHASES:
        path=refs[phase]
        meta=json.loads((path/"run.json").read_text())
        old_root=REFERENCE/"runs"/f"p{phase}-c2"/"attempt-01"
        old=json.loads((old_root/"run.json").read_text())
        receipt=json.loads((path/"audit.json").read_text())["result"]
        assert meta["feedback"]==old["feedback"] and meta["calibration_wait_ps"]==old_mean
        assert receipt["original_slices_matched"]==400 and meta["roi_start"]==25_000_000_000
        ref_receipts.append(dict(phase_us=phase,reference=f"p{phase}-c2",
             origin="reused_4.3A" if phase==100 else "4.2M_live_native",
             run=path.relative_to(BATCH.parent).as_posix(),matched_segments=400,
             compared_native_keys=receipt["native_keys_compared"],feedback_equal=1,
             slots=receipt["slots"],grants=receipt["grants"],npu0_tiles=receipt["npu0_tiles"],
             npu1_tiles=receipt["npu1_tiles"],isp_loss=receipt["isp_loss"],display_loss=receipt["display_loss"]))
        families=defaultdict(list)
        by_core=[[] for _ in range(4)]
        for idx,group in enumerate(delta_counts(path),1):
            for i,g in enumerate(group):
                counters.append(dict(phase_us=phase,idx=idx,cpu=i,**g))
                by_core[i].append(g)
            ratios,top,cpu=signal(group,"miss",old_mean)
            same,top_same,core_same=signal(group,"targets",old_mean)
            matched,top_matched,core_matched=signal(group,"targets",new_mean)
            assert ratios==meta["feedback"][idx-1]["core_wait_ratios"],(phase,idx,ratios)
            lead=group[cpu] if cpu is not None else None
            old_level,new_same,new_cal=(level(x,T) for x in (top,top_same,top_matched))
            record=dict(phase_us=phase,idx=idx,actionable=int(idx<400),
                  old_level=old_level,matched_old_cal_level=new_same,matched_new_cal_level=new_cal,
                  old_max=top,matched_old_cal_max=top_same,matched_new_cal_max=top_matched,
                  old_dominant=cpu,matched_old_cal_dominant=core_same,matched_new_cal_dominant=core_matched,
                  priority_miss=lead["miss"] if lead else None,priority_targets=lead["targets"] if lead else None,
                  priority_cross=lead["cross"] if lead else None,priority_wait=lead["wait"] if lead else None,
                  priority_cross_wait=lead["cross_wait"] if lead else None,
                  old_dominant_cross_majority=int(bool(lead and 2*lead["cross_wait"]>lead["wait"])),
                  old_dominant_cross_target_majority=int(bool(lead and 2*lead["cross"]>lead["targets"])),
                  old_dominant_no_matching_targets=int(bool(lead and not lead["targets"])),
                  zero_native_miss_positive_wait_cores=sum(g["miss"]==0 and g["wait"]>0 for g in group),
                  zero_targets_with_native_miss_cores=sum(g["targets"]==0 and g["miss"]>0 for g in group))
            for i in range(4):
                record.update({f"native_c{i}":ratios[i], f"matched_old_cal_c{i}":same[i],
                               f"matched_new_cal_c{i}":matched[i]})
            signals_all.append(record)
            families["full"].append(record)
            if idx<400:
                families["actionable"].append(record)
        for core,series in enumerate(by_core):
            core_totals.append(dict(phase_us=phase,cpu=core,segments=len(series),
                 miss=sum(x["miss"] for x in series),targets=sum(x["targets"] for x in series),
                 wait=sum(x["wait"] for x in series),strict_cross=sum(x["cross"] for x in series),
                 strict_cross_wait=sum(x["cross_wait"] for x in series),
                 mismatch_slices=sum(x["targets"]!=x["miss"] for x in series),
                 miss_zero_wait_positive=sum(x["miss"]==0 and x["wait"]>0 for x in series),
                 target_zero_miss_positive=sum(x["targets"]==0 and x["miss"]>0 for x in series),
                 target_zero_wait_positive=sum(x["targets"]==0 and x["wait"]>0 for x in series),
                 strict_cross_wait_majority=sum(2*x["cross_wait"]>x["wait"] for x in series)))
        for scope,items in families.items():
            severe=[r for r in items if r["old_level"]=="S"]
            flips.append(dict(phase_us=phase,scope=scope,segments=len(items),
                 old_gt112=sum(r["old_level"] in ("U","S") for r in items),
                 old_severe=len(severe),
                 remain_severe_old_cal=sum(r["matched_old_cal_level"]=="S" for r in severe),
                 remain_severe_new_cal=sum(r["matched_new_cal_level"]=="S" for r in severe),
                 any_new_severe_old_cal=sum(r["matched_old_cal_level"]=="S" for r in items),
                 any_new_severe_new_cal=sum(r["matched_new_cal_level"]=="S" for r in items),
                 old_severe_cross_wait_majority=sum(r["old_dominant_cross_majority"] for r in severe),
                 old_severe_cross_target_majority=sum(r["old_dominant_cross_target_majority"] for r in severe),
                 old_severe_matched_dominant_missing=sum(r["old_dominant_no_matching_targets"] for r in severe),
                 old_severe_all_matched_missing=sum(r["matched_new_cal_level"]=="M" for r in severe),
                 old_severe_miss0_wait_cores=sum(r["zero_native_miss_positive_wait_cores"] for r in severe),
                 dominant_flip_old_cal=sum(r["old_dominant"]!=r["matched_old_cal_dominant"] for r in items),
                 dominant_flip_new_cal=sum(r["old_dominant"]!=r["matched_new_cal_dominant"] for r in items),
                 max_value_changed_old_cal=sum(r["old_max"]!=r["matched_old_cal_max"] for r in items),
                 max_value_changed_new_cal=sum(r["old_max"]!=r["matched_new_cal_max"] for r in items),
                 level_flip_old_cal=sum(r["old_level"]!=r["matched_old_cal_level"] for r in items),
                 level_flip_new_cal=sum(r["old_level"]!=r["matched_new_cal_level"] for r in items),
                 miss0_wait_cores=sum(r["zero_native_miss_positive_wait_cores"] for r in items),
                 target0_miss_cores=sum(r["zero_targets_with_native_miss_cores"] for r in items)))
    all_actionable=[r for r in flips if r["scope"]=="actionable"]
    assert sum(r["old_gt112"] for r in all_actionable)==434
    assert sum(r["old_severe"] for r in all_actionable)==43
    known=next(r for r in counters if (r["phase_us"],r["idx"],r["cpu"])==(100,151,3))
    assert tuple(known[k] for k in ("miss","targets","cross","wait","cross_wait"))==(2,10,8,1684000,1436000)
    table(BATCH/"counters.csv",counters)
    table(BATCH/"mismatch_by_core.csv",core_totals)
    table(BATCH/"signal_flips.csv",flips)
    table(BATCH/"old_signal_segments.csv",signals_all)
    table(BATCH/"regression.csv",ref_receipts)
    table(BATCH/"slice151.csv",[known | {k:v for k,v in next(
        r for r in signals_all if (r["phase_us"],r["idx"])==(100,151)).items()
        if k not in ("phase_us","idx")}])
    return flips


def marks(path):
    with (path/"switches.tsv").open(newline="") as f:
        entries=list(csv.DictReader(f,delimiter="\t"))
    return {(int(r["phase_index"]),int(r["cpu"])):tuple(int(r[k]) for k in (
             "target_tick","actual_tick","error_ps")) for r in entries}


def old_baseline(phase,run,meta):
    name=f"p{phase}-cpu-only"
    path=REFERENCE/"runs"/name/"attempt-01"
    ref=json.loads((path/"run.json").read_text())
    for k in ("workbegin_ticks","binaries","roi_start","roi_end","stream_types","dynamic_phase_us",
              "dynamic_epoch_ns","clock_period_ticks","cpu_count","npu_count"):
        assert meta[k]==ref[k],(run,k)
    base_cfg=config(path/"config.ini")
    run_cfg=config(run/"config.ini")
    for i in range(4):
        for suffix in (".icache",".dcache",".workload"):
            section=f"system.cpu{i}{suffix}"
            same_base={k:v for k,v in base_cfg[section].items() if k!="cwd"}
            same_run={k:v for k,v in run_cfg[section].items() if k!="cwd"}
            assert same_run==same_base,(section,name)
    for sec in ("system.clk_domain","system.mem_ctrl","system.mem_ctrl.dram",
                "system.membus","system.l2cache","system.npu0","system.npu1",
                "system.stream0","system.stream1","system.dma_budget"):
        assert dict(run_cfg[sec])==dict(base_cfg[sec]),(run,sec)
    return name,path


def matched_result(case,result):
    run=official(case)
    meta=json.loads((run/"run.json").read_text())
    phase=meta["dynamic_phase_us"]
    name,base=old_baseline(phase,run,meta)
    actual=csv_rows(run/"probe_coarse.csv")
    baseline=csv_rows(base/"segments_100us.csv")
    assert len(actual)==len(baseline)==400
    raw=delta_counts(run)
    ratio_values=[]
    mask=[]
    matches=[]
    response=[]
    for idx,(a,b,feedback,l1d) in enumerate(zip(actual,baseline,meta["feedback"],raw,strict=True),1):
        assert int(a["begin"])==int(b["begin_tick"])
        assert int(a["end"])==int(b["end_tick"])==feedback["tick"]
        ratio=[]
        bits=0
        for i in range(4):
            inst,cycles,bi,bc=(int(d[f"cpu{i}_{key}"]) for d in (a,b) for key in ("inst","cycles"))
            assert min(inst,cycles,bi,bc)>0 and cycles==bc==100000
            ratio.append(inst*bc/(bi*cycles))
            bits|=(int(not exact_ratio_preserved(inst,cycles,bi,bc))<<i)
        mask.append(format(bits,"x"))
        ratio_values.extend(ratio)
        matches.append(dict(case=case.name,idx=idx,begin_tick=a["begin"],end_tick=a["end"],
              base_case=name,period_cycles=feedback["period_cycles"],next_period_cycles=feedback["next_period_cycles"],
              decision=feedback["decision"],fast=int(feedback["fast"]),streak=feedback["streak"],
              requested_step=feedback["requested_step"],clipped=int(feedback["clipped"]),
              applied=int(feedback["applied"]),delta=feedback["applied_delta"],
              first_pending_slot=feedback["first_pending_slot"],
              dominant=feedback["dominant"],max_wait=feedback["max_wait"],low_mask=mask[-1],
              **{k:int(a[k]) for k in ("slots","grants","npu0_tiles","npu1_tiles")},
              **{f"cpu{i}_{k}":int(a[f"cpu{i}_{k}"]) for i in range(4) for k in ("inst","cycles")},
              **{f"base_cpu{i}_{k}":int(b[f"cpu{i}_{k}"]) for i in range(4) for k in ("inst","cycles")},
              **{f"cpu{i}_ratio":v for i,v in enumerate(ratio)},
              **{f"cpu{i}_wait_ratio":v for i,v in enumerate(feedback["core_wait_ratios"])},
              **{f"cpu{i}_{k}":v for i,r in enumerate(l1d) for k,v in r.items()}))
    oldmarks,newmarks=marks(base),marks(run)
    assert set(oldmarks)==set(newmarks)
    for key in oldmarks:
        assert oldmarks[key][0]==newmarks[key][0]
    for j in range(40000//phase):
        actions=[r for r in matches if (r["idx"]-1)//(phase//100)==j and r["delta"]]
        sign=1 if j%2 else -1
        desired=[r for r in actions if sign*r["delta"]>0]
        response.append(dict(case=case.name,phase_us=phase,phase_index=j,state="stream" if sign==1 else "compute",
                   planned_start_tick=newmarks[j,1][0],cpu1_start_tick=newmarks[j,1][1],
                   cpu3_start_tick=newmarks[j,3][1],
                   first_action_tick=actions[0]["end_tick"] if actions else "",
                   first_desired_tick=desired[0]["end_tick"] if desired else "",no_desired=int(not desired),
                   strictly_same_phase=int(bool(desired) and int(desired[0]["end_tick"]) < newmarks[j,1][0]+phase*US)))
    controls=[f["applied_delta"] for f in meta["feedback"] if f["applied_delta"]]
    counts={f"cpu{i}_{k}":result[f"cpu{i}_{k}"] for i in range(4) for k in ("inst","cycles")}
    denominators={f"base_cpu{i}_{k}":sum(int(r[f"cpu{i}_{k}"]) for r in baseline)
                  for i in range(4) for k in ("inst","cycles")}
    for key,n in counts.items():
        assert sum(r[key] for r in matches)==n
    for key,n in denominators.items():
        assert sum(r[key] for r in matches)==n
    kept=[counts[f"cpu{i}_inst"]*denominators[f"base_cpu{i}_cycles"]/
          (denominators[f"base_cpu{i}_inst"]*counts[f"cpu{i}_cycles"]) for i in range(4)]
    hard=all(exact_ratio_preserved(counts[f"cpu{i}_inst"],counts[f"cpu{i}_cycles"],
                                  denominators[f"base_cpu{i}_inst"],denominators[f"base_cpu{i}_cycles"])
             for i in range(4))
    longest=max((sum(1 for _ in run_mask) for low,run_mask in groupby(mask,key=lambda c:c!="0") if low),default=0)
    summary=dict(case=case.name,mode=case.mode,phase_us=phase,run=run.relative_to(BATCH).as_posix(),
                 base_case=name,base_run=base.relative_to(BATCH.parent).as_posix(),calibration="m-calibration",
                 roi_start_ps=meta["roi_start"],roi_end_ps=meta["roi_end"],segments=400,
                 **counts,**denominators,**{f"cpu{i}_ratio":v for i,v in enumerate(kept)},
                 worst_short=min(ratio_values),low_slices=sum(x!="0" for x in mask),
                 low_core_slices=sum(int(x,16).bit_count() for x in mask),longest_low_slices=longest,
                 npu0_tiles=result["npu0_tiles"],npu1_tiles=result["npu1_tiles"],
                 max_gap0_us=result["npu0_max_gap_ps"]/US,max_gap1_us=result["npu1_max_gap_ps"]/US,
                 **{k:result[k] for k in ("isp_loss","display_loss","isp_due","display_due","isp_delivered",
                                          "display_delivered","slots","grants")},
                 up=sum(v>0 for v in controls),down=sum(v<0 for v in controls),
                 flips=sum((v>0)!=(w>0) for v,w in zip(controls,controls[1:])),
                 missing_samples=sum(f["max_wait"] is None for f in meta["feedback"]),
                 no_desired_phases=sum(r["no_desired"] for r in response),
                 first_effective_us=next(((f["tick"]-meta["roi_start"])/US for f in meta["feedback"] if f["applied_delta"]),""),
                 cpu_pass=int(hard),max_switch_error_ps=max(m[2] for m in newmarks.values()),
                 max_switch_skew_ps=max(abs(newmarks[j,1][1]-newmarks[j,3][1]) for j in range(40000//phase)),
                 max_switch_delta_vs_baseline_ps=max(abs(newmarks[k][1]-oldmarks[k][1]) for k in newmarks),
                 quality_pass=int(hard and result["isp_loss"]==result["display_loss"]==0))
    canonical=list(csv_rows(REFERENCE/"summary.csv")[0])
    assert set(summary)==set(canonical),(set(summary)-set(canonical),set(canonical)-set(summary))
    summary={k:summary[k] for k in canonical}
    table(run/"matched_segments.csv",matches)
    table(run/"phase_response.csv",response)
    threshold=1.3 if case.mode=="c3ref" else T
    track=dict(case=case.name,
               period_code="".join(format((r["period_cycles"]-8)//4,"x") for r in meta["feedback"]),
               levels="".join(level(r["max_wait"],threshold) for r in meta["feedback"]),
               cores="".join(str(r["dominant"]) if r["dominant"] is not None else "-" for r in meta["feedback"]))
    assert all(len(track[k])==400 for k in ("period_code","levels","cores"))
    mask_row=dict(case=case.name,mode=case.mode,phase_us=phase,low_mask="".join(mask))
    motion=dict(case=case.name,phase_us=phase,mode=case.mode,
                fast=int(sum(r["fast"] for r in meta["feedback"])),
                fast_applied=sum(r["fast"] and r["applied_delta"]>0 for r in meta["feedback"]),
                clipped_actions=sum(r["applied"] and r["clipped"] for r in meta["feedback"]),
                high_without_confirmation=sum(r["decision"]=="unconfirmed" for r in meta["feedback"]),
                missing=summary["missing_samples"],changes=summary["up"]+summary["down"],
                up4=controls.count(4),up8=controls.count(8),down4=controls.count(-4),
                final_requested=meta["feedback"][-1]["requested_step"],final_applied=meta["feedback"][-1]["applied_delta"])
    return summary,mask_row,track,motion


def comparisons(rows):
    old={r["case"]:r for source in (REFERENCE,D) for r in csv_rows(source/"summary.csv")}
    output=[]
    for r in rows:
        phase,mode=r["phase_us"],r["mode"]
        native=f"p{phase}-c2" if mode=="c2" else f"p{phase}-s100-{mode}"
        for key in [native,*(f"p{phase}-fixed{p}" for p in (24,28,32,36,40))]:
            ref=old[key]
            assert ref["base_case"]==r["base_case"]
            for i in range(4):
                for keytype in ("inst","cycles"):
                    k=f"base_cpu{i}_{keytype}"
                    assert r[k]==int(ref[k]),(r,ref,k)
            a=sum(int(r[f"npu{i}_tiles"]) for i in (0,1))
            b=sum(int(ref[f"npu{i}_tiles"]) for i in (0,1))
            passed=int(ref["quality_pass"])
            output.append(dict(case=r["case"],reference=key,phase_us=phase,mode=mode,
                       joint=r["quality_pass"],reference_joint=passed,
                       low=r["low_slices"],reference_low=ref["low_slices"],
                       min_ipc=min(r[f"cpu{i}_ratio"] for i in range(4)),
                       reference_min_ipc=min(float(ref[f"cpu{i}_ratio"]) for i in range(4)),
                       npu_tiles=a,reference_npu_tiles=b,slots=r["slots"],reference_slots=ref["slots"],
                       delta_tiles=a-b,paired_tile_ratio=a/b if r["quality_pass"] and passed and b else ""))
    return output


def main():
    arg=argparse.ArgumentParser()
    arg.add_argument("--jobs",type=int,default=4)
    arg.add_argument("--old-only",action="store_true")
    opts=arg.parse_args()
    cases=[c for c in plan() if not opts.old_only or c.kind!="matched"]
    with ProcessPoolExecutor(max_workers=opts.jobs) as pool:
        audits=list(pool.map(audit_one,cases))
    track_old(audits)
    table(BATCH/"phase_driver.csv",[p for _,p in audits])
    table(BATCH/"conservation.csv",[r for r,_ in audits])
    if opts.old_only:
        return
    runs={r["case"]:r for r,_ in audits}
    summary,masks,tracks,motion=zip(*(matched_result(c,runs[c.name]) for c in cases if c.kind=="matched"),strict=True)
    for name,rows in (("summary",summary),("low_masks",masks),("feedback_tracks",tracks),("actions",motion),
                      ("comparisons",comparisons(summary))):
        table(BATCH/f"{name}.csv",rows)

if __name__=="__main__":
    main()
