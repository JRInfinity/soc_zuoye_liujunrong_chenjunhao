#!/usr/bin/env python3
"""Independent 5.3A verification using frozen 5.2 CPU exports and gem5 counters."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from configparser import ConfigParser
import csv
from fractions import Fraction
import gzip
import hashlib
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent
SOURCE = PROJECT / "5.1-5.2"
CAL_SOURCE = PROJECT / "4.2M"
EPOCH = 25_000_000_000
STEP = 100_000_000
FIELDS = ("inst", "cycles", "targets", "target_ticks", "cross_targets", "cross_ticks",
          "native_misses", "native_miss_ticks")
NATIVE = ("inst", "cycles", "native_misses", "native_miss_ticks")
MAIN_HIGH = Fraction(112, 100)
MAIN_LOW = Fraction(105, 100)
CASES = {
    "e75O": (24, 25, 26, 28, 36, 40), "e75SDn": (28, 32, 33, 34, 36, 40),
    "e75HDn": (28, 36, 40, 41, 42, 44), "e75HDs": (28, 36, 40, 41, 42, 44),
    "e75OS100": (24, 28, 32, 36, 40), "e75OS500": (24, 25, 26, 28, 32, 36, 40),
    "e90O": (25,), "e90SDn": (33,), "e90HDn": (42,), "e90HDs": (41,),
    "e90OS100": (24,), "e90OS500": (26,),
}
PRIMARY = ["case", "low", "valid", "missing", "tp", "fp", "fn", "tn", "onsets", "hits",
           "n1", "y1", "n2", "y2", "n3", "y3"]


def check(condition, *notes):
    if not condition:
        raise ValueError(notes)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def index(rows_, key):
    result = {row[key]: row for row in rows_}
    check(len(result) == len(rows_), "duplicate table key", key)
    return result


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def raw(folder, name):
    origin = folder/name
    archive = folder/(name+".gz")
    check(origin.is_file() != archive.is_file(), "need one plain or gzip raw file", origin)
    return origin.open("rb") if origin.is_file() else gzip.open(archive,"rb")


def fingerprint(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        while block:=f.read(1024*1024):
            h.update(block)
    return h.hexdigest()


def same_digest(receipt, expected, name):
    indexed = index(receipt["raw"],"raw_file")[name]
    check(expected==(indexed["raw_bytes"], indexed["raw_sha256"]), receipt["case"], name, expected, indexed)


def write(name, data, fieldnames=None):
    if fieldnames is None:
        fieldnames = data[0].keys()
    path = HERE/name
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="") as stream:
        handle=csv.DictWriter(stream, fieldnames, lineterminator="\n")
        handle.writeheader()
        handle.writerows(data)
    temp.replace(path)


def hw(folder):
    config=ConfigParser(interpolation=None)
    config.optionxform=str
    with (folder/"config.ini").open(encoding="utf-8") as f:
        config.read_file(f)
    props={
        "system": {"cache_line_size": "64", "mem_mode":"timing"},
        "system.clk_domain": {"clock":"1000"},
        "system.l2cache": {"size": "262144", "cpu_side":"system.l2bus.mem_side_ports[0]",
                           "mem_side":"system.membus.cpu_side_ports[0]"},
        "system.membus": {"mem_side_ports":"system.mem_ctrl.port"},
        "system.mem_ctrl": {"type":"MemCtrl", "dram":"system.mem_ctrl.dram", "port":"system.membus.mem_side_ports[0]"},
        "system.mem_ctrl.dram": {"type":"DRAMInterface", "addr_mapping":"RoRaBaCoCh", "tCK":"1250",
                                "banks_per_rank":"8", "ranks_per_channel":"2", "read_buffer_size":"32",
                                "write_buffer_size":"64", "device_rowbuffer_size":"1024", "devices_per_rank":"8"},
    }
    for i in range(4):
        prefix=f"system.cpu{i}"
        props[prefix] = {"type":"BaseO3CPU", "clk_domain":"system.clk_domain"}
        props[prefix+".isa"] = {"type":"RiscvISA"}
        props[prefix+".icache"] = {"size":"16384", "mem_side":f"system.l2bus.cpu_side_ports[{i*2}]"}
        props[prefix+".dcache"] = {"size":"65536", "mem_side":f"system.l2bus.cpu_side_ports[{i*2+1}]"}
    for sec, pairs in props.items():
        for k,wanted in pairs.items():
            check(config[sec][k]==wanted, folder,sec,k,config[sec][k],wanted)
    return config


def native_names():
    for i in range(4):
        cpu=f"system.cpu{i}."
        for key,stat in zip(NATIVE,("commitStats0.numInsts", "numCycles", f"dcache.ReadReq.misses::cpu{i}.data",
                                    f"dcache.ReadReq.missLatency::cpu{i}.data"),strict=True):
            yield (cpu+stat).encode(), (i,key)


def native(folder, count, receipt):
    anchors=dict(native_names())
    tracked={b"simTicks",*anchors}
    out={}
    h=hashlib.sha256()
    length=0
    with raw(folder,"stats.txt") as f:
        for line in f:
            h.update(line)
            length+=len(line)
            if line.startswith(b"---------- Begin"):
                snapshot={}
            elif line.startswith(b"---------- End"):
                if b"simTicks" not in snapshot:
                    continue
                time=snapshot.pop(b"simTicks")
                values=tuple(tuple(snapshot.get(k,0) for k,x in anchors.items() if x[0]==i) for i in range(4))
                if time in out:
                    check(values==out[time] and time==count*STEP,"duplicate cutpoint",folder,time)
                out[time]=values
            elif line.startswith((b"simTicks", b"system.cpu")):
                stat, _, tail=line.partition(b" ")
                if stat in tracked:
                    snapshot[stat]=int(tail.split(None,1)[0])
    check(list(out)==list(range(STEP,(count+1)*STEP,STEP)),folder,"stats dump window",len(out))
    same_digest(receipt,(length,h.hexdigest()),"stats.txt")
    return out


def probes(folder, count, receipt):
    schema=load(folder/"probe_schema.json")
    check(tuple(schema["l1d"])==FIELDS[2:] and schema["interval"]=="(begin,end]" and schema["unit"]=="ps",
          folder,"cohort schema",schema.get("l1d"),schema.get("interval"),schema.get("unit"))
    h=hashlib.sha256()
    length=0
    out=[]
    with raw(folder,"probe.jsonl") as f:
        for line in f:
            h.update(line)
            length+=len(line)
            point=json.loads(line)
            if "banks" not in point:
                continue
            check(point["tick"]==EPOCH+len(out)*STEP,folder,"probe time",point["tick"],len(out))
            check(len(point["cpu"])==4 and all(len(c)==len(FIELDS) for c in point["cpu"]),folder,"CPU vector")
            d=[dict(zip(FIELDS,c,strict=True)) for c in point["cpu"]]
            out.append(d)
    check(len(out)==count+1,folder,"probe count",len(out))
    same_digest(receipt,(length,h.hexdigest()),"probe.jsonl")
    return out


def deltas(folder,count, receipt, raw_native):
    probe=probes(folder,count,receipt)
    for s,(a,b) in enumerate(zip(probe,probe[1:]),1):
        for i,(start,stop) in enumerate(zip(a,b,strict=True)):
            if raw_native is not None:
                check(tuple(stop[k]-probe[0][i][k] for k in NATIVE)==raw_native[s*STEP][i],
                      folder,"probe/native",s,i)
            d={key:stop[key]-start[key] for key in FIELDS}
            check(d["inst"]>0 and d["cycles"]==100000 and min(d.values())>=0 and
                  d["native_miss_ticks"]==d["target_ticks"] and d["cross_targets"]<=d["targets"] and
                  d["cross_ticks"]<=d["target_ticks"] and (d["targets"]>0 or d["target_ticks"]==0) and
                  (d["cross_targets"]>0 or d["cross_ticks"]==0), folder,"delta accounting",s,i,d)
            yield dict(slice=s,begin_tick=EPOCH+(s-1)*STEP,end_tick=EPOCH+s*STEP,cpu=i,**d)


def case_data(arg):
    summary, attempt, full = arg
    case=summary["case"]
    folder=SOURCE/attempt["path"]
    check(attempt["path"]==summary["run"] and attempt["exit"]=="0",case,"attempt linkage")
    cfg=hw(folder)
    run=load(folder/"run.json")
    receipt=load(folder/"receipt.json")
    stat=next(r for r in receipt["raw"] if r["raw_file"]=="stats.txt")
    check(receipt["case"]==case and receipt["exit"]==0 and receipt["archive"]=="verified" and
          receipt["attempt"]==attempt["attempt"] and stat["raw_sha256"]==attempt["stats_sha256"] and
          stat["raw_bytes"]==int(attempt["stats_bytes"]) and
          fingerprint(folder/"command.txt")==attempt["command_sha256"] and
          fingerprint(folder/"config.ini")==attempt["config_sha256"], case,"receipts")
    kind=summary["mode"]
    bypass=kind=="cpu-only"
    period=24 if bypass else int(kind.removeprefix("fixed"))
    mode="cpu-only" if bypass else "performance"
    phase=int(summary["phase_us"])
    hz=int(summary["hz"])
    check((run["mode"],run["roi_start"],run["roi_end"],run["roi_slices"],run["cpu_count"],run["clock_period_ticks"],
           run["memory_channels"],run["budget_period"],run["dynamic_phase_us"],run["online_mode"],run["cause"])==
          (mode,EPOCH,EPOCH+400*STEP,400,4,1000,1,period,phase,None,"simulate() limit reached") and
          not run["feedback"] and not run["replay_periods"] and
          run["npu_start_ticks"]==([None,None] if bypass else [EPOCH-50_000_000]*2) and
          cfg["system.dma_budget"]["period_cycles"]==str(period) and
          cfg["system.dma_budget"]["real_time"]=="true" and cfg["system.stream0"]["fps"]==str(hz)==cfg["system.stream1"]["fps"],
          case,"frozen configuration",period,phase,hz)
    src=SOURCE/"data"/"exports"/(case+"-"+attempt["attempt"])/"cpu.csv.gz"
    n=native(folder,400,receipt) if full else None
    points=[]
    with gzip.open(src,"rt",encoding="utf-8",newline="") as data:
        exported=csv.DictReader(data)
        for row, observed in zip(exported,deltas(folder,400,receipt,n),strict=True):
            want={key:int(value) for key,value in row.items()}
            check(want==observed,case,"frozen CPU export against raw probe",want,observed)
            points.append(observed)
    check(len(points)==1600,case,"export count",len(points))
    for i in range(4):
        for k in ("inst","cycles"):
            check(sum(r[k] for r in points if r["cpu"]==i)==int(summary[f"cpu{i}_{k}"]),case,"full ROI",i,k)
    info=dict(case=case,attempt=attempt["attempt"],config_sha256=attempt["config_sha256"],
              stats_sha256=stat["raw_sha256"],stats_bytes=stat["raw_bytes"],stats_verified=int(full),
              rows=len(points),cpu_gzip_sha256=fingerprint(src),mapping_sha256=fingerprint(folder/"mapping.json"),
              run_mode=mode,firmware=run["binaries"],clock_ps=run["clock_period_ticks"], phase_us=phase,
              first_cpu3=run["blind_first_cpu3_us"],hz=hz)
    print(case,"PASS",len(points),"native" if full else "probe",flush=True)
    return case,points,info


def calibration(full):
    attempted=index([r for r in rows(CAL_SOURCE/"attempts.csv") if r["accepted"]=="1"],"case")["m-calibration"]
    folder=CAL_SOURCE/attempted["path"]
    hw(folder)
    run=load(folder/"run.json")
    receipt=load(folder/"receipt.json")
    check((run["mode"],run["roi_start"],run["roi_end"],run["roi_slices"],run["dynamic_phase_us"],
           run["clock_period_ticks"],run["npu_start_ticks"],run["cause"])==
          ("cpu-only",EPOCH,EPOCH+100*STEP,100,5000,1000,[None,None],"simulate() limit reached"),"calibration setup")
    check(fingerprint(folder/"command.txt")==attempted["command_sha256"] and attempted["exit"]=="0",
          "calibration receipt")
    frozen=rows(CAL_SOURCE/"calibration.csv")
    n=native(folder,100,receipt) if full else None
    observed=list(deltas(folder,100,receipt,n))
    coefficients=[]
    summary=[]
    for i in range(4):
        source=[r for r in observed if r["cpu"]==i]
        by_fields={k:sum(r[k] for r in source) for k in FIELDS}
        native_matches={"miss":"native_misses","targets":"targets","wait":"target_ticks","native_wait":"native_miss_ticks",
                        "strict_cross":"cross_targets","strict_cross_wait":"cross_ticks"}
        for k,v in native_matches.items():
            check(int(frozen[i][k])==by_fields[v],"raw calibration/frozen calibration",i,k)
        coefficients.append((by_fields["targets"],by_fields["target_ticks"]))
        summary.append(dict(cpu=i,**by_fields,stats_verified=int(full),source=attempted["path"],
                            native_stats_sha256=attempted["stats_sha256"]))
    print("m-calibration PASS",len(observed),"integer rows",flush=True)
    return coefficients,summary


def verify_population(summary):
    wanted={f"{name}-fixed{p}" for name,periods in CASES.items() for p in periods}
    selected=[r for r in summary if re.fullmatch(r"fixed\d+",r["mode"])]
    check(set(index(selected,"case"))==wanted and len(selected)==42,"frozen fixed groups",wanted)
    dist=Counter((r["hz"],r["kind"]) for r in selected)
    check(dist=={("75","main"):30,("75","extra"):6,("90","extra"):6},"frozen frequency coverage",dist)
    baselines=index([r for r in summary if r["mode"]=="cpu-only"],"input")
    check(set(baselines)==set(CASES),"one baseline per input",baselines.keys())
    return selected,baselines


def pair_labels(curr, base, summary, old_mask):
    masks=[]
    short=[]
    derived=Counter()
    for at in range(0,len(curr),4):
        mask=0
        for x,y in zip(curr[at:at+4],base[at:at+4],strict=True):
            j=x["cpu"]
            check((x["slice"],x["begin_tick"],x["end_tick"],j)==
                  (y["slice"],y["begin_tick"],y["end_tick"],y["cpu"]),summary["case"],"pair window")
            left=x["inst"]*y["cycles"]
            right=y["inst"]*x["cycles"]
            short.append(Fraction(left,right))
            if left*10 < right*9:
                mask |= 1<<j
                derived[f"low{j}"]+=1
            for prefix,row in (("",x),("base_",y)):
                for key in ("inst","cycles"):
                    derived[f"{prefix}cpu{j}_{key}"]+=row[key]
        masks.append(mask)
    derived["low_slices"]=sum(bool(v) for v in masks)
    derived["low_core_slices"]=sum(v.bit_count() for v in masks)
    streak=largest=0
    for v in masks:
        streak=streak+1 if v else 0
        largest=max(streak,largest)
    derived["longest_low_slices"]=largest
    for j in range(4):
        derived[f"low{j}"]+=0
    check(all(int(summary[k])==amount for k,amount in derived.items()),summary["case"],"5.2 integer totals")
    check("".join(format(v,"x") for v in masks)==old_mask and float(min(short))==float(summary["worst_100us"]),
          summary["case"],"5.2 exact short mask / minimum")
    full=[Fraction(derived[f"cpu{j}_inst"]*derived[f"base_cpu{j}_cycles"],
                   derived[f"base_cpu{j}_inst"]*derived[f"cpu{j}_cycles"]) for j in range(4)]
    check(all(float(v)==float(summary[f"cpu{j}_ratio"]) for j,v in enumerate(full)) and
          int(min(full)>=Fraction(9,10))==int(summary["cpu_pass"]),summary["case"],"5.2 full IPC")
    return masks


def signal(rows_, coeffs, minimum, selection=range(4), rolling=1):
    result=[]
    for right in range(1,401):
        best=leader=None
        if right>=rolling:
            for j in selection:
                samples=[rows_[4*k+j] for k in range(right-rolling,right)]
                targets=sum(v["targets"] for v in samples)
                if targets<minimum:
                    continue
                wait=sum(v["target_ticks"] for v in samples)
                ct,cw=coeffs[j]
                r=Fraction(wait*ct,targets*cw)
                if best is None or r>best:
                    best,leader=r,j
        result.append((best,leader))
    return result


def risk(labels, sig, horizon=1, thresh=MAIN_HIGH, allowed=None, onsets=False, persistence=False):
    count=Counter(tp=0,fp=0,fn=0,tn=0,missing=0,missing_positive=0,opportunities=0,positive=0)
    for k in range(len(labels)-horizon):
        if onsets and labels[k] or allowed is not None and k not in allowed:
            continue
        actual=bool(labels[k+horizon])
        count["opportunities"]+=1
        count["positive"]+=actual
        s,_=sig[k]
        if s is None:
            count["missing"]+=1
            count["missing_positive"]+=actual
            continue
        pred=bool(labels[k]) if persistence else s>thresh
        tag={(True,True):"tp",(True,False):"fp",(False,True):"fn",(False,False):"tn"}[pred,actual]
        count[tag]+=1
    return count


def low_risk(labels, sig, threshold=MAIN_LOW):
    count=Counter({k:0 for n in range(1,4) for k in (f"n{n}",f"y{n}",f"onset{n}")})
    consecutive=0
    for k,(sample,_) in enumerate(sig[:-1]):
        consecutive=consecutive+1 if sample is not None and sample<threshold else 0
        for n in range(1,4):
            if consecutive>=n:
                count[f"n{n}"]+=1
                count[f"y{n}"]+=bool(labels[k+1])
                count[f"onset{n}"]+=not labels[k] and bool(labels[k+1])
    return count


def analyse_case(case, labels, cpu, calib):
    signals={f"min{n}":signal(cpu,calib,n) for n in (8,32,128)}
    signals.update(nonempty=signal(cpu,calib,1),ptr=signal(cpu,calib,32,(0,2)),
                   stream=signal(cpu,calib,32,(1,3)),rolling3=signal(cpu,calib,32,rolling=3))
    main=signals["min32"]
    primary=risk(labels,main)
    pre=risk(labels,main,onsets=True)
    streak=low_risk(labels,main)
    valid=sum(primary[k] for k in ("tp","fp","fn","tn"))
    check(valid+primary["missing"]==399,case,"next-window coverage")
    result=dict(case=case,low=sum(bool(x) for x in labels),valid=valid,missing=primary["missing"],
                **{k:primary[k] for k in ("tp","fp","fn","tn")},onsets=pre["tp"]+pre["fn"],hits=pre["tp"],
                **{k:streak[k] for k in ("n1","y1","n2","y2","n3","y3")})
    shared={k for k in range(399) if all(col[k][0] is not None for col in signals.values())}
    reports=[]
    def add(kind, name, item, threshold=MAIN_HIGH):
        reports.append(dict(case=case,task=kind,signal=name,threshold=str(threshold),**item))
    add("next","main",primary)
    add("onset","main",pre)
    add("same400","main",risk(labels,main,horizon=0))
    add("same399","main",risk(labels,main,horizon=0,allowed=set(range(399))))
    add("persistence","main-support",risk(labels,main,persistence=True))
    add("persistence","full-support",risk(labels,[(0,None)]*400,persistence=True))
    for name,trace in signals.items():
        pair={k for k in range(399) if main[k][0] is not None and trace[k][0] is not None}
        add("next-available",name,risk(labels,trace))
        add("next-all-shared",name,risk(labels,trace,allowed=shared))
        add("next-pair-shared",name,risk(labels,trace,allowed=pair))
        add("next-pair-shared-reference",name,risk(labels,main,allowed=pair))
    for n in (8,32,128):
        for high in (106,109,112,115,118,121):
            threshold=Fraction(high,100)
            add("high-sensitivity",f"min{n}",risk(labels,signals[f"min{n}"],thresh=threshold),threshold)
    low=[]
    for n in (8,32,128):
        for t in (100,102,105,108,111):
            threshold=Fraction(t,100)
            low.append(dict(case=case,min_targets=n,threshold=str(threshold),
                            **low_risk(labels,signals[f"min{n}"],threshold)))
    first_miss=next((k+1 for k in range(399) if not labels[k] and labels[k+1] and
                     main[k][0] is not None and main[k][0]<=MAIN_HIGH),None)
    first_fp=next((k+1 for k in range(399) if not labels[k] and not labels[k+1] and
                   main[k][0] is not None and main[k][0]>MAIN_HIGH),None)
    markers=[]
    for k,(value,leader) in enumerate(main):
        markers.append(dict(case=case,slice=k+1,mask=format(labels[k],"x"),
                            signal_n=value.numerator if value is not None else "",
                            signal_d=value.denominator if value is not None else "",
                            leader=leader if leader is not None else "",onset_fn=int(first_miss==k+1),
                            nonlow_fp=int(first_fp==k+1)))
    return result,reports,low,markers


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs",type=int,default=4)
    parser.add_argument("--probe-only",action="store_true",help="skip only the slower direct native stats parse and gzip SHA pass")
    args=parser.parse_args()
    check(1<=args.jobs<=6,"jobs outside moderate limit")
    summary=rows(SOURCE/"summary.csv")
    current,baseline=verify_population(summary)
    attempts=index([x for x in rows(SOURCE/"attempts.csv") if x["selected"]=="1"],"case")
    old_masks=index(rows(SOURCE/"low_masks.csv"),"case")
    together=[*current,*baseline.values()]
    full=not args.probe_only
    coeffs,cal_detail=calibration(full)
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        store={name:(data,info) for name,data,info in
               pool.map(case_data,[(c,attempts[c["case"]],full) for c in together])}
    cases,sensitivity,low_sensitivity,timeline=[],[],[],[]
    for c in current:
        name=c["case"]
        base=baseline[c["input"]]
        other=base["case"]
        check(c["base_case"]==other and c["base_run"]==base["run"] and old_masks[name]["base_case"]==other and
              all(c[k]==base[k] for k in ("input","phase_us","layout","addr","hz")),name,"baseline identity",other)
        raw,info=store[name]
        base_raw,base_info=store[other]
        check(all(info[k]==base_info[k] for k in ("mapping_sha256","firmware","phase_us","first_cpu3","hz")),
              name,"effective baseline identity",other)
        labels=pair_labels(raw,base_raw,c,old_masks[name]["low_mask"])
        a,b,d,e=analyse_case(name,labels,raw,coeffs)
        cases.append(a); sensitivity.extend(b); low_sensitivity.extend(d); timeline.extend(e)
    modes={"cpu-only": [name for name in store if name.endswith("-cpu-only")],
           "fixed":[name for name in store if not name.endswith("-cpu-only")]}
    check((len(modes["cpu-only"]),len(modes["fixed"]))==(12,42),"final population")
    write("independent.csv",cases,PRIMARY)
    write("calibration_check.csv",cal_detail)
    write("independent_sensitivity.csv",sensitivity)
    write("independent_low_sensitivity.csv",low_sensitivity)
    write("independent_timeline.csv",timeline)
    write("input_audit.csv",[{k:v for k,v in data[1].items() if k!="firmware"} for data in store.values()])
    with gzip.open(HERE/"independent_ints.csv.gz","wt",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,("case","slice","begin_tick","end_tick","cpu",*FIELDS),lineterminator="\n")
        writer.writeheader()
        for name,(raw,_) in store.items():
            writer.writerows(dict(case=name,**v) for v in raw)
    totals={k:sum(v[k] for v in cases) for k in PRIMARY[1:]}
    print("VERIFIED",len(current),"fixed",len(baseline),"baselines",sum(len(v[0]) for v in store.values()),"CPU records",flush=True)
    print("TOTAL",json.dumps(totals,separators=(",",":")),flush=True)


if __name__=="__main__":
    main()
