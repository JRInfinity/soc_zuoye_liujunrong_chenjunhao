#!/usr/bin/env python3
"""Independent source and selection audit for 5.4B."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path

import core52 as raw
import source53a as old


HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
PROJECT = BATCH.parent
STAGE53A = PROJECT/"5.3A"
HIST = PROJECT/"5.1-5.2"
EPOCH = raw.EPOCH
STEP = raw.STEP
US = raw.US
INPUTS = {
    "e75O": (25,"O",300),
    "e75OS500": (25,"O",50),
    "e75SDn": (33,"SDn",300),
    "e75HDn": (40,"HDn",300),
}
MATCH_FIELDS = ("inst","cycles","targets","target_ticks","cross_targets","cross_ticks","native_misses","native_miss_ticks")
EXPECTED = {"e75O":(22,37,117),"e75OS500":(43,114,173),"e75SDn":(24,50,123),"e75HDn":(51,51,158)}
BANDS = ((5,134,70),(135,264,200),(265,395,330))


def need(ok,*note):
    if not ok:
        raise ValueError(note)


def rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def protected(path):
    need(path.resolve().is_relative_to(HERE.resolve()),path,"only the independent review directory is writable")
    return path


def write_csv(path,content,headers=None):
    data=list(content)
    fields=list(data[0]) if headers is None else headers
    path=protected(path)
    temp=path.with_name(path.name+".tmp")
    with temp.open("w",encoding="utf-8",newline="") as output:
        writer=csv.DictWriter(output,fields,lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    temp.replace(path)


def write_json(path,data):
    path=protected(path)
    temp=path.with_name(path.name+".tmp")
    temp.write_text(json.dumps(data,separators=(",",":"),ensure_ascii=False)+"\n",encoding="utf-8")
    temp.replace(path)


def indexed(data,key):
    result={r[key]:r for r in data}
    need(len(result)==len(data),"duplicate keys",key)
    return result


def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        while data:=f.read(1024*1024):
            h.update(data)
    return h.hexdigest()


def attempt(folder,case):
    for p in sorted((folder/"runs"/case).glob("attempt-*"),reverse=True):
        receipt=p/"receipt.json"
        if receipt.is_file():
            data=read_json(receipt)
            if data.get("exit")==0 and data.get("archive")=="verified":
                return p
    return None


def markers(run, first3):
    result={1:[],3:[]}
    path=run/"switches.tsv"
    with path.open(encoding="utf-8",newline="") as f:
        for r in csv.DictReader(f,delimiter="\t"):
            cpu,idx,a,b,delay=(int(r[k]) for k in ("cpu","phase_index","target_tick","actual_tick","error_ps"))
            need(cpu in result and idx==len(result[cpu]) and b-a==delay>=0 and r["state"]==("stream" if idx%2 else "compute"),
                 path,r,"genuine indexed markers")
            result[cpu].append((idx,a,b,r["state"]))
    for i in (1,3):
        desired=[EPOCH,*range(EPOCH+(50 if i==1 else first3)*US,EPOCH+400*STEP,500*US)]
        need([r[1] for r in result[i]]==desired,path,i,"absolute target marker grid")
    return result


def phase(marks,cpu,t0,t1,column):
    timeline=[(r[column],r[3]) for r in marks[cpu] if r[0]]
    if any(t0<tick<t1 for tick,_ in timeline):
        return "mixed"
    return next((state for tick,state in reversed(timeline) if tick<=t0),"compute")


def build_windows(fixed,base,cal,hold_marks,base_marks):
    need(len(fixed)==len(base)==1600,"400 four-core windows")
    values=[]
    low_streak=0
    for at in range(0,len(fixed),4):
        i=at//4+1
        t0,t1=EPOCH+(i-1)*STEP,EPOCH+i*STEP
        cores=[]
        mask=valid=0
        for j,(x,u) in enumerate(zip(fixed[at:at+4],base[at:at+4],strict=True)):
            need((x["slice"],x["begin_tick"],x["end_tick"],x["cpu"])==(i,t0,t1,j)==
                 (u["slice"],u["begin_tick"],u["end_tick"],u["cpu"]),"paired raw identity",i,j)
            low=10*x["inst"]*u["cycles"]<9*u["inst"]*x["cycles"]
            score=Fraction(x["target_ticks"]*cal[j][0],x["targets"]*cal[j][1]) if x["targets"]>=32 else None
            mask |= int(low)<<j
            valid |= int(score is not None)<<j
            cores.append((score,x,u))
        s=max((z[0] for z in cores if z[0] is not None),default=None)
        worst=next((j for j,(val,_,_) in enumerate(cores) if val==s and s is not None),None)
        low_streak=low_streak+1 if s is not None and s<Fraction(21,20) else 0
        record=dict(idx=i,begin_tick=t0,end_tick=t1,mask=format(mask,"x"),low=int(bool(mask)),
                    S_n=s.numerator if s is not None else "",S_d=s.denominator if s is not None else "",leader=worst if worst is not None else "",
                    above112=int(s is not None and s>Fraction(28,25)),valid_mask=valid,low_streak=low_streak)
        for j in (1,3):
            record.update({f"nominal{j}":phase(hold_marks,j,t0,t1,1),f"actual{j}":phase(hold_marks,j,t0,t1,2),
                           f"base_actual{j}":phase(base_marks,j,t0,t1,2)})
        for j,(s0,x,u) in enumerate(cores):
            record.update({f"cpu{j}_{k}":x[k] for k in MATCH_FIELDS})
            record.update({f"base_cpu{j}_{k}":u[k] for k in MATCH_FIELDS})
            record[f"cpu{j}_S"]=str(s0) if s0 is not None else "NA"
        values.append(record)
    return values


def compare53A(source, timeline, records):
    by_index={int(r["idx"]):r for r in records}
    need(len(by_index)==len(records)==400,source,"published window grid")
    names={"inst":"inst","cycles":"cycles","targets":"targets","target_ticks":"wait","cross_targets":"cross",
           "cross_ticks":"cross_wait","native_misses":"miss"}
    for w in timeline:
        j=w["idx"]
        old_w=by_index[j]
        need(int(w["mask"],16)==int(old_w["mask"]),source,j,"5.2 hexadecimal versus 5.3A integer mask",w["mask"],old_w["mask"])
        for out,orig in (("begin_tick","begin_tick"),("end_tick","end_tick"),
                         ("S_n","score_num"),("S_d","score_den"),("leader","leader"),("valid_mask","valid_mask"),
                         ("above112","alarm"),("low_streak","low_streak"),("nominal1","phase1_target"),
                         ("nominal3","phase3_target"),("actual1","cpu1_phase"),("actual3","cpu3_phase"),
                         ("base_actual1","u_cpu1_phase"),("base_actual3","u_cpu3_phase")):
            need(str(w[out])==old_w[orig],source,j,out,w[out],old_w[orig])
        for k,z in names.items():
            for cpu in range(4):
                for prefix,src in (("",""),("base_","u_")):
                    need(str(w[f"{prefix}cpu{cpu}_{k}"])==old_w[f"{src}cpu{cpu}_{z}"],
                         source,j,prefix,cpu,k,"4.2M-compatible exact count")


def source_history(jobs):
    calibration,proven=old.calibration(True)
    expected=rows(STAGE53A/"review"/"calibration_check.csv")
    for p,q in zip(proven,expected,strict=True):
        for key in ("cpu","inst","cycles","targets","target_ticks","cross_targets","cross_ticks","native_misses","native_miss_ticks","native_stats_sha256"):
            need(str(p[key])==q[key],key,"4.2M raw calibration versus 5.3A",p[key],q[key])
    write_csv(HERE/"calibration_54b.csv",proven)
    all_cases=indexed(rows(HIST/"summary.csv"),"case")
    selections=indexed([x for x in rows(HIST/"attempts.csv") if x["selected"]=="1"],"case")
    wanted=set()
    for name,(period,_,_) in INPUTS.items():
        wanted.update((f"{name}-fixed{period}",f"{name}-cpu-only"))
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        cache={name:(data,info) for name,data,info in pool.map(old.case_data,[(all_cases[k],selections[k],True) for k in sorted(wanted)])}
    published={case:[] for case in wanted}
    with (STAGE53A/"tables"/"windows.csv").open(encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            if r["case"] in published:
                published[r["case"]].append(r)
    historical_masks=indexed(rows(HIST/"low_masks.csv"),"case")
    timelines={}
    result=[]
    for name,(period,_,first3) in INPUTS.items():
        fixed,base=f"{name}-fixed{period}",f"{name}-cpu-only"
        fixed_raw,fixed_info=cache[fixed]
        base_raw,base_info=cache[base]
        need(all(fixed_info[k]==base_info[k] for k in ("mapping_sha256","firmware","phase_us","first_cpu3","hz")),
             fixed,base,"matching physical inputs, processors and phase")
        frm,brm=HIST/all_cases[fixed]["run"],HIST/all_cases[base]["run"]
        timeline=build_windows(fixed_raw,base_raw,calibration,markers(frm,first3),markers(brm,first3))
        compare53A(fixed,timeline,published[fixed])
        mask="".join(r["mask"] for r in timeline)
        need(mask==historical_masks[fixed]["low_mask"] and sum(t["low"] for t in timeline)==int(all_cases[fixed]["low_slices"]),
             fixed,"5.2 old integer IPC labels")
        values=(sum(t["low"] for t in timeline),sum(t["low_streak"]>=2 for t in timeline[:-1]),
                sum(t["above112"] for t in timeline[:-1]))
        need(values==EXPECTED[name],fixed,"frozen old low/eligible low/high",values,EXPECTED[name])
        timelines[name]=timeline
        result.append(dict(input=name,case=fixed,base=base,windows=len(timeline),low=values[0],low_eligible399=values[1],high399=values[2],
                           verified_probe_and_native=1,matched_53A=1,hold_stats_sha256=fixed_info["stats_sha256"],
                           u_stats_sha256=base_info["stats_sha256"]))
    write_csv(HERE/"historical_selected_inputs.csv",result)
    write_csv(HERE/"historical_windows.csv",(dict(input=k,**v) for k,ts in timelines.items() for v in ts))
    return calibration,cache,timelines,result


def whitelist(hold,cal,marks):
    """Selection consumes maturity and phase only. No U, IPC or future labels enter this table."""
    result=[]
    previous={"fast":False,"slow":False}
    prior_low=False
    for j in range(1,401):
        block=hold[4*(j-1):4*j]
        begin,end=EPOCH+(j-1)*STEP,EPOCH+j*STEP
        need(len(block)==4 and all(x["slice"]==j and x["begin_tick"]==begin and x["end_tick"]==end for x in block),
             "lock cohort grid",j)
        values=[(Fraction(r["target_ticks"]*cal[i][0],r["targets"]*cal[i][1]),i) for i,r in enumerate(block) if r["targets"]>=32]
        leading=max(values,key=lambda v:(v[0],-v[1]),default=None)
        score=leading[0] if leading else None
        low=score is not None and score<Fraction(21,20)
        high=score is not None and score>Fraction(28,25)
        fast=low and prior_low
        neutral=score is not None and not (low or high)
        data=dict(idx=j,S_n=score.numerator if score is not None else "",S_d=score.denominator if score is not None else "",
                  leader=leading[1] if leading else "",fast=int(fast),slow=int(high),neutral=int(neutral),
                  first_fast=int(fast and not previous["fast"]),first_slow=int(high and not previous["slow"]))
        for cpu in (1,3):
            past=[(r[0],r[2],r[3]) for r in marks[cpu] if r[2]<=end]
            need(bool(past),"phase state must have an actual marker by end of first window",cpu,j)
            idx,last,state=past[-1]
            had_switch=any(i>0 and begin<t<=end for i,t,_ in past)
            data.update({f"cpu{cpu}_last":last,f"cpu{cpu}_state":state,f"cpu{cpu}_switch":int(had_switch),
                         f"cpu{cpu}_elapsed":end-last})
        previous={"fast":fast,"slow":high}
        prior_low=low
        result.append(data)
    return result


def cost(x,y,used,left,right,center,action):
    k,m=x["idx"],y["idx"]
    identical=sum(x[f"cpu{c}_state"]==y[f"cpu{c}_state"] for c in (1,3))
    quality=(int(any(x[f"cpu{c}_switch"]!=y[f"cpu{c}_switch"] for c in (1,3))) if identical==2 else 3-identical)
    near=abs(k-m)<5 or any(abs(k-j)<5 or abs(m-j)<5 for j in used)
    delta=sum(abs(x[f"cpu{c}_elapsed"]-y[f"cpu{c}_elapsed"]) for c in (1,3))
    ordering=(max(left-k,k-right,0),quality,int(near),1-x[f"first_{action}"],abs(k-center),delta//(10*US),abs(k-m),k,m)
    return ordering,delta


def lock(input_id,period,table):
    points=table[4:395]
    used=set()
    final=[]
    for band,(left,right,center) in enumerate(BANDS,1):
        for action,label in (("fast","low"),("slow","high")):
            possible_x=[r for r in points if r[action] and r["idx"] not in used]
            possible_y=[r for r in points if r["neutral"] and r["idx"] not in used]
            need(possible_x and possible_y,input_id,band,action,"insufficient frozen candidate supply")
            (order,diff),x,y=min(((cost(x,y,used,left,right,center,action),x,y) for x in possible_x for y in possible_y),key=lambda p:p[0][0])
            gap,quality,near,not_first,offset,delay_bin,separation,k,m=order
            reasons=[tag for value,tag in ((gap,"outside_band"),(quality,"phase_quality"),(near,"windows_near"),(not_first,"not_first")) if value]
            used.update((k,m))
            row=dict(pair=f"{input_id}-{action}{band}",input=input_id,T=period,action=action,band=band,
                     signal=f"{input_id}-{label}{band}",control=f"{input_id}-neutral-{action}{band}",k=k,m=m,quality=quality,
                     outside_band=gap,near=near,not_first=not_first,center_distance=offset,delay_bucket=delay_bin,
                     phase_distance_ps=diff,separation=separation,reason="|".join(reasons) if reasons else "none",
                     signal_S=f"{x['S_n']}/{x['S_d']}",control_S=f"{y['S_n']}/{y['S_d']}")
            for cpu in (1,3):
                for label0,record in (("signal",x),("control",y)):
                    for state in ("state","switch","elapsed"):
                        row[f"{label0}_cpu{cpu}_{state}"]=record[f"cpu{cpu}_{state}"]
            final.append(row)
    need(len(used)==12,input_id,"no duplicate selected window")
    return final


def raw_run(run,period,layout,first3,bypass,window_us=40000):
    schema=read_json(run/"probe_schema.json")
    meta=read_json(run/"run.json")
    argv,opts=raw.read_launch(run)
    end=EPOCH+window_us*US
    _,firmware=raw.hardware(run,meta,opts,bypass,end)
    want_map="off" if layout=="O" else layout
    need((int(opts["budget-period"]),int(opts["dynamic-phase-us"]),int(opts["blind-first-cpu3-us"]),meta["mapping_layout"],
          cfg_rate(run))==(period,500,first3,want_map,75),run,"frozen configured inputs")
    checks=raw.clocks(run,500,first3,end)
    points,fine,p_hash=raw.probes(run,schema,end)
    stats,s_hash=raw.stats(run,schema,end)
    raw.segments(points,stats,75,bypass)
    evidence=raw.receipt(run,s_hash,p_hash)
    return dict(path=run,meta=meta,end=end,schema=schema,opts=opts,argv=argv,firmware=firmware,points=points,fine=fine,stats=stats,
                evidence=evidence,checks=checks,period=period)


def cfg_rate(run):
    config=raw.config(run)
    f0=int(config["system.stream0"]["fps"])
    need(f0==int(config["system.stream1"]["fps"]),run,"media agree on raster frequency")
    return f0


def raw_deltas(points):
    return [dict(slice=j,begin_tick=a["tick"],end_tick=b["tick"],cpu=i,
                 **{k:raw.dvalue(a["cpu"][i],b["cpu"][i],k) for k in MATCH_FIELDS})
            for j,(a,b) in enumerate(zip(points,points[1:]),1) for i in range(4)]


def validate_fixed(x,bypass):
    period=x["period"]
    fine=x["fine"]
    need(all(not r["gate"]["mask"] and not r["gate"]["borrow"] and r["after"]==[0,0] and r["after_period"]==period
             for r in fine),x["path"],"clean fixed hold and U without any gate mask")
    raw.gate_audit(fine,bypass,period,"fixed",4)


def new_pair(task):
    name,period,layout,first,cal,base_history,hold_history=task
    live={}
    proof=[]
    for case,p,short in ((f"{name}-cpu-only",24,"baseline"),(f"{name}-hold",period,"hold")):
        path=attempt(BATCH,case)
        need(path is not None,case,"all eight new U/hold attempts must precede any pulse")
        x=raw_run(path,p,layout,first,short=="baseline")
        validate_fixed(x,short=="baseline")
        reference=attempt(HIST,f"{name}-cpu-only" if short=="baseline" else f"{name}-fixed{period}")
        need(reference is not None,case,"archived origin")
        old_name=reference.parent.name
        mapped=raw.compare_ref(path,reference,x["schema"],x["points"],x["fine"],x["meta"],x["stats"])
        observed=raw_deltas(x["points"])
        history=base_history if short=="baseline" else hold_history
        need(history==observed,case,"new and 5.2 exact CPU/probe counts")
        live[short]=observed,markers(path,first),x
        proof.append(dict(input=name,case=case,attempt=path.name,old=old_name,windows=len(x["points"])-1,
                           raw_deltas_equal=int(history==observed),historical_windows=mapped["segments"],
                           stats_sha256=x["evidence"]["stats.txt"][1],probe_sha256=x["evidence"]["probe.jsonl"][1],
                           command_sha256=x["evidence"]["command.txt"][1]))
        print("PASS",case,"400 exact historical comparison windows",flush=True)
    a,am,ax=live["hold"]
    b,bm,bx=live["baseline"]
    need((ax["path"]/"mapping.json").read_bytes()==(bx["path"]/"mapping.json").read_bytes() and ax["firmware"]==bx["firmware"],
         name,"exact new paired physical allocator and programs")
    return name,build_windows(a,b,cal,am,bm),whitelist(a,cal,am),proof


def compare_lock(receipt,own):
    rows_=rows(receipt)
    claimed=indexed(rows_,"pair")
    need(len(claimed)==24 and set(claimed)=={r["pair"] for r in own},receipt,"24 frozen pairs")
    mandatory=("pair","input","T","action","band","signal","control","k","m","quality")
    audit=[]
    for x in own:
        pair=x["pair"]
        y=claimed[pair]
        for k in mandatory:
            need(str(x[k])==y[k],receipt,pair,k,y[k],x[k])
        audit.append(dict(pair=pair,signal=x["signal"],control=x["control"],k=x["k"],m=x["m"],quality=x["quality"],
                         fields_compared=len(mandatory),same=1,reference_sha256=sha(receipt)))
    write_csv(HERE/"lock_comparison.csv",audit)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs",type=int,default=2)
    p.add_argument("--historical",action="store_true",help="verify only old references, cannot authorize launching interventions")
    p.add_argument("--selection",type=Path,default=BATCH/"selection.csv")
    a=p.parse_args()
    need(1<=a.jobs<=4,"moderate offline worker count")
    cal,cache,timelines,result=source_history(a.jobs)
    print("PASS",len(result),"5.2 history pairs and 5.3A exact trajectories, including 4.2M source calibration",flush=True)
    historical=[]
    for name,(period,_,first) in INPUTS.items():
        old_name=f"{name}-fixed{period}"
        prior=attempt(HIST,old_name)
        need(prior is not None,"historical hold evidence",old_name)
        historical.extend(lock(name,period,whitelist(cache[old_name][0],cal,markers(prior,first))))
    write_csv(HERE/"independent_selection_historical.csv",historical)
    if a.historical:
        return
    payload=[(name,period,layout,first,cal,cache[f"{name}-cpu-only"][0],cache[f"{name}-fixed{period}"][0])
             for name,(period,layout,first) in INPUTS.items()]
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        fresh={name:(profile,white,proof) for name,profile,white,proof in pool.map(new_pair,payload)}
    locked=[]
    for name,(period,_,_) in INPUTS.items():
        profile,white,proof=fresh[name]
        need(profile==timelines[name],name,"new/raw historical and 5.3A exact S and U trajectory")
        locked.extend(lock(name,period,white))
    need(locked==historical,"identical historical and real new hold selection")
    write_csv(HERE/"fresh_hold_audit.csv",(v for name in INPUTS for v in fresh[name][2]))
    write_csv(HERE/"independent_whitelist.csv",(dict(input=name,**v) for name in INPUTS for v in fresh[name][1]))
    write_csv(HERE/"independent_selection.csv",locked)
    compare_lock(a.selection,locked)
    print("PASS",len(locked),"fresh hold pairs exactly match the filed lock",sha(a.selection),flush=True)


if __name__=="__main__":
    main()
