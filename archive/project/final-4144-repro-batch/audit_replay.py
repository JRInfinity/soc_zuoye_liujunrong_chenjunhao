"""Compare fresh native statistics and all archived observed control edges."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
from itertools import zip_longest
from pathlib import Path
import re

from audit_originals import HERE, ROOT, write

SENTINEL=object()

def opener(path):
    return gzip.open(path,mode="rt",encoding="utf-8") if path.suffix==".gz" else path.open(encoding="utf-8")

def compare_json(a,b):
    if isinstance(a,dict) and isinstance(b,dict):
        for key in sorted(a.keys()|b.keys()):
            for k,old,new in compare_json(a.get(key,SENTINEL),b.get(key,SENTINEL)):
                yield f".{key}{k}",old,new
    elif isinstance(a,list) and isinstance(b,list):
        for i,(x,y) in enumerate(zip_longest(a,b,fillvalue=SENTINEL)):
            for k,old,new in compare_json(x,y):
                yield f"[{i}]{k}",old,new
    elif a!=b:
        yield "",a,b

def archived(folder,name):
    paths=(folder/name,folder/(name+".gz"))
    return next((p for p in paths if p.is_file()),None)

def native(path):
    with opener(path) as stream:
        row={}
        for line in stream:
            if line.startswith("----------"):
                if line.startswith("---------- End") and row:
                    yield row
                    row={}
                continue
            core=line.partition("#")[0].split()
            if len(core)>=2 and not core[0].lower().startswith(("host","async")):
                row[core[0]]=tuple(core[1:])

def domain(key):
    if key.startswith("system.cpu"):
        if any(s in key for s in ("numInsts","commit","numCycles","dcache","icache")):
            return "cpu"
    if key.startswith("system.npu"):
        return "npu"
    if key.startswith("system.stream"):
        return "media"
    if key.startswith("system.dma_budget"):
        return "gate"
    if key.startswith("system.mem_ctrl"):
        return "dram"
    return "other"

def one(path):
    receipt=json.loads(path.read_text())
    attempt=path.parent
    ref=ROOT/receipt["reference"]
    stage,case=receipt["stage"],receipt["case"]
    observations=Counter()
    mismatches=Counter()
    details=[]
    relevant=Counter()
    longest=[]
    def mismatch(where,key,a,b):
        mismatches[where]+=1
        details.append((stage,case,attempt.name,where,key,
                        "<missing>" if a is SENTINEL else repr(a),
                        "<missing>" if b is SENTINEL else repr(b)))
    for i,(old,new) in enumerate(zip_longest(native(archived(ref,"stats.txt")),
             native(archived(attempt,"stats.txt")),fillvalue=SENTINEL),1):
        observations["native_snapshots"]+=1
        if old is SENTINEL or new is SENTINEL:
            mismatch("stats",str(i),old is not SENTINEL,new is not SENTINEL)
            continue
        for key in old.keys()|new.keys():
            d=domain(key)
            relevant[d]+=1
            if old.get(key,SENTINEL)!=new.get(key,SENTINEL):
                mismatch(d,f"{i}:{key}",old.get(key,SENTINEL),new.get(key,SENTINEL))
            if d=="npu" and re.search(r"gap|longestNoProgress|stall.*interval",key,re.I):
                longest.append(key)
    signals=["switches.tsv","control_events.json","edges.jsonl","votes.jsonl",
             "probe.jsonl","probe_halfopen.jsonl","probe_schema.json","mapping.json"]
    for name in signals:
        old,new=archived(ref,name),archived(attempt,name)
        if old is None and new is None:
            continue
        if old is None or new is None:
            mismatch("timeline",name,bool(old),bool(new))
            continue
        with opener(old) as a,opener(new) as b:
            for i,(x,y) in enumerate(zip_longest(a,b,fillvalue=SENTINEL),1):
                observations["observed_lines"]+=1
                if x!=y:
                    mismatch("timeline",f"{name}:{i}",x if x is SENTINEL else x[:400],
                             y if y is SENTINEL else y[:400])
    old=json.loads((ref/"run.json").read_text())
    new=json.loads((attempt/"run.json").read_text())
    for name,a,b in compare_json(old,new):
        observations["run_metadata_differences"]+=1
        mismatch("run_json",name,a,b)
    if not set(longest):
        mismatch("npu","missing_max_gap_observables",False,False)
    with (ref/"config.ini").open() as a,(attempt/"config.ini").open() as b:
        for i,(x,y) in enumerate(zip_longest(a,b,fillvalue=SENTINEL),1):
            if x!=y:
                if isinstance(x,str) and isinstance(y,str) and x.startswith("cwd=") and y.startswith("cwd="):
                    observations["cwd_only"]+=1
                else:
                    mismatch("config",str(i),x,y)
    receipt_out=(stage,case,attempt.name,receipt["exit"],observations["cwd_only"],observations["native_snapshots"],
         observations["observed_lines"],sum(mismatches.values()),
         *[mismatches[d] for d in ("cpu","npu","media","gate","dram","timeline","other","run_json","config","stats")],
         "|".join(sorted(set(longest))),*[relevant[d] for d in ("cpu","npu","media","gate","dram","other")],
         receipt["started"],receipt["ended"],int(not mismatches and receipt["exit"]==0))
    print(stage,case,"snapshots",observations["native_snapshots"],"differences",dict(mismatches),flush=True)
    return receipt_out,details

def main():
    attempts=sorted((HERE/"replay").glob("*/*/*/receipt.json"))
    with ThreadPoolExecutor(min(len(attempts),4)) as jobs:
        data=list(jobs.map(one,attempts))
    write(HERE/"recheck.csv","stage,case,attempt,exit,cwd_fields,snapshots,observed_lines,differences,cpu_diff,npu_diff,media_diff,gate_diff,dram_diff,timeline_diff,other_diff,run_diff,config_diff,stats_diff,gap_keys,cpu_values,npu_values,media_values,gate_values,dram_values,other_values,started,ended,pass",
          (row for row,_ in data))
    write(HERE/"recheck_differences.csv","stage,case,attempt,dimension,point,reference,actual",
          (r for _,details in data for r in details))

if __name__=="__main__":
    main()
