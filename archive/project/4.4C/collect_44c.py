"""Read-only extraction of full-window DRAM and per-device endpoint receipts."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
from hashlib import sha256
import json
from pathlib import Path
from collections import defaultdict

from plan import BATCH,mains
from address_layout import decode
from run import official
from native_support import BANK_FIELDS,CORE,config,diff,device_state,open_raw,table,unpack

NAMES=("npu0","npu1","isp","display")
TRANSPORT=("new","accepted","returned","rejected","retries","inflight","retained")


def first_and_last(run):
    schema=json.loads((run/"probe_schema.json").read_text())
    with open_raw(run,"probe.jsonl") as f:
        first=next(f)
        count=1
        for last in f:
            count+=1
    assert count==401
    return (unpack(json.loads(s),schema) for s in (first,last))


def compare_configs(a,b):
    c,d=map(config,(a/"config.ini",b/"config.ini"))
    assert c.sections()==d.sections()
    for section in c.sections():
        changed={k for k in c[section].keys()|d[section].keys() if c[section].get(k)!=d[section].get(k)}
        allowed={"period_cycles"} if section=="system.dma_budget" else set()
        if section.startswith("system.cpu") and section.endswith(".workload"):
            allowed={"cwd"}
            for model,run in ((c,a),(d,b)):
                launch=json.loads((run/"launch.json").read_text())
                assert model[section]["cwd"]==launch["cwd"]
        assert changed.issubset(allowed),(section,sorted(changed))


def collect(c):
    run=official(c)
    a,b=first_and_last(run)
    metrics=json.loads((run/"audit.json").read_text())
    ref=official(c.base_case)
    compare_configs(run,ref)
    transport=[]
    for name,first,last in zip(NAMES,device_state(a),device_state(b),strict=True):
        out=dict(case=c.name,source=name)
        change=[x-y for x,y in zip(last,first,strict=True)]
        for field,x,y,q in zip(TRANSPORT,first,last,change,strict=True):
            out[f"{field}_start"]=x
            out[f"{field}_end"]=y
            out[f"{field}_delta"]=q
        assert change[0]==change[1]+change[6] and change[1]==change[2]+change[5] and change[3]-change[4]==change[6]
        assert change[0]==metrics[f"{name}_requests"]
        transport.append(out)
    memory=[]
    for (src,rdwr),last in sorted(b["source"].items()):
        old=a["source"][(src,rdwr)]
        d=diff(old,last,("ingress","merged_or_forwarded","rejected","scheduled","useful_bytes","burst_bytes"))
        assert d["ingress"]-d["merged_or_forwarded"]-d["scheduled"]==last["pending"]-old["pending"]
        memory.append(dict(case=c.name,source=src,rw="W" if rdwr else "R",
                           pending_start=old["pending"],pending_end=last["pending"],
                           command_at_start_ps=old["column_max"],command_at_end_ps=last["column_max"],
                           data_tail_at_start_ps=old["data_end_max"],data_tail_at_end_ps=last["data_end_max"],**d))
    banks=[]
    grouped=defaultdict(int)
    for (src,rw,rank,bank),last in sorted(b["bank"].items()):
        d=diff(a["bank"].get((src,rw,rank,bank),{}),last,BANK_FIELDS)
        if not d["scheduled"]:
            continue
        assert d["scheduled"]==d["hit"]+d["no_open"]+d["different_open"]
        grouped[src,"W" if rw else "R"]+=d["scheduled"]
        banks.append(dict(case=c.name,source=src,rw="W" if rw else "R",rank=rank,bank=bank,**d,
                          conflict_per_1000=1000*d["different_open"]/d["scheduled"]))
    assert all(r["scheduled"]==grouped[r["source"],r["rw"]] for r in memory)
    evictions=[]
    for key in sorted(b["evict"]):
        d=b["evict"][key]-a["evict"].get(key,0)
        if d:
            assert d>0
            evictions.append(dict(case=c.name,opener=key[0],issuer=key[1],rank=key[2],bank=key[3],evictions=d))
    assert sum(x["evictions"] for x in evictions)==sum(x["different_open"] for x in banks)
    conservation=dict(case=c.name,input=c.input,mode=c.mode,baseline=c.base_case,
                      **{k:metrics[k] for k in ("slots","grants","natural_idle","gate_idle","npu0_requests","npu1_requests",
                         "isp_requests","display_requests","npu0_unfinished_delta","npu1_unfinished_delta","isp_due",
                         "display_due","isp_delivered","display_delivered","intervals_checked","native_memory_segments",
                         "grant_retry_inflight","mem_queue_continuity","tile_boundary")},config_pair=1)
    mapping=json.loads((run/"mapping.json").read_text())
    active={"cpu0.data":mapping["cpu_pages"],"cpu2.data":[],
            "npu0":mapping["npu_pages"][0],"npu1":mapping["npu_pages"][1]}
    map_service=[]
    for source,pages in active.items():
        vector=[0]*16
        for r in banks:
            if r["source"]==source and (not source.endswith(".data") or r["rw"]=="R"):
                vector[8*r["rank"]+r["bank"]]+=r["scheduled"]
        expected={8*decode(pa)[1]+decode(pa)[2] for pa in pages}
        outside=sum(v for i,v in enumerate(vector) if i not in expected)
        if c.addr!="O" and source.startswith("npu"):
            assert outside==0,(c.name,source,expected,vector)
        map_service.append(dict(case=c.name,source=source,actual="|".join(map(str,vector)),
            expected_banks="|".join(map(str,sorted(expected))),scheduled=sum(vector),
            outside=outside if expected else ""))
    return conservation,transport,memory,banks,evictions,map_service


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--jobs",type=int,default=6)
    a=p.parse_args()
    with ProcessPoolExecutor(max_workers=a.jobs) as executor:
        batches=list(executor.map(collect,mains()))
    first,*rest=zip(*batches,strict=True)
    assert len(first)==280
    table(BATCH/"conservation.csv",first)
    for name,subsets in zip(("device_endpoints","dram_sources_full","dram_banks_full","dram_evictions_full","mapping_service"),rest,strict=True):
        table(BATCH/(name+".csv"),[r for rows in subsets for r in rows])
    print("280 config pairs and exact full-window request/bank/eviction accounts PASS",flush=True)

if __name__=="__main__":
    main()

