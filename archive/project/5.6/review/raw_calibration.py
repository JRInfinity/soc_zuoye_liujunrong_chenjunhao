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


