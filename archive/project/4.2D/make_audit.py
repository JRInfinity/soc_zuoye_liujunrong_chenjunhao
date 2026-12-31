
"""Build the 4.2D audit from 4.1 physical accounting and independent native-sample checks."""
import difflib
from prepare import DIR, SOURCE

original = (SOURCE/"audit.py").read_text()
modified = original
def replace(a,b):
    global modified
    if modified.count(a)!=1:
        raise ValueError(a)
    modified = modified.replace(a,b)

replace('from prepare import DIR, PROJECT, OLD, EPOCH_NS, digest','''from prepare import DIR, PROJECT, OLD, EPOCH_NS, T, digest, source_run
from sample_metrics import controls, predict_slots''')
replace('from media_order_cross_metrics import point_metrics, same_cpu_pair, snapshots','''import media_order_cross_metrics as order_metrics
from media_order_cross_metrics import MATCH, point_metrics, same_cpu_pair, snapshots''')
replace('def points(run):','def native_points(run):')
replace('    count=info(run)["roi_slices"]','    data=info(run)\n    count=data["roi_slices"]\n    stride=data.get("snapshot_us",100)*1_000_000')
replace('            for match in line_pattern.finditer(buffer):','            for match in line_pattern.finditer(buffer):')
replace('    check(list(records)==list(range(STEP,(count+1)*STEP,STEP)),f"Incomplete snapshots {run}")','''    check(list(records)==list(range(stride,(count+1)*stride,stride)),f"Incomplete snapshots {run}")
    extra = scan(MATCH)
    for tick, state in records.items():
        state.update(extra[tick])''')
# MATCH anchors consume a preceding newline and groups remain key/integer.
replace('def cfg(run):','''@lru_cache(maxsize=8)
def points(run):
    native = native_points(run)
    return native[1::2] if info(run).get("snapshot_us",100)==50 else native

order_metrics.blocks = points

def cfg(run):''')
replace('    run=latest("calibration")','    run=source_run("calibration")')
replace('val["run"]=str(run.relative_to(DIR))','val["run"]=str(run.relative_to(PROJECT))')
replace('    case,mode,phase,slices=entry','    case,mode,phase,sample_us=entry\n    slices=400')
replace('    base_case="probe-cpu" if case.startswith("probe-") else f"p{phase}-cpu-only"\n    base=latest(base_case)','''    base_case=f"p{phase}-cpu-only" if sample_us==100 else f"p{phase}-s{sample_us}-cpu-only"
    base=source_run(base_case) if sample_us==100 else latest(base_case)''')
replace('    live=mode in ("c1","c2")','    live=mode!="cpu-only"')
replace('meta["roi_slices"]==slices and','meta["roi_slices"]==(800 if sample_us==50 else 400) and')
replace('len(meta["feedback"])==slices if live','len(meta["feedback"])==40000//sample_us if live')
replace('    streak=0\n    aud=[]','''    raw_native, ref_native = native_points(run), native_points(base)
    sample_rows=controls(raw_native, ref_native, meta, mode, phase, sample_us, means, CPU, CORES, exact_low)
    if pure:
        historical = source_run(f"p{phase}-cpu-only")
        historical_points=points(historical)
        differences=[(i,k) for i,(a,b) in enumerate(zip(raw,historical_points,strict=True),1)
                     for k in CPU.values() if a.get(k,0)!=b.get(k,0)]
        first=differences[0] if differences else ("","")
        marker_match=int(digest(run/"switches.tsv")==digest(historical/"switches.tsv"))
        table(run/"baseline_audit.csv",[dict(case=case,source=f"4.1/p{phase}-cpu-only",sample_us=sample_us,
                    snapshots_native=len(raw_native),slices_checked=400,cpu_keys=len(CPU),different_values=len(differences),
                    first_diff_slice=first[0],first_diff_key=first[1],markers_identical=marker_match,paired_to_new_base=1)])
    native_stride = meta["snapshot_us"]
    sub_per_control=sample_us//native_stride
    native_periods=[r["period"] for r in sample_rows for _ in range(sub_per_control)]
    coarse_ratio=100//native_stride
    native_schedule=list(predict_slots(native_periods, native_stride, meta))
    control_by_tick={r["end_tick"]:r for r in sample_rows}
    native_deltas=list(integer_deltas([{k:r.get(k,0) for k in (*CPU.values(),*ACTIVITY)} for r in raw_native]))
    for row,native,real in zip(native_schedule,raw_native,native_deltas,strict=True):
        row.update({k.removeprefix("system."):v for k,v in real.items()})
        if live:
            check(row["expected_slots"]==row["dma_budget.slots"],(case,row))
            check(row["dma_budget.grants"]==sum(row[f"{s}.newRequests"] for s in ("npu0","npu1","stream0","stream1"))
                  and row["dma_budget.grants"]<=row["dma_budget.slots"],(case,row))
    aud=[]''')
start=modified.index('        ratios=[fields')
end=modified.index('        nominal=', start)
modified=modified[:start]+'''        ratios=[fields[f"{c}_wait_ticks"]/fields[f"{c}_misses"]/b if fields[f"{c}_misses"] else None
                for c,b in zip(CORES,means,strict=True)]
        valid=[(v,-j) for j,v in enumerate(ratios) if v is not None]
        top,negative=max(valid) if valid else (None,None)
        dominant=-negative if negative is not None else None
        signal="M" if top is None else "U" if top>1.12 else "D" if top<1.05 else "H"
        last_control=control_by_tick.get(meta["roi_start"]+i*STEP)
        native_index=(i-1)*coarse_ratio
        period=native_periods[native_index]
        next_period=last_control["next_period"] if last_control else period
        delta=last_control["applied_delta"] if last_control else 0
        streak=last_control["streak"] if last_control else ""
'''+modified[end:]
replace('filtered=int(live and signal=="U" and streak<confirm),\n                        clamped=int(live and ((signal=="D" and period==8) or (signal=="U" and streak>=confirm and period==68))),',
        '''filtered=last_control["filtered"] if last_control else "", clamped=last_control["clamped"] if last_control else "",
                        native_periods="|".join(map(str,native_periods[native_index:native_index+coarse_ratio])),''')
replace('        period=next_period\n    periods=','    periods=')
replace('    if pure:\n        check(not any(raw[-1]', '''    if live:
        for name in GAPS:
            progress=[r[name] for r in raw_native]
            check(all(0<=a<=b for a,b in zip(progress,progress[1:])) and progress[-1]<=40_000_000_000,(case,name))
    if pure:
        check(not any(raw[-1]''')
replace('        schedule=list(opportunities(periods,dict(meta,workbegin=meta["dma_launch_tick"])))','''        schedule=[dict(slice=i+1,period_cycles=periods[i],
                       expected_slots=sum(s["expected_slots"] for s in native_schedule[i*coarse_ratio:(i+1)*coarse_ratio]))
                  for i in range(len(periods))]''')
replace('        transport_slices(transport,proof,run)','''        transport_slices(transport,proof,run)
        transport_slices(native_schedule,proof,run)''')
replace('        losses=miss_rows(run,case,configuration,meta,aud,periods)','        losses=miss_rows(run,case,configuration,meta,native_schedule,native_periods)')
replace('            for r in aud:\n                current=asof(r["end_tick"])','            for r in native_schedule:\n                current=asof(r["end_tick"])')
replace('    table(run/"segments_100us.csv",aud)','''    table(run/"control_samples.csv",sample_rows)
    table(run/"snapshot_intervals.csv",native_schedule)
    table(run/"segments_100us.csv",aud)
    table(run/"snapshots_native.csv",[dict(end_tick=meta["roi_start"]+(i+1)*native_stride*1_000_000,**r)
                                     for i,r in enumerate(raw_native)])''')
replace('    table(run/"requestors_100us.csv",traffic)','''    table(run/"requestors_100us.csv",traffic)
    for name in cum_fields:
        check(sum(r[name] for r in raw_delta)==raw[-1][name],(case,name))
    for key in (*ACTIVITY,*CPU.values()):
        check(sum(r[key] for r in native_deltas)==raw[-1].get(key,0),(case,key))
    if native_stride!=100:
        native_traffic=[]
        for i,d in enumerate(integer_deltas([{k:r[k] for k in cum_fields} for r in raw_native]),1):
            callers=requestors(d)
            physical=actual_stats(d,64)
            for key in ("rd_accepted_bursts","wr_accepted_bursts","rd_latency_ticks"):
                check(sum(values[key] for values in callers.values())==physical[key],(case,i,key))
            for short,direction in (("rd","read"),("wr","write")):
                combined=sum(values[f"{short}_payload_bytes"] for values in callers.values())
                check(combined<=physical[f"{direction}_bytes"],(case,i,short))
                eliminated=physical["rd_forwarded"] if short=="rd" else physical["wr_merged"]
                samples,_=queue_samples(d,short+"QLenPdf")
                check(samples==physical[f"{short}_accepted_bursts"]-eliminated,(case,i,short,samples))
            for name,counts in sorted(callers.items()):
                if any(counts.values()):
                    native_traffic.append(dict(slice=i,requestor=name,**counts))
        table(run/"requestors_native.csv",native_traffic)''')
start=modified.index('        actions=[r for r in matching')
end=modified.index('    table(run/"phase_response.csv"', start)
modified=modified[:start]+'''        target=int(sw["target_tick"])
        deadline=target+phase*1_000_000
        activities=[r for r in sample_rows if r["applied_delta"] and target<r["end_tick"]<=deadline]
        desired=[r for r in activities if r["applied_delta"]*sign>0]
        timely=[r for r in desired if r["end_tick"]<deadline]
        entry_step=next((r["applied_delta"] for r in sample_rows if r["end_tick"]==target),0)
        responses.append(dict(case=case,phase_us=phase,sample_us=sample_us,**sw,
                              previous_action_at_boundary=entry_step, previous_action_matches_new=int(entry_step*sign>0), previous_action_matches_old=int(entry_step*sign<0),
                              first_action_tick=activities[0]["end_tick"] if activities else "",
                              first_desired_tick=desired[0]["end_tick"] if desired else "",no_desired=int(not timely),
                              first_desired_delay_ps=desired[0]["end_tick"]-target if desired else "",
                              desired_at_next_boundary=int(bool(desired) and desired[0]["end_tick"]==deadline),
                              applied_in_same_phase=int(bool(timely)),
                              timely_after_both_markers=int(any(r["end_tick"]>max(int(sw["cpu1_tick"]),int(sw["cpu3_tick"])) for r in timely)),
                              up=sum(r["applied_delta"]>0 for r in activities),down=sum(r["applied_delta"]<0 for r in activities),
                              low_slices=sum(r["low_mask"]!="0" for r in matching),
                              npu0_tiles=sum(r["npu0.completedTiles"] for r in matching),
                              npu1_tiles=sum(r["npu1.completedTiles"] for r in matching)))
'''+modified[end:]
replace('    active=[r["applied_delta"] for r in aud if r["applied_delta"]]','    active=[r["applied_delta"] for r in sample_rows if r["applied_delta"]]')
replace('base_run=str(base.relative_to(DIR)),calibration="calibration-10ms"','base_run=str(base.relative_to(PROJECT)),calibration="4.1-calibration-10ms"')
replace('flips=sum(a!=b for a,b in zip(active,active[1:])),','flips=sum(a*b<0 for a,b in zip(active,active[1:])),')
replace('missing_samples=sum(r["max_wait"] is None for r in aud)','missing_samples=sum(r["max_wait"] is None for r in sample_rows)')
replace('for r in aud if r["applied_delta"]),"")','for r in sample_rows if r["applied_delta"]),"")')
replace('    summary["quality_pass"]=', '    summary["sample_us"]=sample_us\n    summary["quality_pass"]=')
replace('    return summary,proof,mask,governor if live else None,phase_summaries(case,phase,aud),responses',
        '    return summary,proof,mask,governor if live and sample_us==100 else None,phase_summaries(case,phase,aud),responses')
modified=modified[:modified.index('\ndef receipts():')]
(DIR/"audit.py").write_text(modified)
(DIR/"audit.diff").write_text("".join(difflib.unified_diff(
    original.splitlines(True),modified.splitlines(True),fromfile="4.1/audit.py",tofile="4.2D/audit.py")))
