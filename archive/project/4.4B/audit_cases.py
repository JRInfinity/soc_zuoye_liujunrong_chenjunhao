"""Verify every process against native counters, request conservation and historical controls."""
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import argparse
import csv
import json
from pathlib import Path

from runner_support import BATCH, ROOT, historical, official
from schedule import ARM, G, HOLD, ROI, extra, plan, sample_offsets
from address_layout import addresses, PAGE, POOL_PAGES, NPU_POOL_PAGES, VA
from native_support import (US, STEP, BANK_FIELDS, CORE, DMA_REGION, SCOPE, config, before_after_banks,
    core_native, csv_rows, diff, drain, get_snapshots, open_raw, parse_stats, residual, result_rows,
    table, unpack, verify_interval)

START = 25_000 * US
EPOCH = {"D": 81_000, "V": 97_200}
TRANSPORT_STAT = (
    ("new", "newRequests"), ("rejected", "rejected"), ("retries", "retries"),
    ("rd_accepted", "readRequests"), ("wr_accepted", "writeRequests"),
    ("rd_returned", "readResponses"), ("wr_returned", "writeResponses"),
    ("complete_lifetime", "completedTiles"),
)
VIDEO_STAT = (
    ("new", "newRequests"), ("rejected", "rejected"), ("retries", "retries"),
    ("accepted_bytes", "issuedBytes"), ("response_bytes", "responseBytes"),
    ("raster", "rasterLines"), ("delivered", "deliveredLines"),
    ("overflow", "overflowLines"), ("underflow", "underflowLines"),
)


def read_early(run, schema, first):
    with open_raw(run, "probe_halfopen.jsonl") as f:
        early = [unpack(json.loads(line), schema) for line in f]
    return {s["tick"]: s for s in [first, *early]}


def marks(run):
    with (run/"switches.tsv").open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    return [{k:(v if k=="state" else int(v)) for k,v in row.items()} for row in rows]


def hardware_and_clock(case, run, meta):
    ref = historical(case)
    old_meta = json.loads((ref / "run.json").read_text())
    for field in ("clock_period_ticks","dma_launch_tick","roi_start",
                  "npu_count","cpu_count","stream_types", "npu_start_ticks"):
        if field in meta or field in old_meta:
            assert meta[field] == old_meta[field], (case.name,field,meta[field],old_meta[field])
    mapped=case.layout not in ("off","contiguous")
    assert meta["mapping_layout"]==case.layout and not meta["mapping_probe"]
    assert len(meta["workbegin_ticks"])==4 and max(meta["workbegin_ticks"])<24_950*US
    if mapped:
        assert meta["binaries"]==[str(ROOT/"workload/mapped"),*old_meta["binaries"][1:]]
    else:
        assert meta["workbegin_ticks"]==old_meta["workbegin_ticks"] and meta["binaries"]==old_meta["binaries"]
    assert (meta["roi_start"],meta["roi_end"]) == (START, START + ROI*US)
    assert meta["clock_period_ticks"] == 1000 and meta["feedback"] == []
    assert meta["cause"] == "simulate() limit reached"
    assert meta["pulse_input"] == case.input and meta["pulse_onset_us"] == (case.onset_us or None)
    if case.kind=="B":
        assert meta["pulse_arm"] == case.arm
    cfg,old = (config(d/"config.ini") for d in (run,ref))
    sections = (*SCOPE, *(f"system.cpu{i}.{sub}" for i in range(4) for sub in ("dcache","icache","workload")))
    for s in sections:
        a,b = (dict(source[s]) for source in (cfg,old))
        if s.endswith(".workload"):
            assert Path(a.pop("cwd")).is_absolute() and Path(b.pop("cwd")).is_absolute()
            if mapped and s=="system.cpu0.workload":
                assert a.pop("cmd")==str(ROOT/"workload/mapped")
                assert b.pop("cmd")==old_meta["binaries"][0]
        if s in ("system.npu0","system.npu1"):
            expected_pool=mapped and s=="system.npu0"
            assert int(a.pop("trial_pool_pages"))==(POOL_PAGES if expected_pool else 0)
            assert int(a.pop("trial_npu_pages"))==(NPU_POOL_PAGES if expected_pool else 0)
            assert not a.pop("verify_ring_file")
        assert a == b, (case.name,s,{k:(a.get(k),b.get(k)) for k in a.keys()|b.keys() if a.get(k)!=b.get(k)})
    assert cfg["system.dma_budget"]["period_cycles"] == "24"
    assert cfg["system.dma_budget"]["real_time"] == "true"
    assert cfg["system.dma_budget"]["dynamic"] == "false"
    assert all(cfg[f"system.npu{i}"]["compute_cycles"]=="256" for i in range(2))
    actual = marks(run)
    for cpu in (1,3):
        got = [m for m in actual if m["cpu"]==cpu]
        nominal = ([0,5000] if case.input=="D" else
                   [0,*range(50 if cpu==1 else 300,ROI,500)])
        assert len(got)==len(nominal), (case.name,cpu,len(got),nominal)
        for index,(m,t) in enumerate(zip(got,nominal,strict=True)):
            assert m["phase_index"] == index and m["target_tick"] == START+t*US
            assert m["state"] == ("compute" if index%2==0 else "stream")
            assert 0 <= m["actual_tick"]-m["target_tick"] == m["error_ps"] < US
    if not mapped:
        assert actual == [m for m in marks(ref) if m["actual_tick"]<=START+ROI*US], case.name
    return actual


def slots_exact(a,b,half_open):
    first = a["gate"]["next_slot"]
    period = a["gate"]["period"] * 1000
    right = b["tick"] - int(half_open)
    count = 0 if not first or first>right else 1+(right-first)//period
    assert b["gate"]["slots"]-a["gate"]["slots"]==count,(a["tick"],b["tick"],first,count)
    assert b["gate"]["next_slot"] == (first+count*period if first else 0)
    assert b["gate"]["period"]==24


def audit(case):
    run = official(case)
    assert run is not None, case.name
    meta = json.loads((run/"run.json").read_text())
    actual = hardware_and_clock(case,run,meta)
    schema = json.loads((run/"probe_schema.json").read_text())
    coarse = get_snapshots(run)
    early = read_early(run,schema,coarse[0])
    assert meta["probe_rows"]==len(coarse)+len(early)-1
    hard,fine = sample_offsets(case.input)
    assert set(early)=={START+t*US for t in hard|fine}
    assert all(p["hard"]==(t in hard) for t,p in (( (k-START)//US,s) for k,s in early.items()))
    assert [p["tick"] for p in coarse]==list(range(START,START+ROI*US+1,STEP))
    assert all(p["hard"] for p in coarse)
    assert [(s["tick"],s["edge"],s["after"]) for s in early.values() if s["edge"]] == (
        [(START+case.onset_us*US,"pause",list(map(int,ARM[case.arm]))),(START+(case.onset_us+HOLD)*US,"resume",[0,0])]
        if case.kind=="B" else [])
    for a,b in zip(early.values(),list(early.values())[1:]):
        verify_interval(a,b)
        slots_exact(a,b,True)
    # The gate's lifetime probes are anchored by fresh native stats at ROI zero.
    for a in coarse:
        b = early[a["tick"]]
        count = int(b["gate"]["next_slot"]==a["tick"])
        assert a["gate"]["slots"]-b["gate"]["slots"]==count
        assert a["after"]==b["after"]
    first,last=coarse[0],coarse[-1]
    started=case.kind!="U"
    assert first["gate"]["next_slot"] == (START+16_000 if started else 0)
    with open_raw(run,"simulation.log") as f:
        log = f.read()
    ranges=[]
    prior_end=0
    for begin,length,name,rid in sorted(DMA_REGION.findall(log), key=lambda x:int(x[0])):
        begin,length,rid=int(begin),int(length),int(rid)
        assert begin%4096==0 and length%4096==0 and begin>=prior_end
        assert name.removeprefix("system.")==schema["requestors"][rid]
        ranges.append(dict(case=case.name,base=begin,length=length,requestor=name,id=rid))
        prior_end=begin+length
    assert len(ranges)==4
    by_name={r["requestor"]:r for r in ranges}
    mapping=json.loads((run/"mapping.json").read_text())
    assert mapping["original"]==[by_name[f"system.npu{i}"]["base"] for i in (0,1)]
    assert all(by_name[f"system.npu{i}"]["length"]==17*PAGE for i in (0,1))
    assert meta["first_dma_bases"]==[v[0] for v in mapping["npu_pages"]]
    if case.layout not in ("off","contiguous"):
        base=mapping["pool_base"]
        assert all(not (r["base"]<base+POOL_PAGES*PAGE and base<r["base"]+r["length"]) for r in ranges)
        pa0,pa1,pac=addresses(case.layout,base)
        assert [pa0,pa1]==mapping["npu_pages"] and pac==mapping["cpu_pages"]
        assert mapping["cpu_va"]==VA and mapping["cached"] and mapping["pool_pages"]==POOL_PAGES
    else:
        assert mapping["npu_pages"]==[[p+j*PAGE for j in range(17)] for p in mapping["original"]]
    originals=csv_rows(historical(case)/"snapshots_100us.csv")
    keys = set(originals[0])-{"end_tick"}
    native=parse_stats(run,keys)
    assert list(native)==list(range(STEP,ROI*US+1,STEP)),list(native)
    segments,sources,banks,evicts=[],[],[],[]
    for j,(a,b) in enumerate(zip(coarse,coarse[1:]),1):
        d = b["tick"]-START
        native_b=native[d]
        native_a=native.get(d-STEP,{})
        slots_exact(a,b,False)
        for i in range(4):
            new=b["cpu"][i]
            assert [new[k] for k in ("inst","cycles","native_misses","native_miss_ticks")]==core_native(native_b,i)
            assert new["target_ticks"]-first["cpu"][i]["target_ticks"]==new["native_miss_ticks"]
            assert new["cycles"]-a["cpu"][i]["cycles"]==100_000
        for i in range(2):
            for typ,prefix,watch in (("npu","npu",TRANSPORT_STAT),("stream","stream",VIDEO_STAT)):
                for pkey,nkey in watch:
                    assert b[typ][i][pkey]-first[typ][i][pkey]==native_b.get(f"system.{prefix}{i}.{nkey}",0), (case.name,j,i,pkey)
            epoch=b["stream"][i]["epoch"]
            if epoch:
                count=lambda tick:max(0,(tick-epoch)*EPOCH[case.input]//10**12)
                assert b["stream"][i]["raster"]-a["stream"][i]["raster"]==count(b["tick"])-count(a["tick"]), (case.name,j,i)
            else:
                assert not started and b["stream"][i]["raster"]==0
        for name in ("slots","grants"):
            assert b["gate"][name]==native_b.get(f"system.dma_budget.{name}",0)
        sf,bf,ef=before_after_banks(a,b,native_a,native_b,case.name,j)
        sources.extend(sf)
        banks.extend(bf)
        evicts.extend(ef)
        if case.layout in ("off","contiguous"):
            old=originals[j-1]
            failures=[(k,old[k],native_b.get(k,0)) for k in sorted(keys) if int(old[k] or 0)!=native_b.get(k,0)]
            assert not failures, (case.name,j,failures[:12])
        row=dict(case=case.name,slice=j,begin=a["tick"],end=b["tick"])
        for i in range(4):
            row.update({f"cpu{i}_{k}":v for k,v in diff(a["cpu"][i],b["cpu"][i],CORE).items()})
        row.update({f"gate_{k}":v for k,v in diff(a["gate"],b["gate"],
            ("slots","grants","gate_idle","natural_idle")).items()})
        for i in range(2):
            row.update({f"npu{i}_{k}":v for k,v in diff(a["npu"][i],b["npu"][i],
                ("complete_lifetime","new","rejected","retries")).items()})
            row.update({f"stream{i}_{k}":v for k,v in diff(a["stream"][i],b["stream"][i],
                ("raster","new","delivered","overflow","underflow","accepted_bytes","response_bytes")).items()})
        segments.append(row)
    result=result_rows(case,run,coarse,native,meta,log)
    result["mode"]=case.mode
    result.update(input=case.input,layout=case.layout,t_us=case.onset_us or "",snapshot_count=len(early),hard_count=len(hard),
        prefix_native_keys=len(keys),native_reference_slices=100 if case.layout in ("off","contiguous") else 0,
        reference=case.reference,max_mark_error_ps=max(m["error_ps"] for m in actual),
        first_slot_ps=(first["gate"]["next_slot"]-START if started else ""))
    assert sum(result[f"{n}_requests"] for n in ("npu0","npu1","isp","display"))==result["grants"]
    for i in range(4):
        for k in CORE:
            assert sum(row[f"cpu{i}_{k}"] for row in segments)==result[f"cpu{i}_{k}"]
    for name,media in (("isp",0),("display",1)):
        row=last["stream"][media]
        result[f"{name}_end_queued"]=row["queued_lines"]
        result[f"{name}_end_buffered"]=row["buffered_bytes"]
        result[f"{name}_epoch"]=row["epoch"]
    table(run/"segments_100us.csv",segments)
    table(run/"dram_sources_100us.csv",sources)
    table(run/"dram_banks_100us.csv",banks,("case","slice","requestor","direction","rank","bank",*BANK_FIELDS))
    table(run/"dram_evictions_100us.csv",evicts,("case","slice","opener","issuer","rank","bank","count"))
    table(run/"dma_layout.csv",ranges)
    (run/"audit.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(f"{case.name} PASS coarse=100 exact={len(early)} hard={len(hard)} hist={result['native_reference_slices']}",flush=True)
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--group",choices=("controls","pulse","all","available"),default="all")
    p.add_argument("--jobs",type=int,default=4)
    p.add_argument("--case",action="append",default=[])
    args=p.parse_args()
    selected=[c for c in (*plan(),*(r for r in extra() if not r.probe)) if args.group=="all" or
              (args.group=="controls" and c.kind!="B") or
              (args.group=="pulse" and c.kind=="B") or
              (args.group=="available" and official(c) is not None and (official(c)/"system_used.py").read_text().find("probe.schedule_halfopen()")!=-1)]
    if args.case:
        selected=[c for c in selected if c.name in args.case]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        results=list(pool.map(audit,selected))
    name="native_cases.csv" if args.group=="all" else f"native_{args.group}.csv"
    if results:
        table(BATCH/name,results)

if __name__=="__main__":
    main()
