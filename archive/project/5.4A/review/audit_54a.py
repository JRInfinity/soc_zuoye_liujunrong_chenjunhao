#!/usr/bin/env python3
"""Independent raw gem5 review of the 5.4A campaign."""

import argparse
from bisect import bisect_left
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from fractions import Fraction
import gzip
import json
from pathlib import Path
import re
import traceback

import core52 as raw
import raw53b as prior


HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
PROJECT = BATCH.parent
OUT = HERE/"cases"
HISTORY = PROJECT/"5.3B"
EPOCH, END, STEP, US = raw.EPOCH,raw.END,raw.STEP,raw.US
FIXED = ("cpu-only","fixed40","fixed42")
MODULATED = ("alt","arr","prr","pd","prr80","prr90")
REACTIVE = ("prr","pd","prr80","prr90")
FIRST_DECISION = 500
LAST_DECISION = 39900


def require(ok,*evidence):
    if not ok:
        raise ValueError(evidence)


def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def fraction(value):
    return "NA" if value is None else f"{value.numerator}/{value.denominator}"


def roster():
    entries={}
    for r in csv_rows(BATCH/"manifest.csv"):
        if r["kind"] in ("smoke","probe","pilot"):
            continue
        case=r["case"]
        match=re.fullmatch(r"e75(B(\d+)_(\d+))-(.+)",case)
        require(match is not None,case,"expected name")
        layout,b0,b1,mode=match.groups()
        require(case not in entries and mode in (*FIXED,*MODULATED),case,"unique planned mode")
        require((r["addr"],r["mode"],r["layout"],r["phase"],r["hz"],r["block"],r["seed"],r["window_us"])==(
                layout,mode,"A","500","75","4","e","40000"),case,"frozen workload and hardware inputs")
        base=f"e75{layout}-cpu-only"
        require(r["base_case"]==base,case,"manifest denominator",r["base_case"],base)
        entries[case]=dict(case=case,layout=layout,b0=int(b0),b1=int(b1),mode=mode,baseline=base,manifest=r)
    require(len(entries)==45 and len({r["layout"] for r in entries.values()})==5 and
            Counter(r["mode"] for r in entries.values())=={k:5 for k in (*FIXED,*MODULATED)},"campaign coverage",len(entries))
    require({(r["b0"],r["b1"]) for r in entries.values()}=={(v,1024-v) for v in (0,256,512,768,1024)} and
            sum(has_history(r) for r in entries.values())==16 and
            all(r["manifest"]["old"]==str(int(has_history(r))) for r in entries.values()),"recorded layouts and historical plan")
    return entries


def read_raw(run,case):
    schema=raw.load(run/"probe_schema.json")
    meta=raw.load(run/"run.json")
    argv,opts=raw.read_launch(run)
    require(argv[0]==(BATCH/"new_binary.txt").read_text(encoding="utf-8").strip(),run,"registered simulator executable")
    bypass=case["mode"]=="cpu-only"
    end=EPOCH+case.get("window_us",40000)*US
    cfg,firmware=raw.hardware(run,meta,opts,bypass,end)
    phase=int(opts["dynamic-phase-us"])
    first=int(opts["blind-first-cpu3-us"])
    hz=int(opts["stream-fps"])
    require((phase,first,hz)==(500,300,75),run,"frozen guest timing")
    require(meta["mapping_layout"]==case["layout"] and meta["npu_count"]==2,run,"active layout")
    active=case["mode"] if case["mode"] in MODULATED else None
    require(opts.get("direction-mode")==meta["online_mode"]==active and not meta["replay_periods"] and
            not opts.get("budget-track") and not opts.get("replay-budget") and not opts.get("feedback-baseline"),
            run,"effective live role and disabled legacy controllers",active)
    markers=raw.clocks(run,phase,first,end)
    coarse,fine,pdigest=raw.probes(run,schema,end)
    native,sdigest=raw.stats(run,schema,end)
    raw.segments(coarse,native,hz,bypass)
    devices=raw.endpoints(run,coarse,native,schema,end)
    digests=raw.receipt(run,sdigest,pdigest)
    return dict(run=run,end=end,meta=meta,schema=schema,opts=opts,fw=firmware,clocks=markers,coarse=coarse,
                fine=fine,native=native,digests=digests,start_period=int(opts["budget-period"]),
                width=int(opts.get("block-us",4)),devices=devices,bypass=bypass,argv=argv)


def expected_ticks(mode,end=END):
    if mode in FIXED:
        return list(range(EPOCH,end+1,STEP))
    return [EPOCH+US*d for begin in range(0,(end-EPOCH)//US,20) for d in (begin,begin+4)]+[end]


def assert_state_and_gates(info,case, planned):
    """Every observed post-edge setting and opportunity must realize the causal plan."""
    mode=case["mode"]
    fine=info["fine"]
    slots=Counter()
    actions=[]
    effects=[]
    require([r["tick"] for r in fine]==expected_ticks(mode,info.get("end",END)),case["case"],"exact event boundaries",len(fine))
    start=info["start_period"]
    want_first=0 if info["bypass"] else EPOCH+(start-50000%start)*1000
    require(fine[0]["gate"]["next_slot"]==want_first,case["case"],"warm gate carry-in",fine[0]["gate"],want_first)
    for a,b in zip(fine,fine[1:]):
        begin=a["tick"]
        end=b["tick"]
        t=(begin-EPOCH)//US
        want_p,mask=planned[t]
        ga,gb=a["gate"],b["gate"]
        require(a["after_period"]==want_p and a["after"]==[mask,0] and not ga["borrow"] and not gb["borrow"],
                case["case"],"effective phase setting",t,a["after_period"],a["after"],want_p,mask)
        require(gb["period"]==want_p and gb["mask"]==mask,case["case"],"right endpoint inherited previous setting",t,gb)
        next_due=ga["next_slot"]
        require((not next_due)==info["bypass"] and (not next_due or next_due>begin),case["case"],"past opportunity",t,next_due)
        actual=raw.gate_interval(a,b)
        count=0 if not next_due or next_due>end else 1+(end-next_due)//(want_p*1000)
        expected_tail=next_due+count*want_p*1000 if next_due else 0
        require(actual["slots"]==count and gb["next_slot"]==expected_tail,case["case"],"active gate cadence",t,count,actual,expected_tail)
        require(min(actual.values())>=0 and not (actual["borrowed0"] or actual["borrowed1"]) and
                actual["slots"]==actual["grants"]+actual["gate_idle"]+actual["natural_idle"] and
                actual["slots"]==actual["natural_idle"]+sum(v for k,v in actual.items() if k.startswith("candidate")),
                case["case"],"opportunity conservation",t,actual)
        require(actual["gate_idle"]==actual["blocked0"]+actual["blocked1"] and
                actual["grants"]==sum(actual[k] for k in ("grant0","grant1","grant_isp","grant_display")),
                case["case"],"occupied grants and blocked slots",t,actual)
        for i in range(2):
            require(actual[f"candidate{i}"]-actual[f"blocked{i}"]==actual[f"grant{i}"] and
                    actual[f"grant{i}" if mask & (1<<i) else f"blocked{i}"]==0,
                    case["case"],"no borrowing and per-NPU eligibility",t,i,actual,mask)
            if mask & (1<<i):
                slots[f"mask{i}_ps"]+=end-begin
                slots[f"mask{i}_slots"]+=count
        require(all(actual["candidate_"+dev]==actual["grant_"+dev] for dev in ("isp","display")),
                case["case"],"media remains eligible",t,actual)
        slots[f"period{want_p}_ps"]+=end-begin
        slots[f"period{want_p}_slots"]+=count
        slots.update(actual)
        if (ga["period"],ga["mask"])!=(want_p,mask):
            actions.append(dict(tick=begin,initial_period=ga["period"],period=want_p,initial_mask=ga["mask"],mask=mask,
                                next_slot=next_due,first_new_interval_end=next_due+want_p*1000 if next_due else 0))
        if count and next_due+(count-1)*want_p*1000==end:
            if (b["after_period"],b["after"][0])!=(want_p,mask):
                slots["same_tick_action_slots"]+=1
        effects.append(dict(case=case["case"],begin_tick=begin,end_tick=end,period=want_p,mask=mask,first_due=next_due,
                            due_after=expected_tail,boundary_slot=int(count>0 and next_due+(count-1)*want_p*1000==end),
                            **actual))
    require(fine[-1]["after_period"]==fine[-1]["gate"]["period"] and fine[-1]["after"]==[fine[-1]["gate"]["mask"],0],
            case["case"],"ROI end setting was changed")
    raw.control_ledger(info["run"],info["schema"],actions)
    return slots,actions,effects


def physical_vectors(a,b):
    sets,records=prior.bank_vectors(a,b)
    return sets,records


def overlap(sets):
    n0,n1=(sets[s] for s in prior.NPU_NAMES)
    a,b=map(sum,(n0,n1))
    result=[]
    for i in range(4):
        c=sets[prior.CPU_NAMES[i]]
        z=sum(c)
        if min(z,a,b)<32:
            result.append((None,None,"NA"))
            continue
        num0=sum(u*v for u,v in zip(c,n0,strict=True))*b
        num1=sum(u*v for u,v in zip(c,n1,strict=True))*a
        den=z*a*b
        ap=Fraction(num0+num1,2*den)
        direction=Fraction(num0-num1,den)
        result.append((ap,direction,"0" if direction>Fraction(1,4) else "1" if direction< -Fraction(1,4) else "a"))
    avail=[(i,x[0]) for i,x in enumerate(result) if x[0] is not None]
    leader=max(avail,key=lambda v:(v[1],-v[0]),default=None)
    has={r[-1] for r in result}&{"0","1"}
    pulse=max((row[0]+abs(row[1])/2 for row in result if row[0] is not None),default=None)
    return dict(components=result,leader=leader[0] if leader else None,A=leader[1] if leader else None,P=pulse,
                choice="NA" if leader is None else next(iter(has)) if len(has)==1 else "a")


def controller(info,case):
    mode=case["mode"]
    points=info["coarse"]
    period=info["start_period"]
    expected_start=24 if mode=="cpu-only" else 42 if mode=="fixed42" else 40
    require(period==expected_start and info["width"]==4,case["case"],"fixed issue cadence and mask hold width",period,info["width"])
    planned={}
    decisions={}
    enabled=mode=="alt"
    chosen="a"
    end=info.get("end",END)
    window_count=(end-EPOCH)//STEP
    final_decision=min(LAST_DECISION,(end-EPOCH)//US-100)
    p_threshold={"prr":Fraction(17,20),"pd":Fraction(17,20),"prr80":Fraction(4,5),"prr90":Fraction(9,10)}
    for at in expected_ticks(mode,end)[:-1]:
        t=(at-EPOCH)//US
        if mode in ("arr",*REACTIVE) and FIRST_DECISION<=t<=final_decision and t%100==0:
            j=t//100
            vectors,_=physical_vectors(points[j-5],points[j])
            data=overlap(vectors)
            score=data["A"] if mode=="arr" else data["P"]
            previous=enabled
            if score is not None:
                enabled=score>=Fraction(1,4) if mode=="arr" else score>p_threshold[mode]
            chosen=data["choice"] if mode=="pd" and enabled and data["choice"] in ("0","1") else "a"
            decisions[t]=dict(t=t,tick=at,window_first=j-4,window_last=j,previous=previous,enabled=enabled,
                              direction=chosen,action=("off" if not enabled else "rr" if chosen=="a" else chosen),
                              vectors=vectors,**data)
        mask=0
        if enabled and t%20<4:
            mask=1<<(int(chosen) if chosen in ("0","1") else t//20%2)
        planned[t]=(period,mask)
    require(len(decisions)==(max(0,window_count-5) if mode in ("arr",*REACTIVE) else 0),
            case["case"],"decision times",len(decisions))
    for t,d in decisions.items():
        d["chosen_mask"]=planned[t][1]
    return planned,decisions


def records(run,name):
    with raw.raw(run,name) as source:
        return [json.loads(line) for line in source]


def verify_decision_receipt(run,case,decisions):
    path=run/"bank_decisions.jsonl"
    seen=records(run,path.name)
    require([r["t"] for r in seen]==list(decisions),case["case"],"receipt decision timeline",len(seen),len(decisions))
    rows=[]
    order=(*prior.CPU_NAMES,*prior.NPU_NAMES)
    for observed in seen:
        t=observed["t"]
        expected=decisions[t]
        counts=[expected["vectors"][s] for s in order]
        require(observed["vectors"]==counts and observed["n"]==[sum(q) for q in counts],
                case["case"],t,"rolling five-window native bank counts")
        components=expected["components"]
        valid=sum(1<<i for i,(a,_,_) in enumerate(components) if a is not None)
        v0=sum(1<<i for i,(_,_,vote) in enumerate(components) if vote=="0")
        v1=sum(1<<i for i,(_,_,vote) in enumerate(components) if vote=="1")
        wanted_fields=dict(valid=valid,v0=v0,v1=v1,old=int(expected["previous"]),on=int(expected["enabled"]),
                           direction="a" if expected["choice"]=="NA" else expected["choice"],action=expected["action"])
        for k,wanted in wanted_fields.items():
            require(observed[k]==wanted,case["case"],t,k,observed[k],wanted)
        def score(cell,value,k):
            require(cell=="NA" if value is None else cell!="NA" and Fraction(cell)==value,
                    case["case"],t,k,cell,value)
        for key in ("A","P"):
            score(observed[key],expected[key],key)
        row=dict(case=case["case"],t=t,tick=expected["tick"],window_first=expected["window_first"],
                 window_last=expected["window_last"],**{k:fraction(expected[k]) for k in ("A","P")},
                 **wanted_fields,after_mask=expected["chosen_mask"])
        for i,(a,d,_) in enumerate(components):
            p=None if a is None else a+abs(d)/2
            for key,value in (("Ai",a),("D",d),("Pi",p)):
                score(observed[key][i],value,f"{key}[{i}]")
                row[f"{key}{i}"]=fraction(value)
        row.update({s:"|".join(map(str,expected["vectors"][s])) for s in order})
        rows.append(row)
    return rows


def blocked_windows(effects):
    result={}
    for row in effects:
        j=1+(row["begin_tick"]-EPOCH)//STEP
        group=result.setdefault(j,dict(slice=j,blocked=0,first_blockable_tick=0,latest_first_block_tick=0,
                                       first_blocked_device="",mask0_slots=0,mask1_slots=0,edges=0))
        mask=row["mask"]
        group["edges"]+=1
        for i in range(2):
            if mask & (1<<i):
                group[f"mask{i}_slots"]+=row["slots"]
        if row["gate_idle"]:
            if not group["blocked"]:
                group["first_blockable_tick"]=row["first_due"]
                group["latest_first_block_tick"]=row["first_due"]+(row["slots"]-row["gate_idle"])*row["period"]*1000
                group["first_blocked_device"]=0 if row["blocked0"] else 1
            group["blocked"]+=row["gate_idle"]
    count=(effects[-1]["end_tick"]-EPOCH)//STEP
    require(set(result)==set(range(1,count+1)),"blocked windows index")
    return result


def verify_first_receipt(core,case,windows,effects):
    run=core["run"]
    labels=core["schema"]["gate"]
    time_ends=[r["end_tick"] for r in effects]
    source=records(run,"first_block.jsonl")
    expected=[j for j,row in windows.items() if row["blocked"]]
    seen=[]
    for start,before,after in source:
        require(start>=0 and start%100==0,case["case"],"window label of first block",start)
        j=start//100+1
        prev,now=raw.fields(labels,before),raw.fields(labels,after)
        tick=now["tick"]
        require(EPOCH+start*US<tick<=EPOCH+(start+100)*US,case["case"],"first block belongs to window",j,tick)
        target=windows[j]
        require(target["first_blockable_tick"]<=tick<=target["latest_first_block_tick"] and target["blocked"]>0,
                case["case"],j,"first blocked tick inferred interval",tick,target)
        k=bisect_left(time_ends,tick)
        effect=effects[k]
        left,right=core["fine"][k:k+2]
        begin,end=effect["begin_tick"],effect["end_tick"]
        require(begin<tick<=end and begin<=prev["tick"]<tick and tick==prev["next_slot"] and
                now["next_slot"]==tick+effect["period"]*1000 and (tick-effect["first_due"])%(effect["period"]*1000)==0,
                case["case"],j,"first blocked actual slot timing",tick,effect)
        mask=effect["mask"]
        i=target["first_blocked_device"]
        require(mask==1<<i and prev["mask"]==now["mask"]==mask and prev["period"]==now["period"]==effect["period"]
                and not prev["borrow"] and not now["borrow"],case["case"],j,"blocked source was masked at real slot")
        changes=raw.gate_interval({"gate":prev},{"gate":now})
        want={name:int(name in ("slots","gate_idle",f"blocked{i}",f"candidate{i}")) for name in raw.GATE}
        require(changes==want and now["turn"]==i+1,case["case"],j,"no alternate grant at first blocked opportunity",changes,want)
        preceding_slots=(tick-effect["first_due"])//(effect["period"]*1000)
        require(prev["slots"]-left["gate"]["slots"]==preceding_slots and
                prev["gate_idle"]==left["gate"]["gate_idle"] and
                min(prev[key]-left["gate"][key] for key in raw.GATE)>=0 and
                min(right["gate"][key]-now[key] for key in raw.GATE)>=0,
                case["case"],j,"no earlier blocked opportunity in first nonempty interval")
        target["first_block_tick"]=tick
        target["first_block_before_tick"]=prev["tick"]
        target["first_block_next_tick"]=now["next_slot"]
        seen.append(j)
    require(seen==expected,case["case"],"one trace for each nonzero blocked window",seen,expected)
    for gate in windows.values():
        for key in ("first_block_tick","first_block_before_tick","first_block_next_tick"):
            gate.setdefault(key,0)
    return list(windows.values())


def independent_usage(core,case,base,actual):
    case_id=case["case"]
    paired,rows,banks,_,full_banks=prior.masks_and_counts(core,case,base)
    for item in rows:
        blk=actual[item["slice"]]
        require(blk["blocked"]==item["gate_idle"],case_id,"first-block/blocked export",blk,item["gate_idle"])
    media={}
    initial=core["coarse"][0]
    last=core["coarse"][-1]
    for i,name in enumerate(("isp","display")):
        first,final=initial["stream"][i],last["stream"][i]
        due=raw.dvalue(first,final,"raster")
        drop=raw.dvalue(first,final,"overflow" if i==0 else "underflow")
        delivered=raw.dvalue(first,final,"delivered")
        require(due==(0 if core["bypass"] else 3240),case_id,"fixed media scan clocks",name,due)
        if i==0:
            require(delivered==due-drop+first["queued_lines"]-final["queued_lines"],case_id,
                    "ISP arrival/drop/delivered/queue",due,drop,delivered)
        else:
            require(delivered+drop==due,case_id,"display consumption/drop",due,drop,delivered)
        media.update({f"{name}_due":due,f"{name}_loss":drop,f"{name}_delivered":delivered})
    result=dict(case=case_id,layout=case["layout"],mode=case["mode"],base_case=case["baseline"],
                attempt=core["run"].name,run=core["run"].relative_to(PROJECT).as_posix(),
                low_slices=paired["low_slices"],low_core_slices=sum(paired["low_by_core"]),
                longest_low_slices=paired["longest_low"],worst_slice=paired["worst_slice"],
                min_ipc=min(r["ratio"] for r in paired["ipc"]),**media)
    for i,r in enumerate(paired["ipc"]):
        result.update({f"cpu{i}_{k}":v for k,v in r.items()})
    cpu=paired["cpu_pass"]
    video=not (media["isp_loss"] or media["display_loss"])
    if not core["bypass"]:
        result.update(cpu_pass=int(cpu),media_pass=int(video),pass_unlimited=int(cpu and video),
                      **{f"pass{j}":int(cpu and video and paired["low_slices"]<=j) for j in (20,40,80)})
    else:
        result.update({k:"" for k in ("cpu_pass","media_pass","pass_unlimited","pass20","pass40","pass80")})
    total=0
    for i,r in enumerate(core["devices"]):
        result.update({f"npu{i}_{k}":v for k,v in r.items()})
        total+=r["tiles"]
    result.update(total_tiles=total,tiles_per_s=total*25,**{
        f"npu{i}_share":r["tiles"]/total if total else "" for i,r in enumerate(core["devices"])})
    return result,paired["low_mask"],rows,banks,full_banks


def audited_controls(run,case):
    core=read_raw(run,case)
    pages=prior.mapping_audit(run,case)
    plan,decisions=controller(core,case)
    receipt_decisions=verify_decision_receipt(run,case,decisions)
    slots,actions,effects=assert_state_and_gates(core,case,plan)
    blocked=blocked_windows(effects)
    first_records=verify_first_receipt(core,case,blocked,effects)
    return core,pages,receipt_decisions,slots,actions,effects,blocked,first_records


def audit_case(run,case,base):
    core,pages,receipt_decisions,slots,actions,effects,blocked,first_records=audited_controls(run,case)
    result,low_mask,segments,banks,full_banks=independent_usage(core,case,base,blocked)
    full_vectors,_=physical_vectors(core["coarse"][0],core["coarse"][-1])
    overall=overlap(full_vectors)
    result.update(A=fraction(overall["A"]),P=fraction(overall["P"]),A0=fraction(overall["components"][0][0]),
                  D0=fraction(overall["components"][0][1]),vote=overall["choice"],
                  pages=pages["cpu_pages"],mapping_sha256=pages["mapping_sha256"],
                  start_period=core["start_period"],states=sum(d["on"]!=d["old"] for d in receipt_decisions),
                  on_windows=sum(bool(r["mask0_slots"] or r["mask1_slots"]) for r in blocked.values()),
                  time0_ps=slots["mask0_ps"],time1_ps=slots["mask1_ps"],mask0_slots=slots["mask0_slots"],
                  mask1_slots=slots["mask1_slots"],same_tick_action_slots=slots["same_tick_action_slots"],
                  blocked_windows=sum(bool(r["blocked"]) for r in first_records),
                  valid_decisions=sum(bool(r["valid"]) for r in receipt_decisions),
                  fallback_decisions=sum(r["action"]=="rr" for r in receipt_decisions if case["mode"]=="pd"),
                  directed0_decisions=sum(r["action"]=="0" for r in receipt_decisions),
                  directed1_decisions=sum(r["action"]=="1" for r in receipt_decisions),
                  slots=slots["slots"],grants=slots["grants"],natural_idle=slots["natural_idle"],gate_idle=slots["gate_idle"],
                  blocked0=slots["blocked0"],blocked1=slots["blocked1"],isp_requests=slots["grant_isp"],
                  display_requests=slots["grant_display"],decisions=len(receipt_decisions),
                  stats_bytes=core["digests"]["stats.txt"][0],stats_sha256=core["digests"]["stats.txt"][1],
                  command_sha256=core["digests"]["command.txt"][1])
    return dict(core=core,case=case,result=result,low_mask=low_mask,practical=effects,decisions=receipt_decisions,
                actions=actions,blocked=first_records,segments=segments,banks=banks,full_banks=full_banks)


def has_history(case):
    return case["mode"] in ("cpu-only","fixed40","alt") or (case["mode"]=="fixed42" and case["layout"]=="B512_512")


def historical(result):
    case=result["case"]
    if not has_history(case):
        return None
    core=result["core"]
    ref=prior.tagged_attempt(HISTORY,case["case"])
    require(ref is not None,case["case"],"missing predeclared historical raw point")
    mapped=raw.compare_ref(core["run"],ref,core["schema"],core["coarse"],core["fine"],core["meta"],core["native"])
    _,fine,_=raw.probes(ref,raw.load(ref/"probe_schema.json"))
    require(fine==core["fine"],case["case"],"old gate at all cutpoints")
    return dict(case=case["case"],reference=ref.relative_to(PROJECT).as_posix(),coarse=mapped["snapshots"],
                segments=mapped["segments"],fine=len(fine),differences=0)


def write_case(result):
    core,case,summary=(result[k] for k in ("core","case","result"))
    out=prior.protected(OUT/case["case"]/core["run"].name)
    out.mkdir(parents=True,exist_ok=True)
    old=historical(result)
    prior.csv_file(out/"segments.csv",result["segments"])
    prior.csv_file(out/"gates.csv",result["practical"])
    prior.csv_file(out/"blocked_100us.csv",result["blocked"])
    prior.csv_file(out/"service_full.csv",result["full_banks"])
    if result["decisions"]:
        prior.csv_file(out/"decisions.csv",result["decisions"])
    else:
        prior.csv_file(out/"decisions.csv",[],("case","t","tick","window_first","window_last","A","P","valid","v0","v1","old","on","direction","action","after_mask"))
    with gzip.open(out/"banks_100us.csv.gz","wt",encoding="utf-8",newline="") as f:
        columns=list(result["banks"][0]) if result["banks"] else ["case","slice","source","direction","rank","bank","scheduled"]
        w=csv.DictWriter(f,columns,lineterminator="\n")
        w.writeheader()
        w.writerows(result["banks"])
    prior.json_file(out/"audit.json",dict(summary=summary,low_mask=result["low_mask"],history=old,
                  slots_checked=len(result["practical"]),first_block_verified=summary["blocked_windows"],
                  feedback_verified=len(result["decisions"]),evidence=core["digests"],
                  events=len(result["actions"]),cores=4,coarse=401,native=400))


def job(args):
    run,case,base=args
    label=case["case"]
    try:
        result=audit_case(run,case,base)
        write_case(result)
    except Exception:
        out=prior.protected(OUT/label/run.name)
        out.mkdir(parents=True,exist_ok=True)
        number=len(list(out.glob("failure-*.log")))+1
        with (out/f"failure-{number:02d}.log").open("x",encoding="utf-8") as f:
            f.write(traceback.format_exc())
        raise
    summary=result["result"]
    print(label,"PASS",summary["low_slices"],summary["total_tiles"],summary["states"],summary["on_windows"],
          summary["blocked_windows"],"decisions",summary["decisions"],flush=True)


def compare_on_tracks(cases):
    reports=[]
    group={}
    for x in cases:
        r=x["summary"]
        group.setdefault(r["layout"],{})[r["mode"]]=r
    for layout,modes in group.items():
        if {"prr","pd"}<=modes.keys():
            left,right=(modes[x] for x in ("prr","pd"))
            def enabled(r):
                with (OUT/r["case"]/r["attempt"]/"decisions.csv").open(encoding="utf-8",newline="") as f:
                    return {int(d["t"]):int(d["on"]) for d in csv.DictReader(f)}
            a,b=enabled(left),enabled(right)
            require(len(a)==len(b)==395 and a.keys()==b.keys(),layout,"comparable decision tracks")
            where=[t for t in a if a[t]!=b[t]]
            reports.append(dict(layout=layout,decisions=len(a),differences=len(where),
                first_difference_us=where[0] if where else "",requires_compensated_replay=int(bool(where))))
    return reports


def summaries(names,selected,require_full=False):
    results=[]
    for label in names:
        run=selected[label]
        if run:
            p=OUT/label/run.name/"audit.json"
            if p.is_file():
                results.append(raw.load(p))
    rows=[a["summary"] for a in results]
    if require_full:
        require(len(rows)==45, "45 selected primary and sensitivity trials required",len(rows))
        require(sum(a["history"] is not None for a in results)==16,"16 matched historical references required")
    if rows:
        prior.csv_file(HERE/"independent.csv",rows)
    prior.csv_file(HERE/"low_masks.csv",[dict(case=a["summary"]["case"],base_case=a["summary"]["base_case"],low_mask=a["low_mask"]) for a in results],
                   ("case","base_case","low_mask"))
    prior.csv_file(HERE/"historical.csv",[r["history"] for r in results if r["history"] is not None],
                   ("case","reference","coarse","segments","fine","differences"))
    tracks=compare_on_tracks(results)
    prior.csv_file(HERE/"prr_pd_tracks.csv",tracks,("layout","decisions","differences","first_difference_us","requires_compensated_replay"))
    print("reviewed",len(rows),"real trials;",sum(a["history"] is not None for a in results),"old same-condition points",flush=True)


def review_smoke():
    rows=[]
    scenarios=((0,1024,"pd"),(1024,0,"pd"),(1024,0,"alt"),(512,512,"arr"),(512,512,"prr"))
    for b0,b1,mode in scenarios:
        layout=f"B{b0:03d}_{b1:03d}"
        name=f"e75{layout}-{mode}-smoke"
        run=prior.tagged_attempt(BATCH,name)
        require(run is not None and run.name=="attempt-02",name,"second smoke attempt expected")
        failed=raw.load(run.parent/"attempt-01"/"receipt.json")
        require(failed["exit"]==2,name,"preserved rejected initial smoke configuration",failed["exit"])
        item=dict(case=name,layout=layout,b0=b0,b1=b1,mode=mode,window_us=1000)
        out=prior.protected(OUT/name/run.name)
        out.mkdir(parents=True,exist_ok=True)
        try:
            core,pages,decisions,slots,actions,effects,blocked,first=audited_controls(run,item)
        except Exception:
            n=len(list(out.glob("failure-*.log")))+1
            (out/f"failure-{n:02d}.log").write_text(traceback.format_exc(),encoding="utf-8")
            raise
        entry=dict(case=name,attempt=run.name,initial_exit2=failed["exit"],hard_snapshots=len(core["coarse"]),
                   intervals=len(core["native"]),cutpoints=len(core["fine"]),decisions=len(decisions),
                   enabled_intervals=sum(r["on"] for r in decisions),gated_windows=sum(bool(r["mask0_slots"] or r["mask1_slots"]) for r in first),
                   blocked_windows=sum(bool(r["blocked"]) for r in first),first_block_tick=next((r["first_block_tick"] for r in first if r["first_block_tick"]),0),
                   slots=slots["slots"],grants=slots["grants"],blocked0=slots["blocked0"],blocked1=slots["blocked1"],
                   npu0_tiles=core["devices"][0]["tiles"],npu1_tiles=core["devices"][1]["tiles"],
                   stats_sha256=core["digests"]["stats.txt"][1],command_sha256=core["digests"]["command.txt"][1],
                   mapping_sha256=pages["mapping_sha256"])
        if decisions:
            prior.csv_file(out/"decisions.csv",decisions)
        prior.csv_file(out/"blocked_100us.csv",first)
        prior.csv_file(out/"gates.csv",effects)
        prior.json_file(out/"smoke_audit.json",dict(summary=entry,evidence=core["digests"],actions=len(actions)))
        rows.append(entry)
        print(name,"PASS",entry["decisions"],entry["blocked_windows"],entry["first_block_tick"],flush=True)
    prior.csv_file(HERE/"smoke_short.csv",rows)


def self_test():
    """Exercise exact decision boundaries without opening simulation data."""
    def input_stream(mode,count0,count1,lose_data=False):
        points=[]
        total=Counter()
        for j in range(401):
            if j and (not lose_data or j<=5):
                total.update({("cpu0.data",0,0,0):count0,("cpu0.data",0,0,1):count1,
                              ("cpu0.data",0,0,2):200-count0-count1,("npu0",0,0,0):32,("npu1",1,0,1):32})
            points.append({"banks":{k:{"scheduled":v} for k,v in total.items()}})
        return controller(dict(coarse=points,start_period=40,width=4),dict(case="synthetic",mode=mode))
    rules=(("arr",50,50,True),("prr",170,0,False),("prr",171,0,True),
           ("prr80",160,0,False),("prr80",161,0,True),("prr90",180,0,False),("prr90",181,0,True),
           ("pd",170,0,False),("pd",171,0,True))
    for mode,z0,z1,on in rules:
        plan,rows=input_stream(mode,z0,z1)
        first=rows[500]
        require(first["enabled"]==on and not first["previous"] and plan[480][1]==0 and
                plan[500][1]==(1 if on and mode=="pd" else 2 if on else 0) and len(rows)==395,
                "synthetic threshold equality and parity",mode,z0,z1,first)
    plan,rows=input_stream("pd",171,0,lose_data=True)
    require(rows[1000]["A"] is None and rows[1000]["enabled"] and rows[1000]["action"]=="rr" and plan[1020][1]==2,
            "retain on, fallback to absolute parity on absent cohort")
    print("PASS",len(rules),"threshold decisions plus absent-cohort and absolute parity checks",flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--jobs",type=int,default=2)
    p.add_argument("--summarize",action="store_true")
    p.add_argument("--require-full",action="store_true")
    p.add_argument("--force",action="store_true")
    p.add_argument("--self-test",action="store_true",help="run exact arithmetic checks only")
    p.add_argument("--smoke",action="store_true",help="read the five archived 1-ms smoke runs, without paired scoring")
    args=p.parse_args()
    if args.self_test:
        self_test()
        return
    if args.smoke:
        review_smoke()
        return
    require(1<=args.jobs<=4,"moderate offline reviewer parallelism")
    names=roster()
    selected={name:prior.tagged_attempt(BATCH,name) for name in names}
    if not args.summarize:
        ready=[]
        for label in args.case or names:
            case=names[label]
            attempt=selected[label]
            base=selected[case["baseline"]]
            if attempt and base and (args.force or not (OUT/label/attempt.name/"audit.json").is_file()):
                ready.append((attempt,case,base))
            elif args.case and not (attempt and base):
                raise ValueError((label,"this raw attempt or its independent U is not archived yet"))
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(job,ready))
    summaries(names,selected,args.require_full)


if __name__=="__main__":
    main()
