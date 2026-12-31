"""Assemble paired and unpaired measured evidence with explicit run provenance."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import json
import os

from analyze import grade, cost_cases
from audit_cases import START
from effects_44a import dose, endpoint, paired_contrasts, paired_window, predict
from native_support import US, csv_rows, table
from prefix_check import read_series
from runner_support import BATCH, frozen, official
from schedule import Case, G, HOLD, ONSETS, ROI, WINDOWS, plan
from service_44a import ARM_ORDER, map_a, requestors, window

REFERENCE="4.3B"
PREFIX_KEYS=("case input t arm a_case b01_case prefix_shots prefix_coarse prefix_hard compared_fields "
             "diff_a diff_b01 prefix_match prefix_sha256 onset_slot_offset_ps release_slot_offset_ps "
             "paused_new active_new blocked replaced forced_idle natural_idle residual_t residual "
             "residual_release drain_ps censor").split()
DOSE_KEYS="input t arm slots video n0 n1 blocked replaced forced_idle natural_idle tiles0 tiles1 residual".split()
CONSERVATION_KEYS=("case slots grants natural_idle gate_idle npu0_requests npu1_requests isp_requests display_requests"
                   " npu0_unfinished_delta npu1_unfinished_delta isp_due display_due grant_retry_inflight "
                   "mem_queue_continuity tile_boundary intervals_checked native_memory_segments").split()

def pathstr(run):
    return Path(os.path.relpath(run,BATCH)).as_posix()

def read_json(p):
    return json.loads(p.read_text())

def conservation(native):
    r={k:native[k] for k in CONSERVATION_KEYS}
    assert r["slots"]==r["grants"]+r["natural_idle"]+r["gate_idle"]
    assert r["grants"]==sum(r[k+"_requests"] for k in ("npu0","npu1","isp","display"))
    for i in range(2):
        n=f"npu{i}"
        assert r[n+"_requests"]==20*native[n+"_tiles"]+r[n+"_unfinished_delta"]
    assert r["grant_retry_inflight"]==r["mem_queue_continuity"]==r["tile_boundary"]==1
    assert r["intervals_checked"]==r["native_memory_segments"]==100
    return r

def summarize(c,run,base_path,baseline,old,reused):
    n=read_json(run/"audit.json")
    segments=csv_rows(run/"segments_100us.csv")
    result=grade(c,{c.name:n},segments,baseline)
    assert n["same_cpu_clock"]==1 and len(result["low_mask"])==100
    if reused:
        assert {k:str(v) for k,v in result.items()}==old[c.name],c.name
    result.update(arm=("u" if c.kind=="U" else c.arm),role=("cpu-only" if c.kind=="U" else
            "normal" if c.kind=="A" else "dual-pause" if c.arm=="b01" else "single-pause"),
        origin="4.3B" if reused else "new",run=pathstr(run),attempt=run.name,base_run=pathstr(base_path))
    receipt=read_json(run/"receipt.json")
    assert receipt["exit"]==0 and receipt["archive"]=="verified"
    for i in range(4):
        for k in ("inst","cycles"):
            key=f"cpu{i}_{k}"
            result[key]=n[key]
            result["base_"+key]=sum(int(s[key]) for s in baseline)
            assert n[key]==sum(int(s[key]) for s in segments)
    return result,n

def substitutions(rows):
    arms={r["arm"]:r for r in rows}
    for pause in range(2):
        base=arms["a"]
        key=f"n{1-pause}"
        off=arms["b"+str(pause)]
        on=arms["r"+str(pause)]
        yield dict(input=base["input"],t=base["t"],paused=pause,peer=1-pause,
            a_peer=base[key],no_borrow_peer=off[key],borrow_peer=on[key],
            no_borrow_vs_a=off[key]-base[key],borrow_vs_a=on[key]-base[key],
            borrow_minus_no_borrow=on[key]-off[key],replaced=on["replaced"],
            forced_idle_no_borrow=off["forced_idle"],forced_idle_borrow=on["forced_idle"],
            total_npu_a=base["n0"]+base["n1"],total_npu_no_borrow=off["n0"]+off["n1"],
            total_npu_borrow=on["n0"]+on["n1"])

def summarize_predictions(rows):
    groups=defaultdict(Counter)
    for r in rows:
        groups[r["comparison"],r["policy"],r["w"],r["effective100_overlap_us"]>0]["total"]+=1
        k=r["comparison"],r["policy"],r["w"],r["effective100_overlap_us"]>0
        c=groups[k]
        c["unavailable"]+=r["correct"]==""
        c["correct"]+=r["correct"]==1
        c["pred_directional"]+=r["pred"] in ("0","1")
        c["actual_directional"]+=r["actual"] in ("0","1")
        if r["pred"] in ("0","1") and r["actual"] in ("0","1"):
            c["both_directional"]+=1
            c["correct_directional"]+=r["correct"]==1
    return [dict(comparison=k[0],policy=k[1],w=k[2],effective100_overlap=int(k[3]),
                **{q:c[q] for q in ("total","unavailable","correct","pred_directional","actual_directional",
                                  "both_directional","correct_directional")})
            for k,c in sorted(groups.items())]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--smoke",action="store_true")
    parser.add_argument("--load", choices=("D","V"))
    args=parser.parse_args()
    selected={i:list(ts[:1]) if args.smoke else list(ts) for i,ts in ONSETS.items()}
    if args.smoke:
        selected={"D":[500]}
    if args.load:
        selected={args.load:selected[args.load]}
    dest=BATCH/"smoke_analysis" if args.smoke else (BATCH/("interim_"+args.load) if args.load else BATCH)
    dest.mkdir(exist_ok=True)
    old={r["case"]:r for r in csv_rows(BATCH.parent/REFERENCE/"summary.csv")}
    summary=[]; conservation_rows=[]; prefixes=[]; case_map=[]
    service=[]; full_banks=[]; full_sources=[]; evictions=[]; maps=[]; sources=[]; mem_checks=[]
    all_dose=[]; substitute=[]; costs=[]; contrast=[]; paired=[]; heads={}; remainder={}
    active={(c.input,c.onset_us,c.arm):c for c in plan()}
    for i,onsets in selected.items():
        uc,ac=(Case(f"{i}-{k}",i,k) for k in ("U","A"))
        u,a=(frozen(c.name) for c in (uc,ac))
        baseline=csv_rows(u/"segments_100us.csv")
        ord_series=read_series(a)
        common={"u":read_series(u),"a":ord_series}
        assert common["u"][3]==ord_series[3]
        maps+=map_a(i,ord_series[0][0],ord_series[0][-1],ord_series[3],csv_rows(a/"dram_banks_100us.csv"))
        sources+=requestors(i,ord_series[3])
        base_native={}
        for c,p in ((uc,u),(ac,a)):
            r,n=summarize(c,p,u,baseline,old,True)
            summary.append(r); conservation_rows.append(conservation(n)); base_native[c.name]=n
        for t in onsets:
            by_arm=common.copy()
            native=base_native.copy()
            dual=Case(f"{i}-B-t{t:04d}",i,"B",t,arm="b01")
            refs={"a":(ac,a),"u":(uc,u)}
            refs.update({arm:(active[i,t,arm],official(active[i,t,arm])) for arm in ("b0","b1","r0","r1")})
            refs["b01"]=(dual,frozen(dual.name))
            for arm in (*ARM_ORDER,"u"):
                c,p=refs[arm]
                assert p and p.is_dir(),c.name
                case_map.append(dict(input=i,t=t,arm=arm,case=c.name,run=pathstr(p),attempt=p.name))
                if arm in common:
                    continue
                by_arm[arm]=read_series(p)
                assert by_arm[arm][3]==ord_series[3],c.name
                r,n=summarize(c,p,u,baseline,old,arm=="b01")
                summary.append(r); conservation_rows.append(conservation(n)); native[c.name]=n
                if arm!="b01":
                    pre,=csv_rows(p/"prefix_audit.csv")
                    assert pre["case"]==c.name and pre["prefix_match"]=="1" and pre["paused_new"]=="0"
                    assert pre["diff_a"]==pre["diff_b01"]=="0"
                    prefixes.append(pre)
                for row in cost_cases(c,{ac.name:ord_series,c.name:by_arm[arm]},native):
                    costs.append(dict(arm=arm,**row))
            for s in by_arm.values():
                assert all(endpoint(s,t+offset)["hard"] for offset in (-100,0,G,HOLD,210)),(i,t)
            for w in WINDOWS:
                rows=paired_window(i,t,t+G,t+G+w,by_arm)
                heads[i,t,w]=rows
                paired+=rows
                contrast.extend(paired_contrasts(rows,by_arm,t+G,t+G+w))
                if w<100:
                    remainder[i,t,w]=paired_window(i,t,t+G+w,t+HOLD,by_arm)
            onset_doses=[]
            for arm in ARM_ORDER:
                s=by_arm[arm]
                onset_doses.append(dose(i,t,arm,s))
                groups,banks,reqs,evs=window(endpoint(s,t+G),endpoint(s,t+HOLD),s[3])
                key=dict(input=i,t=t,arm=arm)
                for output,rows in ((service,groups),(full_banks,banks),(full_sources,reqs),(evictions,evs)):
                    output.extend({**key,**row} for row in rows)
                mem_checks.append(dict(**key,pending_matches=1,bank_source_matches=1,conflict_evictions_match=1,
                    native_segments=native[refs[arm][0].name]["native_memory_segments"],sources=len(reqs),
                    banks=len(banks),rd_bursts=sum(r["total"] for r in groups if r["rw"]=="R"),
                    wr_bursts=sum(r["total"] for r in groups if r["rw"]=="W")))
            all_dose+=onset_doses
            substitute.extend(substitutions(onset_doses))
            print(f"{i} {t}: paired windows and all six memory arms verified",flush=True)
    predictions=list(predict(heads,remainder,selected))
    if not args.smoke and not args.load:
        assert (len(summary),len(paired),len(prefixes),len(all_dose),len(case_map),len(costs))==(124,288,96,144,168,1080)
        assert len({r["case"] for r in summary})==124
    for file,rows in dict(summary=summary,conservation=conservation_rows,case_map=case_map,
        prefix=[{k:r[k] for k in PREFIX_KEYS} for r in prefixes],prefix_detail=prefixes,paired=paired,
        contrasts=contrast,predictions=predictions,prediction_summary=summarize_predictions(predictions),
        dose=[{k:r[k] for k in DOSE_KEYS} for r in all_dose],dose_detail=all_dose,
        substitution=substitute,costs=costs,service=service,service_banks=full_banks,
        service_sources=full_sources,service_evictions=evictions,bank_map=maps,sources=sources,
        memory_checks=mem_checks).items():
        table(dest/(file+".csv"),rows)

if __name__=="__main__":
    main()
