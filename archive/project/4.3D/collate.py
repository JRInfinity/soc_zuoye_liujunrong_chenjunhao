"""Read audited raw cases and frozen references without mutating source runs."""
import csv
import gzip
from hashlib import sha256
import json

from audit_native import clocks, json_data, points
from campaign import events, schedule_bytes
from native_support import csv_rows, table
from plan import BATCH, C43, INPUTS, LIVE, REPLAY, WIDTHS, alias_map, frozen, mains
from summarize import low_result, relative
from run import official

def data(case, path):
    return (path, json_data(path / "run.json"), csv_rows(path / "segments_100us.csv"),
            clocks(case, path), json_data(path / "audit.json") if (path / "audit.json").exists() else {}, None)

def case_refs():
    return {r["case"]:r for r in csv_rows(C43 / "summary.csv")}

def eq_event(groups):
    keys = ("t","w","period","winner","valid","pass5","counts_per_core","residual")
    return [tuple(row[key] for key in keys) for row in groups]

def fine_diff(a, b):
    # Observation-point lists need not match. Use exactly 401 shared hard snapshots.
    ra = [p for p in points(a) if p["hard"]]
    rb = [p for p in points(b) if p["hard"]]
    assert len(ra) == len(rb) == 401
    keys = ("tick","cpu","npu","stream","gate","memory_header","source","bank","evict","after","after_period")
    assert all(set(keys) <= r.keys() for r in (*ra,*rb))
    return [dict(segment=i, fields="|".join(k for k in keys if x[k]!=y[k]))
            for i,(x,y) in enumerate(zip(ra,rb,strict=True)) if any(x[k]!=y[k] for k in keys)]

def compare_equivalent(case, run, peer_case, peer, width):
    a,b = (csv_rows(path / "segments_100us.csv") for path in (run,peer))
    assert len(a)==len(b)==400 and a[0].keys()==b[0].keys()
    diff=[i for i,(x,y) in enumerate(zip(a,b,strict=True),1) if x!=y]
    cpu=[i for i in diff if any(a[i-1][k]!=b[i-1][k] for k in a[0] if k.startswith("cpu"))]
    device=[i for i in diff if any(a[i-1][k]!=b[i-1][k] for k in a[0] if k.startswith(("npu","stream","dma_budget")))]
    different=fine_diff(run,peer)
    with gzip.open(run/"dram_sources_100us.csv.gz","rt") as f, gzip.open(peer/"dram_sources_100us.csv.gz","rt") as g:
        ar,br=list(csv.DictReader(f)),list(csv.DictReader(g))
    assert len(ar)==len(br) and ar[0].keys()==br[0].keys()
    dram=0
    for x,y in zip(ar,br,strict=True):
        x.pop("case",None)
        y.pop("case",None)
        dram+=x!=y
    ma,mb=(json_data(p/"run.json") for p in (run,peer))
    fields=("roi_start","roi_end","workbegin_ticks","stream_start","stream_end","binaries","npu_start_ticks")
    assert all(k in ma and k in mb for k in fields)
    ae,be=(json_data(p/"control_events.json") for p in (run,peer))
    actions=eq_event(ae)==eq_event(be)
    same_switches=(run/"switches.tsv").read_bytes()==(peer/"switches.tsv").read_bytes()
    terminal=sorted(set(dict(events(run))) ^ set(dict(events(peer))))
    first=different[0] if different else {}
    row=dict(case=case,reference=peer_case,width_us=width,segments=400,native_diff_slices=len(diff),
        cpu_diff_slices=len(cpu),device_diff_slices=len(device),hard_diff_points=len(different),
        dram_diff_rows=dram,decisions_match=int(actions),switches_match=int(same_switches),
        endpoints_match=int(all(ma[k]==mb[k] for k in fields)),same_schedule=int(events(run)==events(peer)),
        roi_terminal_only=int(bool(terminal) and min(terminal)>=39_890),
        schedule_start_delta="|".join(map(str,terminal)),
        first_difference_slice=first.get("segment",""),first_difference_fields=first.get("fields",""))
    if row["same_schedule"] and not (row["roi_terminal_only"]):
        assert not (diff or different or dram) and actions and same_switches and row["endpoints_match"],row
    return row

def catalog():
    old=case_refs()
    keys=("quality_pass","cpu0_ratio","cpu1_ratio","cpu2_ratio","cpu3_ratio","low_slices","npu0_tiles","npu1_tiles",
          "isp_loss","display_loss","slots","grants")
    refs=[]
    for load in INPUTS:
        for mode in ("cpu-only","fixed24","fixed28","fixed32","fixed36","fixed40","hybrid"):
            name=f"{load}-{mode}"
            refs.append(dict(case=name,input=load,mode=mode,run=relative(frozen(name)),
                             reference_kind="hybrid320" if mode=="hybrid" else mode,
                             **{key:old[name][key] for key in keys}))
    return refs

def main():
    lookup=case_refs()
    baselines={}
    aliases=alias_map()
    result=[]; masks=[]; controls=[]; stops=[]; examples=[]; replay_rows=[]; equivalent=[]; clocks_rows=[]; quality=[]
    sources={}
    for case in mains():
        if case.kind=="baseline":
            base=frozen(case.name)
            baselines[case.input]=data(case,base)
            row=dict(lookup[case.name])
            row.update(run=relative(base),base_run=relative(base))
            result.append(row)
            frozen_masks={r["case"]:r for r in csv_rows(C43/"low_masks.csv")}
            masks.append(frozen_masks[case.name])
            continue
        run=(BATCH / aliases[case.name]["path"]).resolve() if case.name in aliases else official(case)
        assert run and run.is_dir(),case.name
        sources[case.name]=run
        current=data(case,run)
        result_row,mask,clock_row=low_result(case,current,baselines[case.input])
        result.append(result_row)
        masks.append(mask)
        clocks_rows.append(clock_row)
        audit=current[4]
        quality.append(dict(case=case.name,origin="reuse" if case.reuse else "new",base_case=result_row["base_case"],
            native_slices=len(current[2]),clock_markers_match=1,paired_config_and_regions=clock_row["paired_config_and_regions"],
            max_slot_difference=audit["max_slot_difference"],slots=audit["slots"],grants=audit["grants"],
            **{key:audit[key] for key in ("npu0_requests","npu1_requests","isp_requests","display_requests",
                 "npu0_unfinished_delta","npu1_unfinished_delta","isp_due","display_due",
                 "same_tick_switch_slots","grant_retry_inflight","mem_queue_continuity","tile_boundary")},
            joint_pass=result_row["quality_pass"],short_goal=int(result_row["low_slices"]<=40)))
        control=json_data(run/"control_audit.json")
        controls.append(control["control"]|dict(case=case.name,mode=case.mode,w=WIDTHS.get(case.mode.removeprefix("r"),50)))
        if case.kind=="online":
            stops.extend(control["hybrid"])
            examples.extend(control["examples"])
        else:
            donor=f"{case.input}-{case.mode[1:]}"
            path=BATCH/"schedules"/f"{case.name}.json"
            schedule=path.read_bytes()
            assert schedule==schedule_bytes(events(run))==schedule_bytes(events(sources[donor]))
            assert int(controls[-1]["slow_us"])==0 and int(controls[-1]["on32"])==0
            replay_rows.append(dict(case=case.name,donor=donor,actual_run=relative(run),starts=len(events(run)),
                schedule_sha256=sha256(schedule).hexdigest(),same_schedule=1,no32=1,reuse=int(case.reuse)))
    assert len(result)==len(masks)==52 and len(controls)==48
    width_histogram=[]
    for load in INPUTS:
        for mode in LIVE:
            name=f"{load}-{mode}"
            run=sources[name]
            widths=[w for _,w in events(run)]
            width_histogram.append(dict(case=name,input=load,mode=mode,starts=len(widths),
                 w20=widths.count(20),w50=widths.count(50),w100=widths.count(100)))
            if mode not in ("u20","u100") and len(set(widths))==1:
                width=widths[0]
                other=f"{load}-{'hybrid' if width==50 else 'u'+str(width)}"
                equivalent.append(compare_equivalent(name,run,other,sources.get(other) or frozen(other),width))
    assert sum(r["w20"] for r in width_histogram if r["mode"] in ("h96","h1024","he","hl"))>0
    assert sum(r["w100"] for r in width_histogram if r["mode"] in ("h96","h1024","he","hl"))>0
    by={r["case"]:r for r in result}
    effects=[]
    for item in replay_rows:
        name=item["donor"]
        online=by[name]
        cost=by[item["case"]]
        fixed=lookup[f'{online["input"]}-fixed24']
        tiles=lambda row: int(row["npu0_tiles"])+int(row["npu1_tiles"])
        total=tiles(online)-tiles(fixed)
        probe=tiles(cost)-tiles(fixed)
        adjustment=tiles(online)-tiles(cost)
        assert total==probe+adjustment
        effects.append(dict(case=name,cost=item["case"],reference=fixed["case"],online_tiles=tiles(online),
            replay_tiles=tiles(cost),fixed24_tiles=tiles(fixed),probe_delta_tiles=probe,
            adjustment_delta_tiles=adjustment,total_delta_tiles=total,
            online_low=online["low_slices"],replay_low=cost["low_slices"],fixed24_low=fixed["low_slices"],
            both_joint_pass=int(str(online["quality_pass"])==str(cost["quality_pass"])=="1"),
            both_short_goal=int(online["low_slices"]<=40 and cost["low_slices"]<=40)))
    comparisons=[]
    for online in (r for r in result if r["mode"] in LIVE):
        for mode in ("fixed28","hybrid"):
            reference=lookup[f'{online["input"]}-{mode}']
            both=int(str(online["quality_pass"])==str(reference["quality_pass"])=="1")
            a,b=(sum(int(r[f"npu{i}_tiles"]) for i in range(2)) for r in (online,reference))
            comparisons.append(dict(case=online["case"],input=online["input"],mode=online["mode"],
                reference=reference["case"],online_tiles=a,reference_tiles=b,delta_tiles=a-b,
                low_delta=int(online["low_slices"])-int(reference["low_slices"]),both_joint_pass=both,
                throughput_ratio=a/b if both and b else ""))
    calibration=[]
    for seed in ("original","c","d"):
        path=C43/f"cal-{seed}.json"
        for row in json_data(path):
            assert row["wait_ps"]/row["misses"]==row["mean_wait_ps"]
            assert row["seed"]==seed
            calibration.append(row | dict(source=relative(path)))
    original_calibration=csv_rows(C43/"calibration.csv")
    assert len(calibration)==len(original_calibration)==12
    assert all(str(a[k])==b[k] for a,b in zip(calibration,original_calibration,strict=True) for k in b)
    refs=catalog()
    alias_rows=[dict(case=r["case"],donor=r["donor"],source_case=aliases[r["case"]]["source_case"],
                     source=r["actual_run"],starts=r["starts"],schedule_sha256=r["schedule_sha256"],
                     trajectory_equal=1) for r in replay_rows if r["reuse"]]
    for name,rows in (
        ("summary",result),("low_masks",masks),("control",controls),("hybrid_stops",stops),
        ("probe_examples",examples),("aliases",alias_rows),("equivalence",equivalent),
        ("schedule_replay",replay_rows),("condition_audit",quality),("condition_clocks",clocks_rows),
        ("widths",width_histogram),("effects",effects),("comparison",comparisons),("references",refs),("calibration_reference",calibration),
    ):
        table(BATCH/(name+".csv"),rows)
    print(f"Collated {len(result)} rows, {len(alias_rows)} replay aliases, {len(equivalent)} equal-width audits.",flush=True)

if __name__=="__main__":
    main()
