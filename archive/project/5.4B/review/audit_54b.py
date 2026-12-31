#!/usr/bin/env python3
"""Independent raw timing and intervention checks for SOC54B."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from fractions import Fraction
import gzip
import json
from pathlib import Path
import traceback

import core52 as raw
from reader_54b import (BATCH, HERE, HIST, INPUTS, EPOCH, STEP, US, attempt, sha,
                        indexed, need, protected, raw_run, read_json, rows, write_csv, write_json)


OUT=HERE/"cases"
WINDOWS={"1":(0,1),"3":(0,3),"5":(0,5),"2-5":(1,5)}
PROBE_SECTIONS=("tick","gate","header","cpu","source","banks","evict","npu","stream","request_state")


def json_rows(run,name):
    with raw.raw(run,name) as source:
        return [json.loads(line) for line in source]


def fractions_text(x):
    return f"{x.numerator}/{x.denominator}"


def signed(d):
    return -1 if d<0 else int(d>0)


def gates(run,k,step):
    path=run["path"]
    fine=run["fine"]
    period=run["period"]
    active=bool(run["points"][0]["gate"]["next_slot"])
    need([p["tick"] for p in fine]==list(range(EPOCH,run["end"]+1,STEP)),path,"exact dynamic control boundaries")
    need(fine[0]["gate"]["period"]==period and not fine[0]["gate"]["mask"] and
         fine[0]["gate"]["next_slot"]==(EPOCH+(period-50000%period)*1000 if active else 0),path,"warm-up carry-in")
    actions=[]
    results=[]
    prev=period
    for j,(a,b) in enumerate(zip(fine,fine[1:]),1):
        ps=period+step if k>0 and j==k+1 else period
        ga,gb=a["gate"],b["gate"]
        need(ga["period"]==prev and gb["period"]==ps and a["after_period"]==ps and a["after"]==[0,0] and
             not any(p[flag] for p in (ga,gb) for flag in ("mask","borrow")),path,j,"one window only and no Bank gate")
        first=ga["next_slot"]
        end=b["tick"]
        need(bool(first)==active and (not first or first>a["tick"]),path,j,"valid outstanding opportunity")
        n=0 if not first or first>end else (end-first)//(ps*1000)+1
        next0=first+n*ps*1000 if first else 0
        gm=raw.gate_interval(a,b)
        need(gm["slots"]==n and gb["next_slot"]==next0 and min(gm.values())>=0,path,j,"preserved slot and observed cadence",gm,n)
        need(gm["slots"]==gm["grants"]+gm["natural_idle"] and
             gm["grants"]==sum(gm[x] for x in ("grant0","grant1","grant_isp","grant_display")) and
             all(gm[f"grant{tail}"]==gm[f"candidate{tail}"] for tail in ("0","1","_isp","_display")) and
             not any(gm[x] for x in ("gate_idle","blocked0","blocked1","borrowed0","borrowed1")),
             path,j,"every opportunity and source conserved",gm)
        if ps!=prev:
            actions.append(dict(tick=a["tick"],initial_period=prev,period=ps,initial_mask=0,mask=0,
                                next_slot=first,first_new_interval_end=first+ps*1000))
        results.append(dict(slice=j,begin_tick=a["tick"],end_tick=end,period=ps,first_due_tick=first,
                            due_after_tick=next0,last_due_tick=(next0-ps*1000 if n else 0),
                            boundary_slot=int(bool(n) and next0-ps*1000==end),**gm))
        prev=ps
    need(fine[-1]["after"]==[0,0] and fine[-1]["after_period"]==fine[-1]["gate"]["period"]==period,
         path,"final nominal issue period")
    need([x["tick"] for x in actions]==([EPOCH+k*STEP,EPOCH+(k+1)*STEP] if k else []),path,"expected action and restore",actions)
    raw.control_ledger(path,run["schema"],actions)
    return results,actions


def openings(run,effects):
    path=run["path"]
    checked=json_rows(path,"openings.jsonl")
    need([r[0] for r in checked]==list(range(1,1+(run["end"]-EPOCH)//STEP)),path,"each observed slot-opening track")
    head=[]
    for (j,events),row,point in zip(checked,effects,run["points"][:-1],strict=True):
        pre=point["gate"]
        prev=tuple(pre[k] for k in ("slots","grants","grant0","grant1","grant_isp","grant_display"))
        first_due=row["first_due_tick"]
        need((4<=len(events)<=64) if first_due else not events,path,j,"captured real first ticks",len(events))
        first_grant=0
        for l,data in enumerate(events):
            at,next_at,p,*counts=data
            expected_tick=first_due+l*row["period"]*1000
            need((at,next_at,p)==(expected_tick,expected_tick+row["period"]*1000,row["period"]) and
                 point["tick"]<at<=row["end_tick"] and len(counts)==6,path,j,l,"actual first cadence",data,expected_tick)
            d=[n-v for n,v in zip(counts,prev,strict=True)]
            need(d[0]==1 and d[1] in (0,1) and min(d)>=0 and sum(d[2:])==d[1],
                 path,j,l,"opening real grant partition",d)
            if d[1] and not first_grant:
                first_grant=at
            if l>=3 and d[1]:
                need(l+1==len(events),path,j,l,"opening log must end on first grant after the minimum")
            if l+1==len(events) and len(events)<64:
                need(d[1]==1,path,j,l,"last opening before cap is a real grant")
            prev=counts
        younger=run["points"][j]["gate"]
        remaining=[younger[k]-v for k,v in zip(("slots","grants","grant0","grant1","grant_isp","grant_display"),prev,strict=True)]
        need(min(remaining)>=0 and sum(remaining[2:])==remaining[1],path,j,"opening remains within later aggregate")
        head.append(dict(slice=j,opening_slots=len(events),first_observed_slot=events[0][0] if events else 0,
                         first_observed_grant=first_grant,first_observed_next_slot=events[0][1] if events else 0))
    return checked,head


def bins(run,k,bypass):
    entries=json_rows(run["path"],"bins.jsonl")
    expected=[] if bypass else list(range(k+1,k+6)) if k else list(range(1,1+(run["end"]-EPOCH)//STEP))
    need([r[0] for r in entries]==expected,run["path"],"scope of actual 0.5-us observations")
    points=run["points"]
    result={}
    for j,r in entries:
        first=[n["complete_lifetime"] for n in points[j-1]["npu"]]
        last=[n["complete_lifetime"] for n in points[j]["npu"]]
        need(len(r)==200 and all(len(rec)==2 for rec in r) and r[-1]==last,run["path"],j,"bin endpoints")
        need(all(min(b[i]-a[i] for i in range(2))>=0 for a,b in zip([first,*r],r)),run["path"],j,"monotonic actual completion")
        result[j]=r
    return result


def pause_bounds(run,bins_,first,last,i):
    prior=run["points"][first-1]["npu"][i]["complete_lifetime"]
    by_bin=[p[i] for j in range(first,last+1) for p in bins_[j]]
    duration=(US//2)*len(by_bin)
    hit=[idx for idx,(a,b) in enumerate(zip([prior,*by_bin],by_bin),1) if b>a]
    if not hit:
        return duration,duration
    n=len(by_bin)
    deltas=[y-x for x,y in zip(hit,hit[1:])]
    lower=max([hit[0]-1,n-hit[-1],*(x-1 for x in deltas)])*US//2
    upper=min(duration,max([hit[0],n-hit[-1]+1,*(x+1 for x in deltas)])*US//2)
    need(0<=lower<=upper<=duration,"local pause bound",run["path"],first,last,i,lower,upper)
    return lower,upper


def raw_prefix(pulse,hold,k,pulse_open,hold_open):
    for j in range(k+1):
        a,b=pulse["points"][j],hold["points"][j]
        for key in PROBE_SECTIONS:
            need(a.get(key)==b.get(key),pulse["path"],j,key,"exact raw prefix")
        if 0<j<k:
            need((a["after"],a["after_period"])==(b["after"],b["after_period"]),pulse["path"],j,"prior effective controls")
        if j:
            need(pulse["stats"][j*STEP]==hold["stats"][j*STEP],pulse["path"],j,"native cumulative prefix")
    need(pulse_open[:k]==hold_open[:k],pulse["path"],"actual prefix slot openings")
    x,y=pulse_open[k][1][0],hold_open[k][1][0]
    need(x[0]==y[0] and x[3:]==y[3:] and x[2]!=y[2],pulse["path"],k,"preserved first event and grant at action boundary",x,y)
    for core in (1,3):
        ending=EPOCH+k*STEP
        p=[m for m in pulse["checks"][core] if m[1]<=ending]
        q=[m for m in hold["checks"][core] if m[1]<=ending]
        need(p==q,pulse["path"],k,core,"no divergent real switch markers in prefix")


def scopes(pulse,hold,u,start,stop):
    pu,ho,ba=(x["points"] for x in (pulse,hold,u))
    fields={"npu_grants":("gate",("grant0","grant1")),"slots":("gate",("slots",)),"isp_grants":("gate",("grant_isp",)),
            "display_grants":("gate",("grant_display",))}
    endpoint={}
    labels=[]
    for side,rows0 in (("pulse",pu),("hold",ho)):
        now,end=rows0[start-1],rows0[stop]
        r={name:sum(raw.dvalue(now[root],end[root],k) for k in keys) for name,(root,keys) in fields.items()}
        for i in range(2):
            r[f"t{i}"]=raw.dvalue(now["npu"][i],end["npu"][i],"complete_lifetime")
        r["tiles"]=r["t0"]+r["t1"]
        for i,dev,loss in ((0,"isp","overflow"),(1,"display","underflow")):
            for key,d in (("due","raster"),("delivered","delivered"),("loss",loss)):
                r[f"{dev}_{key}"]=raw.dvalue(now["stream"][i],end["stream"][i],d)
        ratios=[]
        for i in range(4):
            x,y=now["cpu"][i],end["cpu"][i]
            u0,u1=ba[start-1]["cpu"][i],ba[stop]["cpu"][i]
            v=Fraction(raw.dvalue(x,y,"inst")*raw.dvalue(u0,u1,"cycles"),raw.dvalue(u0,u1,"inst")*raw.dvalue(x,y,"cycles"))
            ratios.append(v)
        for i,v in enumerate(ratios):
            r[f"cpu{i}_ratio"]=v
        r.update(worst_ratio=min(ratios),worst_cpu=ratios.index(min(ratios)))
        low=[]
        for j in range(start,stop+1):
            item=0
            for i in range(4):
                x,y=rows0[j-1]["cpu"][i],rows0[j]["cpu"][i]
                u0,u1=ba[j-1]["cpu"][i],ba[j]["cpu"][i]
                if 10*raw.dvalue(x,y,"inst")*raw.dvalue(u0,u1,"cycles") < 9*raw.dvalue(u0,u1,"inst")*raw.dvalue(x,y,"cycles"):
                    item|=1<<i
            low.append(item)
        r.update(low=sum(bool(x) for x in low),low_core=sum(x.bit_count() for x in low),low_mask="".join(format(x,"x") for x in low))
        endpoint[side]=r
        labels.append(low)
    actual,original=labels
    return endpoint, sum(bool(x) and not y for x,y in zip(actual,original,strict=True)),sum(bool(y) and not x for x,y in zip(actual,original,strict=True))


def capture(run_input,k,step,bypass):
    label=run_input["case"]
    period,layout,first=INPUTS[run_input["input"]]
    p=attempt(BATCH,label)
    need(p is not None,label,"archived successful raw attempt")
    x=raw_run(p,24 if bypass else period,layout,first,bypass,run_input.get("window_us",40000))
    a=x["opts"]
    m=x["meta"]
    need((a.get("pulse-k","0"),a.get("pulse-step","0"),m["pulse_k"],m["pulse_step"])==(str(k),str(step),k,step) and
         not a.get("direction-mode") and m["online_mode"] is None and not m["feedback"] and not m["replay_periods"] and
         x["argv"][0]==(BATCH/"new_binary.txt").read_text(encoding="utf-8").strip(),p,"single pulse, no old governors or alternate binary")
    x["device_report"]=raw.endpoints(p,x["points"],x["stats"],x["schema"],x["end"])
    x["gate_rows"],x["action_rows"]=gates(x,k,step)
    x["opening_records"],x["opening_rows"]=openings(x,x["gate_rows"])
    x["bins"]=bins(x,k,bypass)
    return x


def compare_mapping(x,u):
    need((x["path"]/"mapping.json").read_bytes()==(u["path"]/"mapping.json").read_bytes() and
         x["firmware"]==u["firmware"] and x["meta"]["binaries"]==u["meta"]["binaries"],x["path"],u["path"],"paired allocator/ELF identity")


def old_receipt(case,x):
    period,_,_=INPUTS[case["input"]]
    case0=f"{case['input']}-fixed{period}" if case["mode"]=="hold" else case["case"]
    ref=attempt(HIST,case0)
    need(ref is not None,case["case"],"old matching attempt",case0)
    old=raw.compare_ref(x["path"],ref,x["schema"],x["points"],x["fine"],x["meta"],x["stats"])
    return dict(case=case["case"],original=case0,old_segments=old["segments"],native_prefix=old["segments"])


def totals(case,x,u):
    current=scopes(x,x,u,1,400)[0]["pulse"]
    a,b=x["points"][0],x["points"][-1]
    uu0,uu1=u["points"][0],u["points"][-1]
    low=current["low"]
    full=dict(**case,attempt=x["path"].name,base_case=u["path"].parent.name,
              low_slices=low,low_core_slices=current["low_core"],low_mask=current["low_mask"],
              min_ipc=float(current["worst_ratio"]),min_core=current["worst_cpu"],slots=current["slots"],
              grants=raw.dvalue(a["gate"],b["gate"],"grants"),npu_grants=current["npu_grants"],
              npu0_tiles=current["t0"],npu1_tiles=current["t1"],total_tiles=current["tiles"],
              isp_due=current["isp_due"],display_due=current["display_due"],isp_loss=current["isp_loss"],
              display_loss=current["display_loss"],isp_delivered=current["isp_delivered"],display_delivered=current["display_delivered"],
              isp_grants=current["isp_grants"],display_grants=current["display_grants"])
    stops=zip((0,1),x["device_report"],strict=True)
    for i,dev in stops:
        full[f"npu{i}_max_gap_ps"]=dev["max_gap_ps"]
        full[f"npu{i}_unfinished_credit_delta"]=dev["unfinished_credit_delta"]
        full[f"npu{i}_new"]=dev["new"]
        need(full[f"npu{i}_tiles"]==dev["tiles"],case["case"],i,"completion boundary")
    pass_cpu=current["worst_ratio"]>=Fraction(9,10)
    pass_video=not (current["isp_loss"] or current["display_loss"])
    for key,flag in (("cpu_pass",pass_cpu),("media_pass",pass_video),("pass20",pass_cpu and pass_video and low<=20),
                     ("pass40",pass_cpu and pass_video and low<=40),("pass80",pass_cpu and pass_video and low<=80),
                     ("pass_unlimited",pass_cpu and pass_video)):
        full[key]="" if case["mode"]=="cpu-only" else int(flag)
    for i in range(4):
        full.update({f"cpu{i}_inst":raw.dvalue(a["cpu"][i],b["cpu"][i],"inst"),
                     f"cpu{i}_cycles":raw.dvalue(a["cpu"][i],b["cpu"][i],"cycles"),
                     f"base_cpu{i}_inst":raw.dvalue(uu0["cpu"][i],uu1["cpu"][i],"inst"),
                     f"base_cpu{i}_cycles":raw.dvalue(uu0["cpu"][i],uu1["cpu"][i],"cycles"),
                     f"cpu{i}_ratio":float(current[f"cpu{i}_ratio"]),f"cpu{i}_ratio_exact":fractions_text(current[f"cpu{i}_ratio"])})
    return full


def effects(case,x,hold,u):
    k=case["k"]
    values=[]
    for span,(a,b) in WINDOWS.items():
        begin,end=k+1+a,k+b
        duo,new,cleared=scopes(x,hold,u,begin,end)
        p,h=duo["pulse"],duo["hold"]
        result=dict(case=case["case"],input=case["input"],k=k,spanned_start=begin,spanned_end=end,span=span,
                    new_low=new,cleared_low=cleared,hold_low=h["low"],pulse_low=p["low"],pulse_mask=p["low_mask"],hold_mask=h["low_mask"],
                    pulse_worst_core=p["worst_cpu"],hold_worst_core=h["worst_cpu"])
        keys=("low","tiles","slots","npu_grants","t0","t1","isp_due","display_due","isp_loss","display_loss",
              "isp_delivered","display_delivered","isp_grants","display_grants")
        result.update({"d_"+z:p[z]-h[z] for z in keys})
        need(result["d_low"]==new-cleared,case["case"],span,"separate new and cleared low windows")
        for alias,key in (("worst","worst_ratio"),*((f"cpu{i}",f"cpu{i}_ratio") for i in range(4))):
            d=100*(p[key]-h[key])
            result[f"d_{alias}_pp"]=float(d)
            result[f"d_{alias}_pp_exact"]=fractions_text(d)
        for i in range(2):
            p0,p1=pause_bounds(x,x["bins"],begin,end,i)
            h0,h1=pause_bounds(hold,hold["bins"],begin,end,i)
            result.update({f"pulse_gap{i}_lo_ps":p0,f"pulse_gap{i}_hi_ps":p1,f"hold_gap{i}_lo_ps":h0,f"hold_gap{i}_hi_ps":h1,
                           f"d_gap{i}_lo_ps":p0-h1,f"d_gap{i}_hi_ps":p1-h0})
        g=result["d_npu_grants"]
        for key in ("low","tiles"):
            d=result["d_"+key]
            result[f"{key}_per_100_abs_delta_grants"]=fractions_text(Fraction(100*d,abs(g))) if g else "NA"
            result[f"{key}_per_100_signed_delta_grants"]=fractions_text(Fraction(100*d,g)) if g else "NA"
        values.append(result)
    return values


def segment_evidence(x,u,summary):
    bank=[]
    full=[]
    for j,(a,b,u0,u1) in enumerate(zip(x["points"],x["points"][1:],u["points"],u["points"][1:]),1):
        line=dict(case=summary["case"],**x["gate_rows"][j-1])
        line.update({k:v for k,v in x["opening_rows"][j-1].items() if k!="slice"})
        line["mask"]=summary["low_mask"][j-1]
        for i in range(4):
            line.update({f"cpu{i}_{k}":raw.dvalue(a["cpu"][i],b["cpu"][i],k) for k in raw.CPU})
            line.update({f"base_cpu{i}_{k}":raw.dvalue(u0["cpu"][i],u1["cpu"][i],k) for k in raw.CPU})
        for dev in range(4):
            branch="npu" if dev<2 else "stream"
            x0,x1=a[branch][dev%2],b[branch][dev%2]
            for label,old,new in zip(("new","accepted","returned","rejected","retries","inflight","retained"),
                                      raw.transfer(x0,dev),raw.transfer(x1,dev),strict=True):
                line[f"device{dev}_{label}"]=new-old
            if dev<2:
                line[f"npu{dev}_tiles"]=raw.dvalue(x0,x1,"complete_lifetime")
            else:
                for key in ("raster","delivered","underflow","overflow"):
                    line[f"stream{dev-2}_{key}"]=raw.dvalue(x0,x1,key)
        full.append(line)
        for key,values in b["banks"].items():
            row={k:raw.dvalue(a["banks"].get(key,{}),values,k) for k in values}
            if row["scheduled"]:
                src,direction,rank,which=key
                bank.append(dict(case=summary["case"],slice=j,source=src,direction="RW"[direction],rank=rank,bank=which,**row))
    return full,bank


def cases(holds_only):
    combined={}
    for name in INPUTS:
        for mode in ("cpu-only","hold"):
            squ=f"{name}-{mode}"
            combined[squ]=dict(case=squ,input=name,mode=mode,k=0,step=0,pair="",role=mode,quality="")
    if holds_only:
        return combined,[]
    receipt=BATCH/"selection.csv"
    approval=rows(HERE/"lock_comparison.csv")
    need(len(approval)==24 and all(r["same"]=="1" and r["reference_sha256"]==sha(receipt) for r in approval),
         "completed independent lock and identical selection bytes are required")
    lock=rows(receipt)
    own=indexed(rows(HERE/"independent_selection.csv"),"pair")
    need(len(lock)==len(own)==24,"24 frozen selection pairs")
    for rec in lock:
        q=own[rec["pair"]]
        for key in ("input","T","action","band","signal","control","k","m","quality"):
            need(q[key]==rec[key],rec["pair"],key,"matching verified pair")
        for role,pick in (("signal","k"),("control","m")):
            name=rec[role]
            ip=rec["input"]
            need(name not in combined and name.startswith(ip+"-") and ip in INPUTS and 5<=int(rec[pick])<=395,rec["pair"],name)
            combined[name]=dict(case=name,input=ip,mode=name.removeprefix(ip+"-"),k=int(rec[pick]),
                                step=-1 if rec["action"]=="fast" else 1,pair=rec["pair"],role=role,quality=int(rec["quality"]))
    need(len(combined)==56,"56 physical selected runs",len(combined))
    return combined,lock


def persist_case(spec,x,u,hold):
    label=spec["case"]
    k=spec["k"]
    compare_mapping(x,u)
    proof={}
    if k:
        compare_mapping(x,hold)
        raw_prefix(x,hold,k,x["opening_records"],hold["opening_records"])
        local=effects(spec,x,hold,u)
        proof.update(native_prefix=k,hard_prefix=k+1,real_opening_prefix=k,
                     first_action_slot=x["opening_rows"][k]["first_observed_slot"],
                     first_action_grant=x["opening_rows"][k]["first_observed_grant"],
                     first_restore_slot=x["opening_rows"][k+1]["first_observed_slot"],
                     first_restore_grant=x["opening_rows"][k+1]["first_observed_grant"])
    else:
        local=[]
        proof.update(old_receipt(spec,x))
    entire=totals(spec,x,u)
    entire.update(stats_sha256=x["evidence"]["stats.txt"][1],command_sha256=x["evidence"]["command.txt"][1])
    output=protected(OUT/label/x["path"].name)
    output.mkdir(parents=True,exist_ok=True)
    segment,bank=segment_evidence(x,u,entire)
    write_csv(output/"segments.csv",segment)
    write_csv(output/"openings.csv",x["opening_rows"])
    write_csv(output/"actions.csv",x["action_rows"],("tick","initial_period","period","initial_mask","mask","next_slot","first_new_interval_end"))
    if local:
        write_csv(output/"effects.csv",local)
    with gzip.open(output/"banks_100us.csv.gz","wt",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,list(bank[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(bank)
    write_json(output/"receipt.json",dict(summary=entire,evidence=x["evidence"],proof=proof,slots=401,windows=400,effects=local))
    print("PASS",label,"k",k,"low",entire["low_slices"],"tiles",entire["total_tiles"],flush=True)


def review_group(args):
    name,items,by_name,force=args
    try:
        u_spec=by_name[f"{name}-cpu-only"]
        h_spec=by_name[f"{name}-hold"]
        u=capture(u_spec,0,0,True)
        h=capture(h_spec,0,0,False)
        for spec in items:
            tag=spec["case"]
            p=attempt(BATCH,tag)
            if not force and (OUT/tag/p.name/"receipt.json").is_file():
                continue
            try:
                x=u if spec["mode"]=="cpu-only" else h if spec["mode"]=="hold" else capture(spec,spec["k"],spec["step"],False)
                persist_case(spec,x,u,h)
            except Exception:
                output=protected(OUT/tag/p.name)
                output.mkdir(parents=True,exist_ok=True)
                j=len(list(output.glob("error-*.log")))+1
                with (output/f"error-{j:02d}.log").open("x",encoding="utf-8") as f:
                    f.write(traceback.format_exc())
                raise
    except Exception:
        output=protected(OUT/name)
        output.mkdir(parents=True,exist_ok=True)
        j=len(list(output.glob("batch-error-*.log")))+1
        with (output/f"batch-error-{j:02d}.log").open("x",encoding="utf-8") as f:
            f.write(traceback.format_exc())
        raise


def pair_effects(lock,values):
    compare={(v["case"],v["span"]):v for v in values}
    need(len(compare)==len(values),"one actual case/span observation")
    result=[]
    for pair in lock:
        for span in WINDOWS:
            x=compare.get((pair["signal"],span))
            y=compare.get((pair["control"],span))
            if x is None or y is None:
                continue
            line=dict(pair=pair["pair"],input=pair["input"],quality=pair["quality"],action=pair["action"],band=pair["band"],
                      signal=pair["signal"],control=pair["control"],k=int(pair["k"]),m=int(pair["m"]),span=span)
            for key,value in x.items():
                if not key.startswith("d_") or key.endswith("_exact"):
                    continue
                name="diff_"+key[2:]
                if key.endswith("_pp"):
                    delta=Fraction(x[key+"_exact"])-Fraction(y[key+"_exact"])
                    line[name]=float(delta)
                    line[name+"_exact"]=fractions_text(delta)
                elif key.startswith("d_gap"):
                    if key.endswith("_lo_ps"):
                        line[name]=value-y[key.replace("_lo_ps","_hi_ps")]
                    elif key.endswith("_hi_ps"):
                        line[name]=value-y[key.replace("_hi_ps","_lo_ps")]
                else:
                    line[name]=value-y[key]
            line.update(low_direction=signed(line["diff_low"]),tiles_direction=signed(line["diff_tiles"]))
            g=line["diff_npu_grants"]
            for key in ("low","tiles"):
                d=line["diff_"+key]
                line[f"{key}_per100_abs_diff_grants"]=fractions_text(Fraction(100*d,abs(g))) if g else "NA"
                line[f"{key}_per100_signed_diff_grants"]=fractions_text(Fraction(100*d,g)) if g else "NA"
            result.append(line)
    return result


def summarize(spec,lock,require_full):
    included=[]
    for name in spec:
        source=attempt(BATCH,name)
        path=OUT/name/source.name/"receipt.json" if source else None
        if path and path.is_file():
            included.append(read_json(path))
    values=[r for q in included for r in q["effects"]]
    compare=pair_effects(lock,values)
    if require_full:
        need(len(included)==len(spec) and len(values)==192 and len(compare)==96,
             "all selected 56 cases, 192 local rows and 96 paired rows required",len(included),len(values),len(compare))
    if included:
        write_csv(HERE/"full_stats.csv",[r["summary"] for r in included])
        write_csv(HERE/"prefix_proof.csv",[dict(case=r["summary"]["case"],native_prefix=r["proof"]["native_prefix"],
                          old=r["proof"].get("original",""),hard_prefix=r["proof"].get("hard_prefix",""),
                          real_opening_prefix=r["proof"].get("real_opening_prefix",""),
                          first_action_slot=r["proof"].get("first_action_slot",""),first_action_grant=r["proof"].get("first_action_grant",""),
                          first_restore_slot=r["proof"].get("first_restore_slot",""),
                          first_restore_grant=r["proof"].get("first_restore_grant","")) for r in included])
    if values:
        write_csv(HERE/"effects.csv",values)
    if compare:
        write_csv(HERE/"pairs.csv",(r for r in compare if r["span"]=="5"))
        write_csv(HERE/"pairs_all.csv",compare)
    ordered=Counter((r["summary"]["mode"]=="cpu-only",r["summary"]["pass40"]) for r in included)
    print("REVIEW",len(included),"physical cases",len(values),"effects",len(compare),"pairs including alternate horizons; passes",ordered,flush=True)


def smoke():
    result=[]
    runs=[]
    for label,step in (("minus",-1),("plus",1)):
        case=f"e75O-{label}-smoke"
        try:
            x=capture(dict(case=case,input="e75O",window_us=1000),5,step,False)
        except Exception:
            n=len(list(HERE.glob(f"{case}-failure-*.log")))+1
            protected(HERE/f"{case}-failure-{n:02d}.log").write_text(traceback.format_exc(),encoding="utf-8")
            raise
        runs.append(x)
        first,restore=x["opening_records"][5][1][0],x["opening_records"][6][1][0]
        result.append(dict(case=case,attempt=x["path"].name,step=step,native_windows=len(x["stats"]),
                           action_tick=x["action_rows"][0]["tick"],first_slot=first[0],next_slot=first[1],
                           restore_tick=x["action_rows"][1]["tick"],restore_first_slot=restore[0],
                           restore_next_slot=restore[1],slots=sum(y["slots"] for y in x["gate_rows"]),
                           stats_sha256=x["evidence"]["stats.txt"][1],command_sha256=x["evidence"]["command.txt"][1]))
    a,b=runs
    raw_prefix(a,b,5,a["opening_records"],b["opening_records"])
    write_csv(HERE/"smoke.csv",result)
    print("PASS two 1-ms real engineering runs; same five-window prefix and first preserved event",flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs",type=int,default=2)
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--holds",action="store_true",help="review only the 8 input controls before any pulse")
    p.add_argument("--smoke",action="store_true",help="offline check of the two archived 1-ms engineering attempts")
    p.add_argument("--force",action="store_true")
    p.add_argument("--summarize",action="store_true")
    p.add_argument("--require-full",action="store_true")
    args=p.parse_args()
    if args.smoke:
        smoke()
        return
    need(1<=args.jobs<=4 and not (args.holds and args.require_full),"valid bounded review options")
    spec,lock=cases(args.holds)
    if not args.summarize:
        by_input={}
        for name in args.case or spec:
            case=spec[name]
            prefix=case["input"]
            here=attempt(BATCH,name)
            u=attempt(BATCH,f"{prefix}-cpu-only")
            h=attempt(BATCH,f"{prefix}-hold")
            if here and u and h:
                if args.force or not (OUT/name/here.name/"receipt.json").is_file():
                    by_input.setdefault(prefix,[]).append(case)
            else:
                need(not args.case,name,"attempt or its fixed hold/U matching references missing")
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(review_group,[(name,items,spec,args.force) for name,items in by_input.items()]))
    summarize(spec,lock,args.require_full)


if __name__=="__main__":
    main()
