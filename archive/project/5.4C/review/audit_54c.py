#!/usr/bin/env python3
"""Independent native-statistics, clock and controller review for 5.4C."""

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
import raw53b as layout_reader
import source53a as cal_reader


HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
PROJECT = BATCH.parent
OLD = PROJECT/"5.4A"
OUT = HERE/"cases"
EPOCH, STEP, US = raw.EPOCH, raw.STEP, raw.US
HOLD = {"U","F","FIXED42"}
P_GATE = {"P","PS","PM"}
INPUTS = {f"B{i:03d}_{1024-i:03d}" for i in (0,256,512,768,1024)}
RANK_SOURCE = (*layout_reader.CPU_NAMES,*layout_reader.NPU_NAMES)
P_CUT = Fraction(17,20)
S_CUT = Fraction(28,25)


def need(condition,*evidence):
    if not condition:
        raise ValueError(evidence)


def rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def json_rows(run,name):
    with raw.raw(run,name) as f:
        return [json.loads(r) for r in f]


def show(value):
    return "NA" if value is None else f"{value.numerator}/{value.denominator}"


def exact(cell,truth,*context):
    if truth is None:
        need(cell in (None,"NA",""),*context,"expected unavailable",cell)
    else:
        need(cell not in (None,"NA","") and Fraction(str(cell))==truth,*context,cell,truth)


def calibration():
    coeffs,audited=cal_reader.calibration(True)
    other=PROJECT/"5.4B"/"review"/"calibration_54b.csv"
    values=rows(other)
    for x,y in zip(audited,values,strict=True):
        keys=("cpu","inst","cycles","targets","target_ticks","cross_targets","cross_ticks","native_misses",
              "native_miss_ticks","native_stats_sha256")
        need(all(str(x[key])==y[key] for key in keys),other,x["cpu"],"calibration and 5.4B match")
    active=rows(BATCH/"upstream"/"calibration.csv")
    need(coeffs==[(int(x["targets"]),int(x["wait"])) for x in active],"online configuration uses the same audited integer coefficients")
    layout_reader.csv_file(HERE/"calibration.csv",audited)
    return coeffs


def bank_vector(before,after):
    out=[[0]*16 for _ in RANK_SOURCE]
    lookup={x:i for i,x in enumerate(RANK_SOURCE)}
    for key,now in after["banks"].items():
        name,rw,rank,bank=key
        i=lookup.get(name)
        if i is None or (i<4 and rw):
            continue
        n=raw.dvalue(before["banks"].get(key,{}),now,"scheduled")
        need(n>=0,name,rw,rank,bank,"negative realized service")
        out[i][rank*8+bank]+=n
    return out


def p_state(vectors):
    n=list(map(sum,vectors))
    r=[]
    for i in range(4):
        if min(n[i],n[4],n[5])<32:
            r.append((None,None))
        else:
            r.append(tuple(Fraction(sum(a*b for a,b in zip(vectors[i],vectors[j],strict=True)),n[i]*n[j]) for j in (4,5)))
    mask=sum(1<<i for i,p in enumerate(r) if p[0] is not None)
    modes=[max(p) if p[0] is not None else None for p in r]
    rmax=max((p for p in modes if p is not None),default=None)
    amax=max(((x+y)/2 for x,y in r if x is not None),default=None)
    return dict(P=rmax,A=amax,mask=mask,R=r,components=modes,totals=n)


def s_state(a,b,reference):
    vectors=[]
    for i,(earlier,later) in enumerate(zip(a["cpu"],b["cpu"],strict=True)):
        targets=raw.dvalue(earlier,later,"targets")
        wait=raw.dvalue(earlier,later,"target_ticks")
        ct,cw=reference[i]
        value=Fraction(wait*ct,targets*cw) if targets>=32 else None
        vectors.append((value,targets,wait))
    active=[(i,r) for i,(r,_,_) in enumerate(vectors) if r is not None]
    best=max(active,key=lambda ri:(ri[1],-ri[0]),default=None)
    return dict(S=best[1] if best else None,leader=best[0] if best else None,results=vectors,
                mask=sum(1<<i for i,_ in active))


def base_read(path,spec):
    schema=raw.load(path/"probe_schema.json")
    meta=raw.load(path/"run.json")
    argv,opts=raw.read_launch(path)
    end=EPOCH+spec["windows"]*STEP
    bypass=spec["family"]=="U"
    _,firmware=raw.hardware(path,meta,opts,bypass,end)
    clocks=raw.clocks(path,500,300,end)
    need(argv[0]==(BATCH/"new_binary.txt").read_text(encoding="utf-8").strip(),path,"declared actual gem5 binary")
    need((int(opts["dynamic-phase-us"]),int(opts["blind-first-cpu3-us"]),int(opts["stream-fps"]),meta["mapping_layout"],
          int(opts["budget-period"]))==(500,300,75,spec["layout"],spec["period"]),path,"same enrolled inputs and base issue interval")
    need(not any(opts.get(k) for k in ("feedback-baseline","budget-track","replay-budget")) and
         not meta["feedback"] and not meta["replay_periods"],path,"legacy feedback/replay path disabled")
    expected_action=None if spec["family"] in HOLD else spec["mode"]
    need(opts.get("direction-mode")==meta["online_mode"]==expected_action and int(opts.get("block-us",4))==4,
         path,"declared effective controller",expected_action)
    points,fine,ph=raw.probes(path,schema,end)
    native,ns=raw.stats(path,schema,end)
    raw.segments(points,native,75,bypass)
    devices=raw.endpoints(path,points,native,schema,end)
    evidence=raw.receipt(path,ns,ph)
    mapping=layout_reader.mapping_audit(path,spec)
    return dict(path=path,meta=meta,schema=schema,opts=opts,firmware=firmware,clocks=clocks,points=points,fine=fine,
                native=native,devices=devices,evidence=evidence,mapping=mapping,end=end,active=not bypass,spec=spec)


def causal(info,coeffs,forced_windows=None):
    """Compute both inputs from raw counters and derive the settings for each next window."""
    spec=info["spec"]
    family=spec["family"]
    base=spec["period"]
    points=info["points"]
    count=spec["windows"]
    arm=tuple(forced_windows or ())
    need(family=="PM" or not arm,spec,"external window plan is PM only")
    pm=set(arm)
    need(len(pm)==len(arm) and all(6<=j<=count for j in pm),spec,"unique supported PM windows",arm)
    used=set()
    last=0
    previous_period=base
    enabled=False
    planned={j:(base,False) for j in range(1,count+1)}
    details=[]
    for k in range(5,count):
        j=k+1
        vec=bank_vector(points[k-5],points[k])
        probe=p_state(vec)
        wait=s_state(points[k-1],points[k],coeffs)
        previous=enabled
        if family in P_GATE and probe["P"] is not None:
            enabled=probe["P"]>P_CUT
        quota=(j-6)//10
        has_space=quota not in used
        apart=not last or j-last>=5
        danger=wait["S"] is not None and wait["S"]>S_CUT
        cap=len(used)>=40
        active_s=family in ("S","PS") and danger and has_space and apart and not cap
        forced=family=="PM" and j in pm
        pulse=active_s or forced
        need(not pulse or has_space and apart and not cap,spec,j,"each budgeted action meets spacing and quota")
        reason=("scheduled" if forced else "other") if family=="PM" else (
                ("missing" if wait["S"] is None else "normal" if not danger else "block" if not has_space else
                 "spacing" if not apart else "cap" if cap else "pulse") if family in ("S","PS") else "disabled")
        next_period=base+int(pulse)
        planned[j]=(next_period,enabled)
        details.append(dict(k=k,window=j,tick=points[k]["tick"],vectors=vec,p=probe,s=wait,old_on=previous,
                            on=enabled,high=danger,quota=quota,free_block=has_space,apart=apart,cap=cap,
                            s_fired=active_s,pm_fired=forced,old_period=previous_period,period=next_period,
                            reason=reason,last=last,used=len(used)))
        if pulse:
            used.add(quota)
            last=j
        previous_period=next_period
    need(sum(r["s_fired"] for r in details)<=40,spec,"bounded online actions")
    return planned,details


def gate_windows(info,planned):
    spec=info["spec"]
    case=spec["case"]
    fine=info["fine"]
    period0=spec["period"]
    detailed=spec["family"] not in HOLD
    primary=EPOCH+(period0-50000%period0)*1000 if info["active"] else 0
    need(fine[0]["gate"]["next_slot"]==primary and fine[0]["gate"]["period"]==period0,
         case,"preserved warm-up slot",fine[0]["gate"],primary)
    if detailed:
        expected=[EPOCH+(t+offset)*US for t in range(0,spec["windows"]*100,20) for offset in (0,4)]+[info["end"]]
    else:
        expected=list(range(EPOCH,info["end"]+1,STEP))
    need([v["tick"] for v in fine]==expected,case,"complete event clock",len(fine),len(expected))
    total=Counter()
    effects=[]
    actions=[]
    for a,b in zip(fine,fine[1:]):
        begin,end=a["tick"],b["tick"]
        j=(begin-EPOCH)//STEP+1
        t=(begin-EPOCH)//US
        period,enabled=planned[j]
        mask=1<<(t//20%2) if enabled and t%20<4 else 0
        ga,gb=a["gate"],b["gate"]
        need(a["after_period"]==gb["period"]==period and a["after"]==[mask,0] and gb["mask"]==mask and
             not ga["borrow"] and not gb["borrow"],case,j,t,"causal period/mask at fine evidence boundaries",
             a["after_period"],a["after"],period,mask)
        first=ga["next_slot"]
        unit=period*1000
        need(bool(first)==info["active"] and (not first or first>begin),case,j,t,"outstanding slot direction")
        n=1+(end-first)//unit if first and end>=first else 0
        tail=first+n*unit if first else 0
        d=raw.gate_interval(a,b)
        need(d["slots"]==n and gb["next_slot"]==tail and min(d.values())>=0,case,j,t,"true scheduled opportunity count",d,n,tail)
        need(d["slots"]==d["grants"]+d["natural_idle"]+d["gate_idle"] and
             d["slots"]==d["natural_idle"]+sum(d[k] for k in d if k.startswith("candidate")) and
             d["grants"]==sum(d[k] for k in ("grant0","grant1","grant_isp","grant_display")) and
             d["gate_idle"]==d["blocked0"]+d["blocked1"] and not d["borrowed0"] and not d["borrowed1"],
             case,j,t,"no borrowing and exact slot ledger",d)
        for i in range(2):
            masked=bool(mask&(1<<i))
            need(d[f"grant{i}"]==d[f"candidate{i}"]-d[f"blocked{i}"] and
                 d[f"grant{i}" if masked else f"blocked{i}"]==0,case,j,t,i,"routed and filtered eligible NPU",d)
            if masked:
                total[f"mask{i}_ps"]+=end-begin
                total[f"mask{i}_slots"]+=n
        need(all(d["grant_"+m]==d["candidate_"+m] for m in ("isp","display")),case,j,t,"video untouched",d)
        is_boundary=bool(n and first+(n-1)*unit==end)
        if is_boundary and (b["after_period"],b["after"][0])!=(period,mask):
            total["boundary_control_slots"]+=1
        total.update(d)
        if (ga["period"],ga["mask"])!=(period,mask):
            actions.append(dict(tick=begin,initial_period=ga["period"],period=period,initial_mask=ga["mask"],mask=mask,
                                next_slot=first,first_new_interval_end=first+unit if first else 0))
        effects.append(dict(slice=j,begin_tick=begin,end_tick=end,period=period,mask=mask,first_due_tick=first,
                            next_due_tick=tail,slot_at_end=int(is_boundary),**d))
    last=fine[-1]
    need(last["after_period"]==last["gate"]["period"] and last["after"]==[last["gate"]["mask"],0],
         case,"final decision is not issued just after the ROI")
    raw.control_ledger(info["path"],info["schema"],actions)
    return total,effects,actions


def verify_decisions(info,recomputed):
    path=info["path"]
    seen=json_rows(path,"bank_decisions.jsonl")
    need(len(seen)==len(recomputed),path,"decision count",len(seen),len(recomputed))
    output=[]
    for observed,expected in zip(seen,recomputed,strict=True):
        p,s=expected["p"],expected["s"]
        k,j=expected["k"],expected["window"]
        need((observed["k"],observed["j"],observed["t"])==(k,j,100*k),path,"stable decision tick",k,observed["t"])
        need(observed["vectors"]==expected["vectors"] and observed["n"]==p["totals"],path,k,"real rolling bank cohort")
        need(observed["observations"]==[[t,w] for _,t,w in s["results"]],path,k,"actual one-window matched L1D counts")
        fields=dict(prev_gate=int(expected["old_on"]),prev_period=expected["old_period"],last=expected["last"],used=expected["used"],
                    p_valid=p["mask"],s_valid=s["mask"],leader=s["leader"] if s["leader"] is not None else -1,
                    on=int(expected["on"]),high=int(expected["high"]),same=int(not expected["free_block"]),
                    close=int(not expected["apart"]),cap=int(expected["cap"]),pulse=int(expected["s_fired"] or expected["pm_fired"]),
                    reason=expected["reason"],period=expected["period"])
        for fe,v in fields.items():
            need(observed[fe]==v,path,k,fe,observed[fe],v)
        exact(observed["P"],p["P"],path,k,"P")
        exact(observed["S"],s["S"],path,k,"S")
        row=dict(case=info["spec"]["case"],k=k,j=j,t=100*k,tick=expected["tick"],A=show(p["A"]),P=show(p["P"]),S=show(s["S"]),**fields)
        for i in range(4):
            a,b=p["R"][i]
            r=observed["R"][i]
            x,targets,wait=s["results"][i]
            exact(observed["Si"][i],x,path,k,i,"S_i")
            if a is None:
                need(not r,path,k,i,"ineligible CPU's P score not available")
            else:
                need(len(r)==2,path,k,i,"exact two R values")
                for n,(z,v) in enumerate(zip(r,(a,b),strict=True)):
                    exact(z,v,path,k,i,n,"R_ij")
            row.update({f"R{i}0":show(a),f"R{i}1":show(b),f"S{i}":show(x),f"targets{i}":targets,f"wait{i}":wait,
                        f"cpu_service{i}":p["totals"][i]})
        row.update({tag:"|".join(map(str,seq)) for tag,seq in zip(RANK_SOURCE,expected["vectors"],strict=True)})
        output.append(row)
    return output


def pm_schedule(count):
    """Minimize distance with exact tie-breaking on the full ordered sequence."""
    need(0<=count<=40,"PS duty count",count)
    possible={None:(0,())}
    pattern=(1,5,2,4,3,0)
    for i in range(count):
        start=6+i*395//count
        finish=6+(i+1)*395//count
        chosen=start+(finish-start)*pattern[i%len(pattern)]//6
        successors={}
        for x in range(start,finish):
            candidates=[]
            block=(x-6)//10
            for current,(penalty,chain) in possible.items():
                if current is None or (x-current>=5 and block>(current-6)//10):
                    candidates.append((penalty+abs(x-chosen),(*chain,x)))
            if candidates:
                successors[x]=min(candidates)
        need(bool(successors),count,i,"compatible bounded schedule exists")
        possible=successors
    return min(possible.values())[1]


def verified_pm(spec,info,prior_ps):
    proof=prior_ps["summary"]
    need(proof["family"]=="PS" and proof["layout"]==spec["layout"] and proof["base_period"]==spec["period"] and
         proof["pulse_windows"]==len(prior_ps["pulse_indices"]),spec,"matched real PS count only")
    frozen=pm_schedule(proof["pulse_windows"])
    pm=BATCH/"pm"/(spec["case"]+".json")
    receipt=raw.load(pm)
    digest=raw.hash_file(pm)[1]
    need(digest==pm.with_suffix(".sha256").read_text(encoding="utf-8").split()[0],pm,"locked PM file bytes")
    need(tuple(receipt["windows"])==frozen and info["opts"].get("pm-windows")==(
        ",".join(map(str,frozen)) if frozen else "none"),pm,"same count and optimal predeclared spacing",frozen,receipt["windows"])
    return frozen,digest


def verify_openings(info,planned):
    path=info["path"]
    labels=info["schema"]["gate"]
    evidence=json_rows(path,"openings.jsonl")
    need([r[0] for r in evidence]==list(range(1,info["spec"]["windows"]+1)),path,"one actual opening trace per window")
    receipts=[]
    for i,(j,series) in enumerate(evidence):
        point=info["points"][i]
        end=info["points"][i+1]["gate"]
        previous=point["gate"]
        p,on=planned[j]
        mask=1<<((j-1)*5%2) if on else 0
        need(len(series)==(4 if info["active"] else 0),path,j,"first four actual opportunities",len(series))
        for number,raw_after in enumerate(series,1):
            after=raw.fields(labels,raw_after)
            at=after["tick"]
            need(at==previous["next_slot"] and after["next_slot"]==at+p*1000 and after["period"]==p and after["mask"]==mask and
                 not after["borrow"] and point["tick"]<at<point["tick"]+4*US,path,j,number,"actual same-window opening cadence",after)
            d=raw.gate_interval({"gate":previous},{"gate":after})
            c=[d[k] for k in ("candidate0","candidate1","candidate_isp","candidate_display")]
            owner=next((i for i,n in enumerate(c) if n),None)
            need(d["slots"]==1 and min(d.values())>=0 and sum(c)+d["natural_idle"]==1 and
                 d["grants"]==sum(d[k] for k in ("grant0","grant1","grant_isp","grant_display")) and
                 d["grants"]+d["gate_idle"]+d["natural_idle"]==1 and not (d["borrowed0"] or d["borrowed1"]),
                 path,j,number,"one actual opportunity conserved",d)
            for n in range(2):
                blocked=int(owner==n and (mask&(1<<n))!=0)
                need(d[f"blocked{n}"]==blocked and d[f"grant{n}"]==c[n]-blocked,path,j,number,n,"no unintended new grant",d)
            need(d["candidate_isp"]==d["grant_isp"] and d["candidate_display"]==d["grant_display"],path,j,number,"video opening")
            need(min(end[k]-after[k] for k in raw.GATE)>=0,path,j,number,"opening values are part of true closing totals")
            receipts.append(dict(slice=j,seq=number,observed_tick=at,next_slot_tick=after["next_slot"],period=p,mask=mask,
                                 candidate=owner if owner is not None else "none",**d))
            previous=after
    return receipts


def verify_first_blocks(info,effects):
    path=info["path"]
    labels=info["schema"]["gate"]
    want={}
    for row in effects:
        if row["gate_idle"]:
            want.setdefault(row["slice"],row)
    logged=json_rows(path,"first_block.jsonl")
    need(len(logged)==len(want),path,"one first actual block per window",len(logged),len(want))
    result=[]
    ends=[r["end_tick"] for r in effects]
    for (start,prev,after),(j,w) in zip(logged,want.items(),strict=True):
        need(start==100*(j-1),path,j,"real post-event trace label",start)
        a,b=raw.fields(labels,prev),raw.fields(labels,after)
        at=b["tick"]
        k=bisect_left(ends,at)
        need(k<len(effects) and effects[k]==w,path,j,"first block occurs in earliest occupied interval",at,w)
        unit=w["period"]*1000
        delta=at-w["first_due_tick"]
        i=0 if w["blocked0"] else 1
        need(0<=delta<=(w["slots"]-w["gate_idle"])*unit and delta%unit==0 and a["next_slot"]==at and
             b["next_slot"]==at+unit and a["mask"]==b["mask"]==1<<i and a["period"]==b["period"]==w["period"] and
             not (a["borrow"] or b["borrow"]),path,j,"observed actual slot cadence",a,b)
        lo,hi=(row["gate"] for row in info["fine"][k:k+2])
        transitions=raw.gate_interval({"gate":a},{"gate":b})
        need(a["gate_idle"]==lo["gate_idle"] and a["slots"]-lo["slots"]==delta//unit and
             min(a[p]-lo[p] for p in raw.GATE)>=0 and min(hi[p]-b[p] for p in raw.GATE)>=0 and
             all(transitions[x]==int(x in ("slots","gate_idle",f"blocked{i}",f"candidate{i}")) for x in raw.GATE),
             path,j,"trace has a first blocked request with no replacement",transitions)
        result.append(dict(slice=j,first_block_tick=at,first_block_source=i,preceding_tick=a["tick"],
                           next_slot_tick=b["next_slot"],allocated_period=w["period"]))
    return result


def paired_window_counts(x,u,summary):
    here=x["points"]
    base=u["points"]
    case=x["spec"]["case"]
    lows=[]
    result=[]
    for j,(a,b,c,d) in enumerate(zip(here,here[1:],base,base[1:]),1):
        row=dict(case=case,slice=j,begin_tick=a["tick"],end_tick=b["tick"])
        bits=0
        for i in range(4):
            vals={k:raw.dvalue(a["cpu"][i],b["cpu"][i],k) for k in raw.CPU}
            refs={k:raw.dvalue(c["cpu"][i],d["cpu"][i],k) for k in raw.CPU}
            row.update({f"cpu{i}_{k}":v for k,v in vals.items()})
            row.update({f"base_cpu{i}_{k}":v for k,v in refs.items()})
            p,q=vals["inst"]*refs["cycles"],refs["inst"]*vals["cycles"]
            need(min(p,q)>0,case,j,i,"positive paired workload")
            bits |= int(10*p<9*q)<<i
            row[f"cpu{i}_ratio"]=show(Fraction(p,q))
        mask=format(bits,"x")
        lows.append(mask)
        row.update(mask=mask,low=int(bool(bits)),**raw.gate_interval(a,b))
        for dev in range(4):
            branch="npu" if dev<2 else "stream"
            old,now=(q[branch][dev%2] for q in (a,b))
            for key,s,t in zip(("new","accept","response","reject","retry","inflight","retained"),raw.transfer(old,dev),raw.transfer(now,dev),strict=True):
                row[f"device{dev}_{key}"]=t-s
            if dev<2:
                row[f"npu{dev}_tiles"]=raw.dvalue(old,now,"complete_lifetime")
            else:
                for key in ("raster","delivered","overflow","underflow"):
                    row[f"stream{dev-2}_{key}"]=raw.dvalue(old,now,key)
        result.append(row)
    need("".join(lows)==summary["low_mask"],case,"integer short-retention recomputation")
    return result


def roster():
    table=BATCH/"manifest.csv"
    result={}
    smokes={}
    for record in rows(table):
        label=record["case"]
        mode,layout=record["mode"],record["addr"]
        is_smoke=record["kind"]=="smoke"
        require_id=f"e75{layout}-{mode}"+("-smoke" if is_smoke else "")
        need(label==require_id and layout in INPUTS and (record["layout"],record["phase"],record["hz"],record["seed"],record["block"])==(
            "A","500","75","e","4"),record,"registered physical experiment")
        if mode=="cpu-only":
            family,period="U",24
        elif mode=="fixed42":
            family,period="FIXED42",42
        else:
            a=re.fullmatch(r"(fixed|ps|pm|p|s)(39|40)",mode)
            need(a is not None,record,"declared scope")
            t,q=a.groups()
            family="F" if t=="fixed" else t.upper()
            period=int(q)
        windows=20 if is_smoke else 400
        base=f"e75{layout}-cpu-only"
        need((int(record["window_us"]),record["u"],int(record["base"]))==(windows*100,base,period),record,"configuration and denominator")
        b0,b1=map(int,layout[1:].split("_"))
        spec=dict(case=label,layout=layout,b0=b0,b1=b1,mode=mode,family=family,period=period,baseline=base,
                  kind=record["kind"],windows=windows)
        target=smokes if is_smoke else result
        need(label not in target,record,"unique real role")
        target[label]=spec
    expected={(mode,period):5 for mode in "F P S PS PM".split() for period in (39,40)}|{("U",24):5,("FIXED42",42):5}
    need(Counter((r["family"],r["period"]) for r in result.values())==expected and len(result)==60 and
         sum(r["kind"]=="main" for r in result.values())==50 and sum(r["kind"]=="control" for r in result.values())==10,
         table,"60 physical cases including 10 PM controls",len(result))
    need(set(smokes)=={"e75B1024_000-ps40-smoke","e75B512_512-ps40-smoke"},table,"two independent short PS trials")
    return result,smokes


def read_attempt(spec):
    return layout_reader.tagged_attempt(BATCH,spec["case"])


def reference_name(spec):
    if spec["mode"] in ("cpu-only","fixed40","fixed42") and spec["kind"]!="smoke":
        return spec["case"]
    if spec["mode"]=="p40" and spec["kind"]!="smoke":
        return f"e75{spec['layout']}-prr"
    return None


def historical(info,effects,decisions):
    spec=info["spec"]
    label=reference_name(spec)
    if label is None:
        return None
    ref=layout_reader.tagged_attempt(OLD,label)
    need(ref is not None,spec["case"],"20 prespecified matched references",label)
    result=raw.compare_ref(info["path"],ref,info["schema"],info["points"],info["fine"],info["meta"],info["native"])
    _,fine,_=raw.probes(ref,raw.load(ref/"probe_schema.json"))
    need(fine==info["fine"],spec["case"],ref,"historical actual fine cutpoints")
    checked_p=0
    if spec["mode"]=="p40":
        previous=json_rows(ref,"bank_decisions.jsonl")
        for new,old in zip(decisions,previous,strict=True):
            need((new["t"],new["on"],new["prev_gate"],new["p_valid"])==(old["t"],old["on"],old["old"],old["valid"]) and
                 old["action"]==("rr" if new["on"] else "off"),spec["case"],new["k"],"equivalent historical P outputs")
            for q in ("A","P"):
                exact(old[q],None if new[q]=="NA" else Fraction(new[q]),spec["case"],new["k"],q,"same independent P cohort")
            need(old["vectors"]==[list(map(int,new[k].split("|"))) for k in RANK_SOURCE],spec["case"],new["k"],"same historical rolling cohorts")
            checked_p+=1
    return dict(case=spec["case"],reference=label,old_attempt=ref.name,windows=result["segments"],
                hard_points=result["snapshots"],fine_points=len(fine),edges=len(effects),historical_P_decisions=checked_p,differences=0)


def banks_and_transport(info,segments):
    points=info["points"]
    banks=[]
    sources=[]
    for j,(a,b) in enumerate(zip(points,points[1:]),1):
        before,native=info["native"].get((j-1)*STEP,{}),info["native"][j*STEP]
        for source,rw in b["source"]:
            p=a["source"][source,rw]
            q=b["source"][source,rw]
            src={k:raw.dvalue(p,q,k) for k in ("ingress","merged_or_forwarded","rejected","scheduled","useful_bytes","burst_bytes")}
            if src["ingress"] or src["scheduled"] or src["rejected"] or p["pending"] or q["pending"]:
                sources.append(dict(slice=j,source=source,rw="RW"[rw],start_pending=p["pending"],finish_pending=q["pending"],
                                    column_tail=q["column_max"],data_end_tail=q["data_end_max"],**src))
        for key,end in b["banks"].items():
            increments={k:raw.dvalue(a["banks"].get(key,{}),end,k) for k in end}
            if not increments["scheduled"]:
                continue
            name,rw,rank,bank=key
            banks.append(dict(slice=j,source=name,rw="RW"[rw],rank=rank,bank=bank,**increments))
        if segments:
            need(segments[j-1]["slots"]==raw.dvalue(before,native,"system.dma_budget.slots"),info["path"],j,"link native slots with raw window export")
    return sources,banks


def summaries_for_case(info,base,decs,totals,settings,blocks,actions,pm_sha):
    spec=info["spec"]
    case=spec["case"]
    if base is not None:
        pair=raw.compare_baseline(info["path"],base["path"],info["points"],info["opts"],info["clocks"],info["firmware"])
    else:
        pair={}
    a=info["points"][0]
    b=info["points"][-1]
    pulse_indices=[r["j"] for r in decs if r["pulse"]]
    gate_indices=[j for j,(_,enabled) in settings.items() if enabled]
    live=spec["family"]!="U"
    logs=Counter(r["reason"] for r in decs if r["high"] and not r["pulse"])
    out=dict(case=case,layout=spec["layout"],b0=spec["b0"],b1=spec["b1"],mode=spec["mode"],family=spec["family"],
             base_period=spec["period"],kind=spec["kind"],attempt=info["path"].name,base_case=spec["baseline"],
             windows=spec["windows"],gate_windows=len(gate_indices),changes=sum(r["on"]!=r["prev_gate"] for r in decs),
             highs=sum(r["high"] for r in decs),pulses=len(pulse_indices),pulse_windows=len(pulse_indices),
             rejected=sum(logs[k] for k in ("block","spacing","cap")),unserved_highs=sum(logs.values()),
             rejected_block=logs["block"],rejected_spacing=logs["spacing"],rejected_cap=logs["cap"],
             stale_p=sum(not r["p_valid"] for r in decs),missing_s=sum(not r["s_valid"] for r in decs),
             first_pulse_window=pulse_indices[0] if pulse_indices else "",first_gate_window=gate_indices[0] if gate_indices else "",
             period_actions=sum(r["initial_period"]!=r["period"] for r in actions),gate_actions=sum(r["initial_mask"]!=r["mask"] for r in actions),
             first_block_windows=len(blocks),first_block_tick=blocks[0]["first_block_tick"] if blocks else "",
             npu_grants=totals["grant0"]+totals["grant1"],isp_grants=totals["grant_isp"],display_grants=totals["grant_display"],
             stats_sha256=info["evidence"]["stats.txt"][1],command_sha256=info["evidence"]["command.txt"][1],pm_sha256=pm_sha)
    out.update({name:totals[name] for name in ("slots","grants","natural_idle","gate_idle","mask0_ps","mask1_ps","mask0_slots","mask1_slots",
                                                   "blocked0","blocked1","boundary_control_slots")})
    for i,dev in enumerate(info["devices"]):
        for key,target in (("tiles","tiles"),("max_gap_ps","gap_ps"),("new","grants"),("unfinished_credit_delta","credit_delta")):
            out[f"npu{i}_{target}"]=dev[key]
    out["tiles"]=out["npu0_tiles"]+out["npu1_tiles"]
    for i,dev in enumerate(("isp","display")):
        old,new=a["stream"][i],b["stream"][i]
        for key,native in (("due","raster"),("delivered","delivered"),("loss",("overflow","underflow")[i])):
            out[f"{dev}_{key}"]=raw.dvalue(old,new,native)
    if base:
        low=pair["low_slices"]
        clip=pair["cpu_pass"] and not (out["isp_loss"] or out["display_loss"])
        out.update(low_slices=low,low_core_slices=sum(pair["low_by_core"]),low_mask=pair["low_mask"],
                   worst_100us=pair["worst_slice"],longest_low_slices=pair["longest_low"],
                   min_ipc=min(a["ratio"] for a in pair["ipc"]),cpu_pass=int(pair["cpu_pass"]) if live else "",
                   media_pass=int(not (out["isp_loss"] or out["display_loss"])) if live else "",
                   pass_unlimited=int(clip) if live else "",**{f"pass{x}":int(clip and low<=x) if live else "" for x in (20,40,80)})
        for i,core in enumerate(pair["ipc"]):
            out.update({f"cpu{i}_{key}":count for key,count in core.items()})
    return out,pulse_indices,gate_indices


def compressed(path,data,header):
    layout_reader.protected(path)
    with gzip.open(path,"wt",encoding="utf-8",newline="") as f:
        out=csv.DictWriter(f,list(data[0]) if data else header,lineterminator="\n")
        out.writeheader()
        out.writerows(data)


def review_case(info,base,coeffs,out,prior_ps=None):
    layout_reader.protected(out)
    out.mkdir(parents=True,exist_ok=False)
    spec=info["spec"]
    planned=()
    pm_hash=""
    if spec["family"]=="PM":
        need(prior_ps is not None,spec,"not yet independently verified corresponding PS")
        planned,pm_hash=verified_pm(spec,info,prior_ps)
    else:
        need(not info["opts"].get("pm-windows"),spec,"no PM file on an online role")
    settings,decisions=causal(info,coeffs,planned)
    logged=verify_decisions(info,decisions)
    totals,effects,actions=gate_windows(info,settings)
    openings=verify_openings(info,settings)
    blocks=verify_first_blocks(info,effects)
    final,pulse_indices,gate_indices=summaries_for_case(info,base,logged,totals,settings,blocks,actions,pm_hash)
    paired=paired_window_counts(info,base,final) if base else []
    if base:
        confirmed=historical(info,effects,logged)
    else:
        confirmed=None
    src,bnk=banks_and_transport(info,paired)
    if paired:
        layout_reader.csv_file(out/"segments.csv",paired)
    layout_reader.csv_file(out/"decisions.csv",logged)
    layout_reader.csv_file(out/"edges.csv",effects)
    layout_reader.csv_file(out/"openings.csv",openings,(list(openings[0]) if openings else
                                                       ("slice","seq","observed_tick","next_slot_tick","period","mask","candidate",*raw.GATE)))
    layout_reader.csv_file(out/"first_blocks.csv",blocks,("slice","first_block_tick","first_block_source","preceding_tick","next_slot_tick","allocated_period"))
    compressed(out/"sources.csv.gz",src,("slice","source","rw","start_pending","finish_pending","column_tail","data_end_tail","ingress",
                                      "merged_or_forwarded","rejected","scheduled","useful_bytes","burst_bytes"))
    compressed(out/"banks.csv.gz",bnk,("slice","source","rw","rank","bank","scheduled","hit","no_open","different_open","entry_to_selection",
                                       "entry_to_column","entry_to_data_end","read_q_depth_sum","write_q_depth_sum","useful_bytes"))
    payload=dict(summary=final,pulse_indices=pulse_indices,gate_indices=gate_indices,history=confirmed,raw=info["evidence"],
                 decisions_checked=len(logged),fine_checked=len(effects),openings_checked=len(openings),
                 first_blocks_checked=len(blocks),classified=1)
    layout_reader.json_file(out/"receipt.json",payload)
    print("PASS",spec["case"],len(logged),"decisions",len(pulse_indices),"pulses",len(gate_indices),
          "gate windows",len(blocks),"first blocked opportunities",flush=True)
    return payload


def confirmed(spec):
    attempt=read_attempt(spec)
    if attempt is None:
        return None
    home=OUT/spec["case"]/attempt.name
    for path in sorted(home.glob("check-*"),reverse=True):
        rec=path/"receipt.json"
        if rec.is_file():
            return raw.load(rec)
    return None


def generation(spec,attempt):
    home=layout_reader.protected(OUT/spec["case"]/attempt.name)
    home.mkdir(parents=True,exist_ok=True)
    nums=[int(p.name.removeprefix("check-")) for p in home.glob("check-*")]
    return home/f"check-{(max(nums,default=0)+1):02d}"


def try_review(data,base,coeffs,prior=None):
    spec=data["spec"]
    out=generation(spec,data["path"])
    try:
        return review_case(data,base,coeffs,out,prior)
    except Exception:
        out.mkdir(parents=True,exist_ok=True)
        with (out/"error.log").open("x",encoding="utf-8") as f:
            f.write(traceback.format_exc())
        raise


def group_task(task):
    layout,requested,group,coeffs,force=task
    u_spec=group["cpu-only"]
    u=base_read(read_attempt(u_spec),u_spec)
    created={}
    for spec in sorted(requested,key=lambda a:(a["family"]=="PM",a["case"])):
        label=spec["case"]
        try:
            if not force and confirmed(spec) is not None:
                continue
            here=u if spec["family"]=="U" else base_read(read_attempt(spec),spec)
            ps=None
            if spec["family"]=="PM":
                psmode="ps"+str(spec["period"])
                ps=created.get(psmode) or confirmed(group[psmode])
                need(ps is not None,label,"the corresponding PS raw review must finish before PM")
            created[spec["mode"]]=try_review(here,u,coeffs,ps)
        except Exception:
            home=layout_reader.protected(OUT/label)
            home.mkdir(parents=True,exist_ok=True)
            n=len(list(home.glob("group-error-*.log")))+1
            with (home/f"group-error-{n:02d}.log").open("x",encoding="utf-8") as f:
                f.write(traceback.format_exc())
            raise


def paired_results(all_reviews):
    per_layout={}
    for x in all_reviews:
        q=x["summary"]
        per_layout.setdefault(q["layout"],{})[q["mode"]]=x
    pairs=[]
    effects=[]
    pm=[]
    collection=("ps40:p40","ps39:p39","ps39:p40","ps39:s39","ps40:s40","ps39:fixed39","ps40:fixed40",
                "ps40:pm40","ps39:pm39","ps39:fixed42","ps40:fixed42")
    for layout,modes in per_layout.items():
        for names in collection:
            am,bm=names.split(":")
            if am not in modes or bm not in modes:
                continue
            qa,qb=(modes[m]["summary"] for m in (am,bm))
            # Gate counts cannot stand in for actual new authorizations.
            n0,n1=(r["npu_grants"] for r in (qa,qb))
            d=abs(n0-n1)
            den=min(n0,n1)
            passed=int(qa["pass40"]==qb["pass40"]==1)
            pairs.append(dict(layout=layout,first=qa["case"],second=qb["case"],passes_both=passed,
                              d_tiles=qa["tiles"]-qb["tiles"],d_npu0=qa["npu0_tiles"]-qb["npu0_tiles"],
                              d_npu1=qa["npu1_tiles"]-qb["npu1_tiles"],d_low=qa["low_slices"]-qb["low_slices"],
                              d_grants=n0-n1,d_gate_windows=qa["gate_windows"]-qb["gate_windows"],
                              relative_grant_diff=show(Fraction(d,den)) if den else "NA",conflict=int(100*d>den) if den else "NA",
                              throughput_ratio=show(Fraction(qa["tiles"],qb["tiles"])) if passed and qb["tiles"] else "NA"))
        for b in (39,40):
            p_name,ps_name,pm_name,s_name,f_name=(prefix+str(b) for prefix in ("p","ps","pm","s","fixed"))
            if {p_name,ps_name,s_name,f_name}<=modes.keys():
                vals=[modes[m]["summary"] for m in (ps_name,p_name,s_name,f_name)]
                effect=dict(layout=layout,base_period=b)
                for k in ("low_slices","tiles","npu0_tiles","npu1_tiles","npu_grants","slots","isp_loss","display_loss"):
                    a,c,d,e=(x[k] for x in vals)
                    effect[k]=(a-c)-(d-e)
                effects.append(effect)
            if {ps_name,pm_name}<=modes.keys():
                ps,control=(modes[m] for m in (ps_name,pm_name))
                qa,qb=(v["summary"] for v in (ps,control))
                a,c=(v["pulse_indices"] for v in (ps,control))
                n=len(a)
                need(len(c)==n,layout,b,"PM actual pulse count equivalent")
                match=len(set(a)&set(c))
                gates=len(set(ps["gate_indices"])^set(control["gate_indices"]))
                dz=abs(qa["npu_grants"]-qb["npu_grants"])
                zz=min(qa["npu_grants"],qb["npu_grants"])
                pm.append(dict(layout=layout,base_period=b,ps=qa["case"],pm=qb["case"],N=n,overlaps=match,
                               overlap_share=show(Fraction(match,n)) if n else "NA",nontrivial=int(n>0 and match<n),
                               gate_track_differences=gates,new_grant_abs_delta=dz,grant_over_1pct=int(100*dz>zz) if zz else "NA",
                               may_confound=int(bool(gates or (zz and 100*dz>zz)))))
    return pairs,effects,pm


def aggregate(spec,require_full):
    settled=[r for row in spec.values() if (r:=confirmed(row)) is not None]
    trials=[r["summary"] for r in settled]
    history=[r["history"] for r in settled if r["history"]]
    if require_full:
        need(len(trials)==60 and len(history)==20,"all physical 60 and 20 linked regressions must be complete",len(trials),len(history))
    if trials:
        layout_reader.csv_file(HERE/"independent.csv",trials)
    layout_reader.csv_file(HERE/"regression.csv",history,("case","reference","old_attempt","windows","hard_points","fine_points","edges","historical_P_decisions","differences"))
    pairs,effects,controls=paired_results(settled)
    if require_full:
        need(len(pairs)==55 and len(effects)==len(controls)==10,"whole planned paired comparisons",len(pairs),len(effects),len(controls))
    for name,content in (("pair_comparisons.csv",pairs),("interactions.csv",effects),("pm.csv",controls)):
        if content:
            layout_reader.csv_file(HERE/name,content)
    coverage=[]
    for m in sorted({r["mode"] for r in trials if r["family"]!="U"}):
        group=[r for r in trials if r["mode"]==m]
        coverage.append(dict(mode=m,layouts=len(group),rankable=int(m not in ("pm39","pm40")),min_ipc=min(r["min_ipc"] for r in group),
                            worst_low=max(r["low_slices"] for r in group),**{k:sum(r[k] for r in group) for k in
                            ("pass20","pass40","pass80","pass_unlimited")}))
    if coverage:
        layout_reader.csv_file(HERE/"coverage.csv",coverage)
    print("REVIEW",len(trials),"main/control roles,",len(history),"historical matches,",len(controls),"verified PM/PS pairs",flush=True)


def smoke_reviews(smokes,coeffs,force):
    result=[]
    for label,spec in smokes.items():
        path=read_attempt(spec)
        need(path is not None and path.name=="attempt-02",label,"formal short attempt")
        absent=raw.load(path.parent/"attempt-01"/"receipt.json")
        need(absent["exit"]==2,label,"prior parameter-rejected attempt remains")
        completed=confirmed(spec)
        if completed is None or force:
            completed=try_review(base_read(path,spec),None,coeffs)
        result.append(completed["summary"])
    layout_reader.csv_file(HERE/"smoke.csv",result)


def verify_design():
    path=BATCH/"pm_design.csv"
    design=rows(path)
    need([int(r["n"]) for r in design]==list(range(41)),path,"N=0..40 precheck population")
    for row in design:
        n=int(row["n"])
        original=tuple(map(int,row["windows"].split("|"))) if row["windows"] else ()
        expected=pm_schedule(n)
        need(original==expected and len(expected)==n,path,n,"minimum cost with exact lexicographic tiebreak",original,expected)
    print("PASS 41 PM duty-count designs independently matched (N=0..40)",flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs",type=int,default=2)
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--smoke",action="store_true")
    p.add_argument("--check-plan",action="store_true")
    p.add_argument("--summarize",action="store_true")
    p.add_argument("--require-full",action="store_true")
    p.add_argument("--force",action="store_true")
    args=p.parse_args()
    need(1<=args.jobs<=4,"moderate offline audit parallelism")
    if args.check_plan:
        verify_design()
        return
    spec,smokes=roster()
    if args.smoke:
        smoke_reviews(smokes,calibration(),args.force)
        return
    if not args.summarize:
        all_group={}
        by_layout={}
        for r in spec.values():
            all_group.setdefault(r["layout"],{})[r["mode"]]=r
        for label in args.case or spec:
            r=spec[label]
            if not args.force and confirmed(r):
                continue
            source=read_attempt(r)
            denominator=read_attempt(spec[r["baseline"]])
            if not source or not denominator:
                need(not args.case,label,"selected attempt or denominator not yet archived")
                continue
            if r["family"]=="PM":
                p0=all_group[r["layout"]]["ps"+str(r["period"])]
                if not read_attempt(p0):
                    need(not args.case,label,"real corresponding PS yet unavailable")
                    continue
                if confirmed(p0) is None:
                    pending=by_layout.setdefault(r["layout"],{})
                    pending[p0["case"]]=p0
            by_layout.setdefault(r["layout"],{})[label]=r
        if by_layout:
            coeffs=calibration()
            with ProcessPoolExecutor(max_workers=args.jobs) as pool:
                list(pool.map(group_task,[(layout,list(batch.values()),all_group[layout],coeffs,args.force) for layout,batch in by_layout.items()]))
    aggregate(spec,args.require_full)


if __name__=="__main__":
    main()
