#!/usr/bin/env python3
"""Independent audit of archived SOC55 simulation evidence."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from fractions import Fraction
import gzip
import json
from pathlib import Path
import re
import struct
from hashlib import sha256
import traceback

import core52 as raw
import ledger54c as previous
import raw53b as layout_reader
import source53a as calibration_reader


HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
PROJECT = BATCH.parent
OUT = HERE/"cases"
EPOCH, STEP, US = raw.EPOCH, raw.STEP, raw.US
P_LIMIT = Fraction(17,20)
S_LIMIT = Fraction(28,25)
SOURCES = (*layout_reader.CPU_NAMES,*layout_reader.NPU_NAMES)
POINT_KEYS = ("tick","gate","cpu","source","banks","evict","npu","stream","header","request_state")
FULL_MODES=("cpu-only","fixed40","fixed42","rr40","once40","p40","ps40")
T_MODES=("cpu-only","fixed40","once40","p40","ps40")
C_MODES=("cpu-only","fixed40","p40")
DYNAMIC=("rr40","once40","p40","ps40")
NPU_TYPES=("B","H0","H1")


def need(condition,*evidence):
    if not condition:
        raise ValueError(evidence)


def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def json_rows(folder,name):
    with raw.raw(folder,name) as f:
        return [json.loads(r) for r in f]


def frac(value):
    return "NA" if value is None else f"{value.numerator}/{value.denominator}"


def exact(cell,value,*note):
    if value is None:
        need(cell in (None,"","NA"),*note,"missing score",cell)
    else:
        need(cell not in (None,"","NA") and Fraction(str(cell))==value,*note,cell,frac(value))


def native_read(path,spec):
    """Read independently from archived stats, per-device probes and native clocks."""
    schema=raw.load(path/"probe_schema.json")
    meta=raw.load(path/"run.json")
    argv,opts=raw.read_launch(path)
    binary_record = BATCH/"new_binary.txt" if not spec["kind"].startswith("reference") else PROJECT/"5.4C"/"new_binary.txt"
    actual_binary=binary_record.read_text(encoding="utf-8").strip()
    need(argv[0]==actual_binary,path,"registered simulator",argv[0],actual_binary)
    need(opts.get("block-us")=="4" and meta["block_us"]==4 and not opts.get("pm-windows"),path,"registered observation and mask width")
    need(not meta["feedback"] and not meta["replay_periods"] and not any(opts.get(k) for k in
        ("feedback-baseline","budget-track","replay-budget")),path,"legacy mechanisms are disabled")
    base=meta["mode"]=="cpu-only"
    phase=int(opts["dynamic-phase-us"])
    first3=int(opts["blind-first-cpu3-us"])
    fps=int(opts["stream-fps"])
    global EPOCH
    EPOCH=1000*int(opts["dynamic-epoch-ns"])
    raw.EPOCH=EPOCH
    end=EPOCH+spec["windows"]*STEP
    program=Path(meta["binaries"][0])
    need(program.is_file(),path,"frozen chain ELF readable",program)
    need(EPOCH==30_000*US,path,"certified 30ms absolute epoch",EPOCH)
    phase_program=Path(meta["binaries"][1])
    need((program.name,phase_program.name)==("dual-main","phase-main"),path,"registered actual epoch-customized binaries")
    _validate_archived_binary(program)
    _validate_archived_binary(phase_program)
    _,firmware=raw.hardware(path,meta,opts,base,end,raw.hash_file(program)[1],raw.hash_file(phase_program)[1])
    command=opts.get("direction-mode")
    expected=spec["mode"] if spec["mode"] in DYNAMIC else None
    period=24 if spec["mode"]=="cpu-only" else 42 if spec["mode"]=="fixed42" else 40
    need((phase,first3,fps,base,command,meta["online_mode"],meta["mapping_layout"],int(opts["budget-period"]))==(
         500,300,75,spec["mode"]=="cpu-only",expected,expected,spec["input"],period),path,"enrolled actual workload and mode")
    clock=raw.clocks(path,phase,first3,end)
    points,fine,probe_hash=raw.probes(path,schema,end)
    statistics,stats_hash=raw.stats(path,schema,end)
    raw.segments(points,statistics,fps,base)
    devices=raw.endpoints(path,points,statistics,schema,end,cpu_page_count=2048)
    evidence=raw.receipt(path,stats_hash,probe_hash)
    return dict(path=path,schema=schema,meta=meta,argv=argv,opts=opts,pts=points,fine=fine,native=statistics,clock=clock,
                devices=devices,evidence=evidence,end=end,base=base,fps=fps,phase=phase,first3=first3,spec=spec,firmware=firmware,
                epoch=EPOCH,period=period)


def _validate_archived_binary(program):
    copies=[p for folder in ("inputs","engineering") for p in (BATCH/folder).rglob(program.name) if p.is_file()]
    need(any(raw.hash_file(p)==raw.hash_file(program) for p in copies),program,"actual CPU0 program equals archived input copy")


def declared_inputs():
    names={}
    for part in NPU_TYPES:
        names["C-"+part]=(part,part,(10000,30000),C_MODES)
    for a,b in (("B","H0"),("H0","B"),("B","H1"),("H1","B")):
        names[f"M-{a}-{b}"]=(a,b,(10000,30000),FULL_MODES)
    names["H-B-H0"]=("B","H0",(5000,35000),FULL_MODES)
    names["H-H0-B"]=("H0","B",(15000,25000),FULL_MODES)
    for a,b in (("B","H0"),("H0","B")):
        names[f"T-{a}-{b}"]=(a,b,(10370,30370),T_MODES)
    need(sum(len(r[-1]) for r in names.values())==61,"61 authorized formal physical cases")
    return names


def decode(addr):
    return (addr>>16)&1,(addr>>13)&7,addr>>17,addr&8191


def mapping_check(info):
    spec=info["spec"]
    path=info["path"]
    rec=raw.load(path/"mapping.json")
    dma=rec["npu_pages"]
    phys=rec["cpu_pages"]
    need(rec["layout"]==spec["input"] and rec["second_va"]==0x60400000 and rec["chain_pages"]==1024 and
         rec["npu_pool_pages"]==2048 and sha256(struct.pack("<2048Q",*phys)).hexdigest()==rec["cpu_map_sha256"],
         path,"runtime map identity and fingerprint")
    origin=rec["pool_base"]
    npu_top=origin+rec["npu_pool_pages"]*4096
    top=origin+rec["pool_pages"]*4096
    all_dma=dma[0]+dma[1]
    need(origin%4096==0 and top<=512*1024**2 and len(set(all_dma))==34 and
         all(origin<=a<npu_top and a%4096==0 for a in all_dma) and
         all(npu_top<=a<top and a%4096==0 for a in phys),path,"non-overlapping reserved physical pages")
    need((rec["pool_pages"],rec["cpu_va"],len(phys),len(set(phys)))==(36864,0x60000000,2048,2048) and rec["cached"] is True,
         path,"two distinct cached 4MiB buffers in registered pool")
    seen=set()
    seqs=[]
    for i,label in enumerate((spec["chain0"],spec["chain1"])):
        pages=phys[i*1024:(i+1)*1024]
        pairs=[(decode(a),decode(b)) for a,b in zip(pages[::2],pages[1::2],strict=True)]
        for j,(a,b) in enumerate(pairs):
            want=j%2 if label=="B" else int(label[-1])
            need(a[:3]==b[:3] and a[:2]==(0,want) and (a[3],b[3])==(0,4096),
                 path,i,j,label,"actual cached two-page pair and bank",a,b)
        ids={p[0][2] for p in pairs}
        need(len(ids)==512 and not seen&ids,path,i,"nonintersecting physical row numbers")
        seen|=ids
        seqs.append(bank_page_counts(pages))
    npu_rows=set()
    for i,pages in enumerate(dma):
        coords=[decode(a) for a in pages]
        need(len(coords)==17 and all(x[:2]==(0,i) for x in coords),path,i,"NPU rank/bank placement remains fixed")
        npu_rows|={x[2] for x in coords}
    need(not (npu_rows&seen),path,"CPU / NPU row number regions separate")
    return dict(mapping_sha256=raw.hash_file(path/"mapping.json")[1],page_sets=seqs,cpu_pages=phys)


def bank_page_counts(pages):
    return [sum(decode(p)[1]==i for p in pages) for i in (0,1)]


def read_markers(info):
    path=info["path"]/"chain.tsv"
    with path.open(encoding="utf-8",newline="") as f:
        rows=list(csv.DictReader(f,delimiter="\t"))
    events=[{name:int(r[name]) for name in ("code","target_tick","actual_tick","error_ps")} for r in rows]
    need(all(r["actual_tick"]-r["target_tick"]==r["error_ps"]>=0 and r["actual_tick"]%1000==0 for r in events),path,"actual registered clock follows target")
    targets=[info["epoch"]+v*US for v in info["spec"]["sw"]]
    observed=[r for r in events if r["target_tick"] in targets and r["target_tick"]<info["end"]]
    want=[t for t in targets if t<info["end"]]
    need([r["target_tick"] for r in observed]==want and observed==events and
         [r["code"] for r in observed]==list(range(7001,7001+len(want))),
         path,"ordered registered chain switch ticks",want,events)
    need(all(info["epoch"]<r["actual_tick"]<info["end"] for r in observed) and
         len({r["code"] for r in observed})==len(observed),path,"two different switching markers and actual ROI ticks")
    return observed


def overlap(a,b):
    v=previous.bank_vector(a,b)
    return v,previous.p_state(v)


def matched_wait(a,b,coeffs):
    return previous.s_state(a,b,coeffs)


def summarize_time(data,settings):
    """Validate each expected post-event setting and every fine opportunity interval."""
    path,points=(data[k] for k in ("path","fine"))
    active=not data["base"]
    start_period=int(data["opts"]["budget-period"])
    first_tick=EPOCH+(start_period-50000%start_period)*1000 if active else 0
    need([p["tick"] for p in points]==[*settings,data["end"]],path,"all legal control boundaries captured",len(points),len(settings))
    need(points[0]["gate"]["next_slot"]==first_tick and points[0]["gate"]["period"]==start_period,path,"first scheduled issue")
    totals=Counter()
    actions=[]
    trace=[]
    for a,b in zip(points,points[1:]):
        lo,hi=(z["tick"] for z in (a,b))
        pre,post=(z["gate"] for z in (a,b))
        period,mask=settings[lo]
        source=a["after"]
        need(a["after_period"]==post["period"]==period and source==[mask,0] and post["mask"]==mask and
             not pre["borrow"] and not post["borrow"],path,lo,"timing and mask after exact boundary",period,mask,a["after_period"],source)
        first=pre["next_slot"]
        need(bool(first)==active and (not first or first>lo),path,lo,"future scheduled event",first)
        n=1+(hi-first)//(1000*period) if first and first<=hi else 0
        tick=first+n*period*1000 if first else 0
        values=raw.gate_interval(a,b)
        need(values["slots"]==n and post["next_slot"]==tick and min(values.values())>=0,
             path,lo,"slot cadence and retained schedule",n,tick,values)
        need(values["slots"]==values["grants"]+values["natural_idle"]+values["gate_idle"] and
             values["slots"]==values["natural_idle"]+sum(v for k,v in values.items() if k.startswith("candidate")) and
             values["grants"]==sum(values[k] for k in ("grant0","grant1","grant_isp","grant_display")) and
             values["gate_idle"]==values["blocked0"]+values["blocked1"] and not (values["borrowed0"] or values["borrowed1"]),
             path,lo,"no borrowed opportunities and accurate grants",values)
        for i in range(2):
            masked=bool(mask&(1<<i))
            need(values[f"grant{i}"]==values[f"candidate{i}"]-values[f"blocked{i}"] and
                 values[f"grant{i}" if masked else f"blocked{i}"]==0,path,lo,i,"eligible NPU selection",values)
            if masked:
                totals[f"mask{i}_ps"]+=hi-lo
                totals[f"mask{i}_slots"]+=n
        need(all(values["grant_"+d]==values["candidate_"+d] for d in ("isp","display")),path,lo,"video keeps the opportunity")
        if (pre["period"],pre["mask"])!=(period,mask):
            actions.append(dict(tick=lo,initial_period=pre["period"],period=period,initial_mask=pre["mask"],mask=mask,
                                next_slot=first,first_new_interval_end=first+1000*period if first else 0))
        trace.append(dict(slice=(lo-EPOCH)//STEP+1,begin_tick=lo,end_tick=hi,period=period,mask=mask,first_due_tick=first,
                          next_due_tick=tick,slot_at_end=int(bool(n) and tick-period*1000==hi),**values))
        totals.update(values)
    end=points[-1]
    need(end["after_period"]==end["gate"]["period"] and end["after"]==[end["gate"]["mask"],0],path,"ROI end emits no action")
    raw.control_ledger(path,data["schema"],actions)
    return totals,trace,actions


def compare_prefix(actual,reference,upto):
    a,b=actual["pts"],reference["pts"]
    path=actual["path"]
    for j in range(upto+1):
        for name in POINT_KEYS:
            need(a[j].get(name)==b[j].get(name),path,reference["path"],j,name,"exact pre-intervention state")
        if j:
            need(actual["native"][j*STEP]==reference["native"][j*STEP],path,j,"exact native pre-intervention counts")
        if j<upto:
            need(a[j]["after"]==b[j]["after"] and a[j]["after_period"]==b[j]["after_period"],path,j,"matching past setting")
    edge=EPOCH+upto*STEP
    lhs=[z for z in actual["fine"] if z["tick"]<edge]
    rhs=[z for z in reference["fine"] if z["tick"]<edge]
    need(lhs==rhs,path,reference["path"],upto,"prior fine actual counts")
    for i in (1,3):
        p=[v for v in actual["clock"][i] if v[1]<=edge]
        q=[v for v in reference["clock"][i] if v[1]<=edge]
        need(p==q,path,i,"true software marks before control divergence",upto)
    return dict(case=path.parent.name,reference=reference["path"].parent.name,prefix_windows=upto,
                endpoint_tick=edge,hard_points=upto+1,preceding_fine_points=len(lhs),native_windows=upto)


def audit_dir(spec,path):
    home=layout_reader.protected(OUT/spec["case"]/path.name)
    home.mkdir(parents=True,exist_ok=True)
    last=max((int(n.name.removeprefix("check-")) for n in home.glob("check-*")),default=0)
    q=home/f"check-{last+1:02d}"
    q.mkdir(exist_ok=False)
    return q

def calibration():
    coeffs, details=calibration_reader.calibration(True)
    online=csv_rows(BATCH/"upstream"/"calibration.csv")
    need([int(x["cpu"]) for x in online]==list(range(4)) and
         coeffs==[(int(x["targets"]),int(x["wait"])) for x in online],
         "controller calibration does not match independently decoded 4.2M raw data")
    layout_reader.csv_file(HERE/"calibration.csv",details)
    return coeffs


def controller(info,coeffs):
    spec=info["spec"]
    path=info["path"]
    mode=spec["mode"]
    saved=json_rows(path,"bank_decisions.jsonl")
    windows=spec["windows"]
    points=info["pts"]
    expected=range(5,windows)
    need([r["k"] for r in saved]==list(expected),path,"every past-data control point is logged")
    decisions=[]
    period=info["period"]
    enabled=mode=="rr40"
    settings={j:(period,enabled) for j in range(1,6)}
    used=last=0
    for k,log in zip(expected,saved,strict=True):
        j=k+1
        v,p=overlap(points[k-5],points[k])
        q=matched_wait(points[k-1],points[k],coeffs)
        wait_max=q["S"]
        prior=enabled
        enabled=(prior if p["P"] is None else p["P"]>P_LIMIT) if mode in ("p40","ps40") or (mode=="once40" and j==6) else prior
        high=wait_max is not None and wait_max>S_LIMIT
        same=bool(last and (j-6)//10==(last-6)//10)
        close=bool(last and j-last<5)
        cap=used>=40
        reason=("missing" if wait_max is None else "normal" if not high else "block" if same else
                "spacing" if close else "cap" if cap else "pulse") if mode=="ps40" else "disabled"
        pulse=reason=="pulse"
        values=dict(k=k,j=j,t=k*100,vectors=v,observations=[[n,w] for _,n,w in q["results"]],
                    prev_gate=int(prior),prev_period=period,last=last,used=used,n=p["totals"],
                    p_valid=p["mask"],s_valid=q["mask"],leader=-1 if q["leader"] is None else q["leader"],
                    on=int(enabled),high=int(high),same=int(same),close=int(close),cap=int(cap),pulse=int(pulse),
                    reason=reason,period=info["period"]+pulse)
        for key,val in values.items():
            need(log[key]==val,path,j,key,"actual decision",log[key],val)
        exact(log["P"],p["P"],path,j,"five-window P")
        exact(log["S"],wait_max,path,j,"single-window S")
        need(len(log["R"])==len(log["Si"])==4,path,j,"all four scores")
        for i,(rows,(x,y),(s,_,_)) in enumerate(zip(log["R"],p["R"],q["results"],strict=True)):
            need(len(rows)==(0 if x is None else 2),path,j,i,"P row eligibility")
            for a,b in zip(rows,(x,y)):
                exact(a,b,path,j,i,"per-core overlap component")
            exact(log["Si"][i],s,path,j,i,"per-core waiting")
        if pulse:
            used+=1
            last=j
        period=values["period"]
        decisions.append(dict(k=k,j=j,t=k*100,prev_gate=int(prior),on=int(enabled),P=frac(p["P"]),S=frac(wait_max),
                              leader=values["leader"],p_valid=p["mask"],s_valid=q["mask"],high=int(high),
                              pulse=int(pulse),reason=reason,period=period))
        settings[j]=(period,enabled)
    need(used<=40,path,"pulse count")
    fine={}
    for j,(period,on) in settings.items():
        start=(j-1)*100
        ticks=(start,) if mode not in DYNAMIC else tuple(x for t in range(start,start+100,20) for x in (t,t+4))
        for time in ticks:
            fine[info["epoch"]+time*US]=(period,(1<<((time//20)%2)) if on and time%20<4 else 0)
    return settings,fine,decisions


def check_release(info,trace,decisions):
    """Find the first fine interval proving an actual grant under a released mask."""
    path=info["path"]
    expected={}
    cuts=[((r["j"]-1)*100,r["on"]) for r in decisions if r["on"]!=r["prev_gate"]]
    for (t,state),(until,_) in zip(cuts,(cuts+[(info["spec"]["windows"]*100,-1)])[1:],strict=True):
        if state:
            continue
        for i,w in enumerate(trace):
            at,part=divmod(w["begin_tick"]-info["epoch"],US)
            if at>=until:
                break
            if at<t or part or at%20!=0:
                continue
            n=(at//20)%2
            if w[f"grant{n}"]:
                expected[t]=(i,n,w)
                break
    actual=json_rows(path,"first_release.jsonl")
    need([r[0] for r in actual]==list(expected),path,"first release with a real would-be-blocked grant",
         [r[0] for r in actual],list(expected))
    labels=info["schema"]["gate"]
    results=[]
    for start,prior,last in actual:
        i,n,w=expected[start]
        a,b=[raw.fields(labels,x) for x in (prior,last)]
        lo,hi=(x["gate"] for x in info["fine"][i:i+2])
        d=raw.gate_interval({"gate":a},{"gate":b})
        select=b["tick"]
        unit=w["period"]*1000
        need(w["begin_tick"]<select<=w["end_tick"] and select==a["next_slot"] and
             b["next_slot"]==select+unit and a["period"]==b["period"]==w["period"] and
             not (a["mask"] or b["mask"] or a["borrow"] or b["borrow"]),
             path,start,n,"actual queued event under open gate",a,b)
        need((select-w["first_due_tick"])%unit==0 and a["slots"]-lo["slots"]==(select-w["first_due_tick"])//unit and
             a[f"grant{n}"]==lo[f"grant{n}"] and
             all(lo[k]<=a[k]<=b[k]<=hi[k] for k in raw.GATE) and
             all(d[k]==int(k in ("slots","grants",f"grant{n}",f"candidate{n}")) for k in raw.GATE),
             path,start,n,"first actual release and grant",d)
        results.append(dict(closing_start_us=start,first_grant_tick=select,npu=n,previous_tick=a["tick"],
                            queued_next=b["next_slot"],period=w["period"]))
    return results


def service_trace(info,banks,marks):
    path=info["path"]
    want=Counter({(r["slice"],r["rank"]*8+r["bank"]):r["scheduled"]
                  for r in banks if r["source"]=="cpu0.data" and r["rw"]=="R"})
    file=raw.raw_file(path,"cpu0_service.bin")
    if info["spec"]["kind"].startswith("reference"):
        need(not file.exists(),path,"old simulator has no new passive trace")
        return dict(observed=0,pre_roi=0,roi=0,mapped0=0,mapped1=0,other=0,after0="",after1="",prior_past_switch=0)
    by_page={a//4096:i//1024 for i,a in enumerate(banks_aux(info))}
    c=Counter()
    count=Counter()
    first=["",""]
    last=-1
    switch=tuple(x["actual_tick"] for x in marks)
    old_after=0
    r=struct.Struct("<8Q")
    with raw.raw(path,"cpu0_service.bin") as f:
        while chunk:=f.read(r.size*8192):
            need(len(chunk)%r.size==0,path,"truncated native CPU0 service trace")
            for tick,entry,col,ready,addr,rank,bank,row in r.iter_unpack(chunk):
                need(last<=tick and entry<=tick<=col<=ready and addr%64==0 and 0<=addr<512*1024**2 and
                     decode(addr)[:3]==(rank,bank,row),path,"actual MemCtrl selection coordinates, ordering and aligned payload",
                     tick,entry,col,ready,addr,rank,bank,row)
                last=tick
                count["observed"]+=1
                if tick<=info["epoch"]:
                    count["pre_roi"]+=1
                    continue
                need(tick<=info["end"],path,"CPU service occurs before fixed end",tick)
                count["roi"]+=1
                s=(tick-info["epoch"]+STEP-1)//STEP
                c[s,8*rank+bank]+=1
                page=by_page.get(addr//4096)
                count[f"mapped{page}" if page is not None else "other"]+=1
                phase=len([k for k in switch if k<tick])
                if phase and page is not None:
                    if phase%2==page and not first[phase-1]:
                        first[phase-1]=tick
                    elif phase%2!=page:
                        old_after+=1
    need(c==want,path,"CPU0 service trace agrees exactly with raw per-window per-bank controller totals",
         sum(c.values()),sum(want.values()))
    return dict(**{k:count[k] for k in ("observed","pre_roi","roi","mapped0","mapped1","other")},
                after0=first[0],after1=first[1],prior_past_switch=old_after)


def banks_aux(info):
    return raw.load(info["path"]/"mapping.json")["cpu_pages"]

def baseline_compare(info,base):
    path=info["path"]
    if base:
        other=base["path"]
        opts="binary binary-second cpu0-binary dynamic-epoch-ns dynamic-phase-us blind-first-cpu3-us stream-fps layout roi-ticks roi-slices".split()
        need(all(info["opts"].get(k)==base["opts"].get(k) for k in opts) and
             info["firmware"]==base["firmware"] and raw.load(path/"mapping.json")==raw.load(other/"mapping.json") and base["base"],
             path,other,"matching CPU-only launch, workloads, physical layout and window")
        need(not any(p["gate"]["slots"] for p in base["pts"]),other,"baseline disables all DMA")
        masks=[]
        by_core=Counter()
        worst=None
        equal=0
        for j,(a,b,c,d) in enumerate(zip(info["pts"],info["pts"][1:],base["pts"],base["pts"][1:]),1):
            bit=0
            for i in range(4):
                x=raw.dvalue(a["cpu"][i],b["cpu"][i],"inst")
                y=raw.dvalue(a["cpu"][i],b["cpu"][i],"cycles")
                u=raw.dvalue(c["cpu"][i],d["cpu"][i],"inst")
                v=raw.dvalue(c["cpu"][i],d["cpu"][i],"cycles")
                need(min(x,y,u,v)>0,path,j,i,"single-window core alive")
                p,q=x*v,u*y
                value=Fraction(p,q)
                worst=value if worst is None else min(worst,value)
                if 10*p<9*q:
                    bit|=1<<i
                    by_core[i]+=1
                equal+=int(10*p==9*q)
            masks.append(format(bit,"x"))
        cpu_pass=True
        ipc=[]
        for i in range(4):
            a,b=[p["cpu"][i] for p in (info["pts"][0],info["pts"][-1])]
            c,d=[p["cpu"][i] for p in (base["pts"][0],base["pts"][-1])]
            x,y=(raw.dvalue(a,b,k) for k in ("inst","cycles"))
            u,v=(raw.dvalue(c,d,k) for k in ("inst","cycles"))
            p,q=x*v,u*y
            cpu_pass &= 10*p>=9*q
            ipc.append(dict(inst=x,cycles=y,base_inst=u,base_cycles=v,ratio=float(Fraction(p,q)),ratio_exact=frac(Fraction(p,q))))
        longest=streak=0
        for digit in masks:
            streak=streak+1 if digit!="0" else 0
            longest=max(longest,streak)
        return dict(base=str(other),ipc=ipc,cpu_pass=bool(cpu_pass),low_slices=sum(x!="0" for x in masks),
                    longest_low=longest,low_by_core=[by_core[i] for i in range(4)],worst_slice=float(worst),
                    worst_exact=frac(worst),equal_core_slices=equal,low_mask="".join(masks))
    return None


def summary_for_case(info,base,totals,decisions,settings):
    spec=info["spec"]
    a,b=info["pts"][0],info["pts"][-1]
    row=dict(case=spec["case"],input=spec["input"],mode=spec["mode"],kind=spec["kind"],attempt=info["path"].name,
             base_case=base["spec"]["case"] if base else "",windows=spec["windows"],epoch_tick=info["epoch"],
             cases_comparable=int(base is not None),gate_windows=sum(int(on) for _,on in settings.values()),
             changes=sum(r["on"]!=r["prev_gate"] for r in decisions),highs=sum(r["high"] for r in decisions),
             pulses=sum(r["pulse"] for r in decisions),
             rejected=sum(r["reason"] in ("block","spacing","cap") for r in decisions),
             slots=totals["slots"],grants=totals["grants"],npu_grants=totals["grant0"]+totals["grant1"],
             blocked0=totals["blocked0"],blocked1=totals["blocked1"],natural_idle=totals["natural_idle"],
             forced_idle=totals["gate_idle"],npu0_grants=totals["grant0"],npu1_grants=totals["grant1"],
             isp_grants=totals["grant_isp"],display_grants=totals["grant_display"],
             stats_sha256=info["evidence"]["stats.txt"][1],command_sha256=info["evidence"]["command.txt"][1])
    for i,dev in enumerate(info["devices"]):
        row.update({f"npu{i}_{name}":dev[name] for name in ("tiles","max_gap_ps","unfinished_credit_delta")})
    row["tiles"]=row["npu0_tiles"]+row["npu1_tiles"]
    for i,d in enumerate(("isp","display")):
        beg,end=a["stream"][i],b["stream"][i]
        for name,k in (("due","raster"),("delivered","delivered"),("loss",("overflow","underflow")[i])):
            row[f"{d}_{name}"]=raw.dvalue(beg,end,k)
    p=baseline_compare(info,base)
    for i in range(4):
        if p:
            for k,v in p["ipc"][i].items():
                row[f"cpu{i}_{k}"]=v
        else:
            for k in ("inst","cycles","base_inst","base_cycles","ratio","ratio_exact"):
                row[f"cpu{i}_{k}"]=raw.dvalue(a["cpu"][i],b["cpu"][i],k) if k in ("inst","cycles") else ""
    media=not(row["isp_loss"] or row["display_loss"])
    decision=bool(p and p["cpu_pass"] and media)
    row.update(low_slices=p["low_slices"] if p else "",low_core_slices=sum(p["low_by_core"]) if p else "",
               low_mask=p["low_mask"] if p else "",equal_core_slices=p["equal_core_slices"] if p else "",
               worst_100us=p["worst_slice"] if p else "",worst_100us_exact=p["worst_exact"] if p else "",
               min_ipc=min(a["ratio"] for a in p["ipc"]) if p else "",
               longest_low_slices=p["longest_low"] if p else "",cpu_pass=int(p["cpu_pass"]) if p else "",
               media_pass=int(media) if p else "",pass_unlimited=int(decision) if p else "")
    for cap in (20,40,80):
        row[f"pass{cap}"]=int(decision and p["low_slices"]<=cap) if p else ""
    return row



def transition_summary(info,settings,decisions,blocks,releases,marks,segments):
    spec=info["spec"]
    epoch=info["epoch"]
    end=info["end"]
    changes=[(epoch+r["t"]*US,r["on"],r["j"]) for r in decisions if r["on"]!=r["prev_gate"]]
    rows=[]
    labels=(spec["chain1"],spec["chain0"])
    block_times=[(r["first_block_tick"],r["slice"]) for r in blocks]
    for i,mark in enumerate(marks):
        begin=mark["actual_tick"]
        finish=marks[i+1]["actual_tick"] if i+1<len(marks) else end+1
        label_new=labels[i]
        label_old=(spec["chain0"],spec["chain1"])[i]
        needed=label_new!="B"
        mode=spec["mode"]
        j_before=max(1,(begin-epoch+STEP-1)//STEP)
        state=settings[j_before][1]
        candidate=next(((t,j) for t,on,j in changes if begin<=t<finish and needed==bool(on)),None)
        t1=t2=""
        if label_old==label_new:
            reason="same_class"
        elif mode not in ("p40","ps40"):
            reason="immutable"
        elif state==needed:
            reason="already"
        elif candidate is None:
            reason="no_target_decision"
        else:
            t1,j=candidate
            next_flip=next((t for t,on,_ in changes if t>t1 and bool(on)!=needed),finish)
            last=min(finish,next_flip)
            if needed:
                t2=next((t for t,_ in block_times if t1<t<last),"")
            else:
                t2=next((r["first_grant_tick"] for r in releases if r["closing_start_us"]==(j-1)*100 and
                         t1<r["first_grant_tick"]<last),"")
            reason="effective" if t2!="" else "no_actual_effect"
        related=[r for r in segments if begin<r["end_tick"]<=finish]
        first_low=next((k for k,r in enumerate(related) if r["low"]),None)
        t3=""
        if first_low is not None:
            cp=next((k for k in range(first_low+1,len(related)-2) if not any(r["low"] for r in related[k:k+3])),None)
            if cp is not None:
                t3=related[cp+2]["end_tick"]
        rows.append(dict(code=mark["code"],target_mode=label_new,t0=begin,reason=reason,t1=t1,t2=t2,t3=t3,
                         first_low=related[first_low]["end_tick"] if first_low is not None else "",mixed_window=j_before,
                         first10_low=sum(r["low"] for r in related[:10]) if segments else "",
                         first10_windows=len(related[:10]),phase_windows=len(related),
                         phase_low=sum(r["low"] for r in related) if segments else ""))
    return rows

def verify_one(info,base,coeffs,out):
    spec=info["spec"]
    global EPOCH
    EPOCH=raw.EPOCH=previous.EPOCH=info["epoch"]
    mapping=mapping_check(info)
    marks=read_markers(info)
    settings,fine,decisions=controller(info,coeffs)
    totals,edges,actions=summarize_time(info,fine)
    old=info|dict(points=info["pts"],active=not info["base"])
    openings=previous.verify_openings(old,settings)
    blocks=previous.verify_first_blocks(old,edges)
    release=check_release(info,edges,decisions)
    summary=summary_for_case(info,base,totals,decisions,settings)
    segments=previous.paired_window_counts(old,base|dict(points=base["pts"]),summary) if base else []
    source,banks=previous.banks_and_transport(old,segments)
    svc=service_trace(info,banks,marks)
    transitions=transition_summary(info,settings,decisions,blocks,release,marks,segments)
    csv=layout_reader.csv_file
    csv(out/"decisions.csv",decisions)
    csv(out/"edges.csv",edges)
    csv(out/"settings.csv",(dict(slice=j,period=p,on=int(on)) for j,(p,on) in settings.items()))
    csv(out/"openings.csv",openings,list(openings[0]) if openings else
        ("slice","seq","observed_tick","next_slot_tick","period","mask","candidate",*raw.GATE))
    csv(out/"first_blocks.csv",blocks,("slice","first_block_tick","first_block_source","preceding_tick","next_slot_tick","allocated_period"))
    csv(out/"first_release.csv",release,("closing_start_us","first_grant_tick","npu","previous_tick","queued_next","period"))
    csv(out/"marks.csv",marks,("code","target_tick","actual_tick","error_ps"))
    csv(out/"transitions.csv",transitions,("code","target_mode","t0","reason","t1","t2","t3","first_low","mixed_window","first10_low","first10_windows","phase_windows","phase_low"))
    if segments:
        csv(out/"segments.csv",segments)
    previous.compressed(out/"sources.csv.gz",source,("slice","source","rw","start_pending","finish_pending","column_tail","data_end_tail","ingress",
                                      "merged_or_forwarded","rejected","scheduled","useful_bytes","burst_bytes"))
    previous.compressed(out/"banks.csv.gz",banks,("slice","source","rw","rank","bank","scheduled","hit","no_open","different_open","entry_to_selection",
                                       "entry_to_column","entry_to_data_end","read_q_depth_sum","write_q_depth_sum","useful_bytes"))
    receipt=dict(summary=summary,path=str(info["path"].relative_to(BATCH)),raw=info["evidence"],
                 settings=settings,marks=marks,mapping=mapping["mapping_sha256"],service=svc,
                 checked=dict(decisions=len(decisions),fine=len(edges),openings=len(openings),
                              first_blocks=len(blocks),first_releases=len(release),actual_changes=len(actions)))
    layout_reader.json_file(out/"receipt.json",receipt)
    print("PASS",spec["case"],len(decisions),"decisions",summary["pulses"],"pulses",len(edges),"intervals",
          svc["roi"],"CPU0 DRAM read selections",flush=True)
    return receipt


def roster():
    aliases=dict(zip(FULL_MODES,("U","F40","F42","RR40","Once40","P40","PS40"),strict=True))
    scenes=declared_inputs()
    specs={}
    path=BATCH/"manifest.csv"
    if path.is_file():
        rows=csv_rows(path)
    else:
        rows=[dict(case=f"{key}-{aliases[mode]}",addr=key,mode=mode,kind="main",window_us=40000)
              for key,(*_,modes) in scenes.items() for mode in modes]
        for p in (BATCH/"runs").glob("*"):
            split=p.name.rsplit("-",2)
            if len(split)==3 and split[-1] in ("reference30","smoke") and split[-2] in aliases.values():
                rows.append(dict(case=p.name,addr=split[0],mode=next(k for k,v in aliases.items() if v==split[-2]),
                                 kind=split[-1],window_us=6000))
    formal=set()
    for r in rows:
        name=r["case"]
        scene=r["addr"]
        mode=r["mode"]
        kind=r["kind"]
        span=int(r["window_us"])
        if kind=="reference" and not name.endswith("-reference30"):
            continue
        if kind=="reference" and name.endswith("-reference30"):
            kind="reference30"
        ch0,ch1,switch,tactics=scenes[scene]
        tag=f"{scene}-{aliases[mode]}"
        need(name not in specs and tag+(f"-{kind}" if kind!="main" else "")==name and
             span%100==0 and mode in tactics,name,"registered role")
        if kind=="main":
            need(span==40000,name,"40ms main ROI")
            formal.add((scene,mode))
        specs[name]=dict(case=name,input=scene,mode=mode,kind=kind,windows=span//100,chain0=ch0,chain1=ch1,sw=switch)
    need(formal=={(a,m) for a,(*_,t) in scenes.items() for m in t},"distinct main roster")
    return specs


def attempt(spec):
    return layout_reader.tagged_attempt(BATCH,spec["case"])


def read_completed(spec):
    run=attempt(spec)
    if run is None:
        return None
    parent=OUT/spec["case"]/run.name
    for gen in sorted(parent.glob("check-*"),reverse=True):
        path=gen/"receipt.json"
        if path.is_file():
            return path,raw.load(path)
    return None


def checked_run(spec,base,coeffs,force):
    path=attempt(spec)
    if path is None:
        return None
    if not force:
        found=read_completed(spec)
        if found:
            return found[1]
    out=audit_dir(spec,path)
    try:
        return verify_one(native_read(path,spec),base,coeffs,out)
    except Exception:
        report=traceback.format_exc()
        layout_reader.protected(out/"failure.txt").write_text(report,encoding="utf-8")
        print("FAIL",spec["case"],report,flush=True)
        raise

def group_task(task):
    specs,base_spec,coeffs,force=task
    okay=[]
    failed=[]
    base=None
    mixed=[s for s in specs if s["mode"]!="cpu-only" and s["kind"]=="main"]
    if mixed:
        path=attempt(base_spec)
        if path is None:
            for spec in mixed:
                print("PENDING",spec["case"],base_spec["case"],"baseline raw receipt unavailable",flush=True)
            specs=[s for s in specs if s not in mixed]
        elif force or any(read_completed(s) is None for s in mixed):
            base=native_read(path,base_spec)
    for spec in specs:
        try:
            with_baseline=base if spec in mixed else None
            if checked_run(spec,with_baseline,coeffs,force):
                okay.append(spec["case"])
        except Exception:
            failed.append(spec["case"])
    return okay,failed


def compare_cases(specs,full=False):
    global EPOCH
    receipts={k:val[1] for k,s in specs.items() if (val:=read_completed(s))}
    rows=[]
    for name,rec in receipts.items():
        role=rec["summary"]["mode"]
        scene=rec["summary"]["input"]
        if rec["summary"]["kind"]=="main":
            peer=f"{scene}-Once40" if role=="p40" else f"{scene}-P40" if role=="ps40" else None
        elif name=="H-B-H0-PS40-smoke":
            peer="H-B-H0-PS40-reference30"
        else:
            peer=None
        if peer not in receipts:
            continue
        now,old=rec,receipts[peer]
        a,b=now["settings"],old["settings"]
        need(list(a.keys())==list(b.keys()),name,peer,"paired prefix horizon")
        n=next((int(j)-1 for j in sorted(a,key=int) if a[j]!=b[j]),len(a))
        # A gate-state mismatch and a period mismatch have independent causal questions.
        choice_delta=next((int(j) for j in sorted(a,key=int) if a[j][1]!=b[j][1]),0)
        period_delta=next((int(j) for j in sorted(a,key=int) if a[j][0]!=b[j][0]),0)
        x,y=[native_read(BATCH/r["path"],specs[k]) for k,r in ((name,now),(peer,old))]
        EPOCH=raw.EPOCH=previous.EPOCH=x["epoch"]
        result=compare_prefix(x,y,n)
        result.update(first_gate_window=choice_delta,first_period_window=period_delta,full=int(n==len(a)))
        if n==len(a) and now["summary"]["kind"]!="main":
            for filename in ("bank_decisions.jsonl","edges.jsonl","openings.jsonl","first_block.jsonl","first_release.jsonl","switch_control.jsonl"):
                need(now["raw"][filename]==old["raw"][filename],name,peer,filename,"passive trace build leaves actual controller byte-identical")
            need(now["marks"]==old["marks"],name,peer,"passive trace build leaves chain switch markers equal")
        if n<len(a):
            point_x,point_y=x["pts"][n],y["pts"][n]
            need(point_x["gate"]["next_slot"]==point_y["gate"]["next_slot"],name,peer,"original next queued opportunity common")
            result["first_queued_tick"]=point_x["gate"]["next_slot"]
        else:
            result["first_queued_tick"]=""
        rows.append(result)
    if full:
        expected=sum(
            int("p40" in modes and "once40" in modes)+int("ps40" in modes and "p40" in modes)
            for _,(*_,modes) in declared_inputs().items())
        need(sum(specs[r["case"]]["kind"]=="main" for r in rows)==expected,
             "all formal prefix pairs",expected,len(rows))
    if rows:
        layout_reader.csv_file(HERE/"prefixes.csv",rows)
    print("PREFIX",len(rows),"independently re-read raw pairs",flush=True)


def aggregate(specs,full):
    rows=[]
    science=[s for s in specs.values() if s["kind"]=="main"]
    for s in science:
        hit=read_completed(s)
        if hit:
            rows.append(hit[1]["summary"])
    bases=sum(r["mode"]=="cpu-only" for r in rows)
    print("MANIFEST",len(rows),"/ 61 formal audited;",bases,"/ 11 matched CPU-only",flush=True)
    if full:
        need(len(rows)==61 and bases==11 and all(r["cases_comparable"]==(r["mode"]!="cpu-only") for r in rows),
             "all formal roles and paired baselines",len(rows),bases)
    if rows:
        layout_reader.csv_file(HERE/"summary.csv",rows)
    smoke=[hit[1]["summary"] for s in specs.values() if s["kind"]!="main" and (hit:=read_completed(s))]
    if smoke:
        layout_reader.csv_file(HERE/"smoke.csv",smoke)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case",action="append",metavar="CASE", help="limit review to named archived case, repeat to select multiple")
    cli.add_argument("--smoke",action="store_true",help="use only archived 30ms smoke and matching reference")
    cli.add_argument("--jobs",type=int,default=1)
    cli.add_argument("--force",action="store_true",help="new independently checked generation")
    cli.add_argument("--summarize",action="store_true",help="only read existing independent audit receipts")
    cli.add_argument("--require-full",action="store_true",help="require 61 formal independent receipts")
    cli.add_argument("--prefix",action="store_true",help="also independently re-read expected pairs from archived raw data")
    args=cli.parse_args()
    specs=roster()
    if args.case:
        need(set(args.case)<=specs.keys(),"unknown case",sorted(set(args.case)-specs.keys()))
    need(args.jobs>0 and not(args.smoke and args.case),"invalid task selector")
    if not args.summarize:
        chosen=[s for s in specs.values() if s["case"] in args.case] if args.case else [
            s for s in specs.values() if args.smoke==(s["kind"]!="main")]
        if args.smoke:
            need(chosen,"no registered 30ms smoke evidence available")
        coeffs=calibration()
        grouped={}
        for spec in chosen:
            if attempt(spec) is None:
                print("PENDING",spec["case"],"no verified archived attempt",flush=True)
                if args.case:
                    return 2
                continue
            grouped.setdefault(spec["input"],[]).append(spec)
        work=[(g,specs[scene+"-U"],coeffs,args.force) for scene,g in grouped.items()]
        if args.jobs==1:
            statuses=list(map(group_task,work))
        else:
            with ProcessPoolExecutor(max_workers=args.jobs) as pool:
                statuses=list(pool.map(group_task,work))
        need(not any(f for _,f in statuses),"independent audit failed",statuses)
    aggregate(specs,args.require_full)
    if args.prefix:
        compare_cases(specs,args.require_full)
    if args.smoke and not all(read_completed(s) for s in chosen):
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
