"""Recompute native counters, gates, DRAM accounting and pulse timing from saved output."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from configparser import ConfigParser
import csv
import gzip
import io
import json
import re
from pathlib import Path

from run_probe import BATCH, REFERENCE, digest, historical, official, plan

US, STEP = 1_000_000, 100_000_000
DEVICES = ("npu0", "npu1", "isp", "display")
CORE = ("inst", "cycles", "targets", "target_ticks", "cross_targets", "cross_ticks",
        "native_misses", "native_miss_ticks")
SCOPE = ("system.mem_ctrl", "system.mem_ctrl.dram", "system.membus", "system.l2cache",
         "system.clk_domain", "system.npu0", "system.npu1", "system.stream0",
         "system.stream1", "system.dma_budget")
DMA_REGION = re.compile(r"(?:NPU|STREAM)_DMA_REGION base=(\d+) bytes=(\d+).*?name=(\S+) requestor=(\d+)")
FWD_WR = ("servicedByWrQ", "mergedWrBursts")
MEMCTRL = "system.mem_ctrl."
DRAM = MEMCTRL + "dram."
MEM_FIELDS = ("pending", "column_max", "data_end_max", "ingress", "merged_or_forwarded",
              "rejected", "scheduled", "useful_bytes", "burst_bytes")
BANK_FIELDS = ("scheduled", "hit", "no_open", "different_open", "entry_to_selection",
               "entry_to_column", "entry_to_data_end", "read_q_depth_sum",
               "write_q_depth_sum", "useful_bytes")


def table(path, rows, fields=None):
    rows = list(rows)
    fields = fields or list(dict.fromkeys(k for r in rows for k in r))
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(path)


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def open_raw(attempt, filename, mode="rt"):
    raw = attempt / filename
    if raw.exists():
        return raw.open(mode, encoding=None if "b" in mode else "utf-8")
    zipped = raw.with_suffix(raw.suffix + ".gz")
    return gzip.open(zipped, mode, encoding=None if "b" in mode else "utf-8")


def original_point_keys(case):
    if case.kind=="calibration":
        integer = parse_stats(historical(case),set())
        keys = set().union(*(p.keys() for p in integer.values()))
        assert sorted(integer)==list(range(STEP,101*STEP,STEP))
        return [dict(end_tick=25_000_000_000+t,**{k:p.get(k,0) for k in keys})
                for t,p in sorted(integer.items())],keys
    points = csv_rows(historical(case) / "snapshots_100us.csv")
    return points, set(points[0]) - {"end_tick"}


def parse_stats(run, reference_keys):
    points = {}
    prefixes = (b"system.mem_ctrl.", b"system.dma_budget.", b"system.npu0.", b"system.npu1.",
                b"system.stream0.", b"system.stream1.")
    cpu_names = set()
    for i in range(4):
        base = f"system.cpu{i}."
        cpu_names.update((base + "commitStats0.numInsts", base + "numCycles",
                          base + f"dcache.ReadReq.misses::cpu{i}.data",
                          base + f"dcache.ReadReq.missLatency::cpu{i}.data"))
    wanted = {key.encode() for key in reference_keys | cpu_names | {"simTicks"}}
    current = {}
    with open_raw(run, "stats.txt", "rb") as source:
        for line in source:
            if line.startswith(b"---------- Begin"):
                current = {}
            elif line.startswith(b"---------- End"):
                if b"simTicks" in current:
                    points[current[b"simTicks"]] = {k.decode(): v for k, v in current.items()}
            elif line.startswith(prefixes) or line.partition(b" ")[0] in wanted:
                parts = line.split(None, 2)
                if len(parts) >= 2 and parts[1].isdigit():
                    current[parts[0]] = int(parts[1])
    return points


def config(path):
    cfg = ConfigParser(interpolation=None, strict=False)
    cfg.optionxform = str
    cfg.read(path, encoding="utf-8")
    return cfg


def diff(a, b, keys):
    return {k: b.get(k, 0) - a.get(k, 0) for k in keys}


def keyed(keys, values):
    return dict(zip(keys, values, strict=True))


def unpack(raw, schema):
    memories = raw["memory"][4:]
    assert len(memories) == len(schema["requestors"]) * 2 * len(MEM_FIELDS)
    source = {}
    for i, requestor in enumerate(schema["requestors"]):
        for j in range(2):
            offset = (i*2+j)*len(MEM_FIELDS)
            source[requestor, j] = keyed(MEM_FIELDS, memories[offset:offset+len(MEM_FIELDS)])
    bank = {(schema["requestors"][r[0]], *r[1:4]): keyed(BANK_FIELDS, r[4:])
            for r in raw.get("banks", [])}
    evict = {tuple(r[:4]): r[4] for r in raw.get("evict", [])}
    gates = keyed(schema["gate"], raw["gate"])
    streams = [keyed(schema["stream"], s) for s in raw["stream"]]
    npus = [keyed(schema["npu"], n) for n in raw["npu"]]
    return dict(tick=raw["tick"], edge=raw["edge"], gate=gates, after=raw["after"],
                hard="banks" in raw, memory_header=raw["memory"][:4], source=source,
                bank=bank, evict=evict, cpu=[keyed(CORE, c) for c in raw["cpu"]],
                npu=npus, stream=streams)


def transport(source, is_npu):
    if is_npu:
        return (source["new"], source["rd_accepted"] + source["wr_accepted"],
                source["rd_returned"] + source["wr_returned"], source["rejected"],
                source["retries"], source["inflight"], source["retained"])
    assert all(source[k] % 64 == 0 for k in ("accepted_bytes", "response_bytes",
                                            "inflight_bytes", "retained_bytes"))
    return (source["new"], source["accepted_bytes"]//64, source["response_bytes"]//64,
            source["rejected"], source["retries"], source["inflight_bytes"]//64,
            source["retained_bytes"]//64)


def device_state(row):
    return [transport(s, i < 2) for i, s in enumerate((*row["npu"], *row["stream"]))]


def verify_interval(a, b):
    ga, gb = a["gate"], b["gate"]
    d = diff(ga, gb, ("slots", "grants", "natural_idle", "gate_idle", "candidate0", "candidate1",
                     "candidate_isp", "candidate_display", "blocked0", "blocked1", "borrowed0",
                     "borrowed1", "grant0", "grant1", "grant_isp", "grant_display"))
    assert all(v >= 0 for v in d.values()), d
    assert d["slots"] == d["grants"] + d["natural_idle"] + d["gate_idle"], d
    assert d["slots"] == d["natural_idle"] + sum(d[k] for k in d if k.startswith("candidate")), d
    assert d["blocked0"]+d["blocked1"] == d["borrowed0"]+d["borrowed1"]+d["gate_idle"], d
    assert d["grant0"] == d["candidate0"] - d["blocked0"] + d["borrowed0"], d
    assert d["grant1"] == d["candidate1"] - d["blocked1"] + d["borrowed1"], d
    assert d["grant_isp"] == d["candidate_isp"] and d["grant_display"] == d["candidate_display"], d
    mask, borrow = a["after"]
    if not mask:
        assert not d["gate_idle"] and not d["blocked0"] and not d["blocked1"], d
    for i in range(2):
        if mask & (1 << i):
            assert d[f"grant{i}"] == 0 and d[f"borrowed{i}"] == 0, d
    if not borrow:
        assert d["borrowed0"] == d["borrowed1"] == 0, d
    requests = []
    for f, g in zip(device_state(a), device_state(b), strict=True):
        new, accepted, returned, rejected, retries, inflight, retained = [y-x for x,y in zip(f,g)]
        assert min(new, accepted, returned, rejected, retries) >= 0, (f,g)
        assert new == accepted + retained and accepted - returned == inflight
        assert rejected - retries == retained
        requests.append(new)
    assert requests == [d[key] for key in ("grant0","grant1","grant_isp","grant_display")], d
    assert sum(requests) == d["grants"], d
    if ga["next_slot"] and ga["period"] == gb["period"] and a["after"][0] == ga["mask"]:
        due = ga["next_slot"]
        if due > a["tick"] and due <= b["tick"]:
            assert ga["period"] > 0
    for z in (a,b):
        for direction in range(2):
            pending = sum(row["pending"] for (_, j), row in z["source"].items() if direction == j)
            assert pending == z["memory_header"][direction + 1]
    for key, row in b["source"].items():
        before = a["source"][key]
        delta = diff(before, row, ("pending", "ingress", "merged_or_forwarded", "scheduled"))
        assert delta["ingress"] - delta["merged_or_forwarded"] - delta["scheduled"] == delta["pending"], (key,delta)
    return d


def core_native(stats, index):
    prefix = f"system.cpu{index}."
    return [stats.get(prefix+k, 0) for k in ("commitStats0.numInsts", "numCycles",
                 f"dcache.ReadReq.misses::cpu{index}.data", f"dcache.ReadReq.missLatency::cpu{index}.data")]


def before_after_banks(a, b, native_a, native_b, case, boundary):
    banks = []
    groups = defaultdict(lambda: defaultdict(int))
    for (requestor, direction, rank, bank), counters in b["bank"].items():
        prior = a["bank"].get((requestor,direction,rank,bank), {})
        values = diff(prior,counters,BANK_FIELDS)
        assert all(value >= 0 for value in values.values()), values
        if not values["scheduled"]:
            continue
        assert values["scheduled"] == sum(values[k] for k in ("hit","no_open","different_open"))
        assert values["entry_to_selection"] <= values["entry_to_column"] <= values["entry_to_data_end"]
        for k, val in values.items():
            groups[direction][k] += val
        banks.append(dict(case=case, slice=boundary, requestor=requestor, direction=direction,
                          rank=rank, bank=bank, **values))
    sources = []
    for (requestor, direction), counters in b["source"].items():
        previous = a["source"][requestor,direction]
        values = diff(previous, counters, MEM_FIELDS[3:])
        assert all(x>=0 for x in values.values()), values
        new = dict(case=case,slice=boundary,requestor=requestor,direction=direction,
                   pending_start=previous["pending"],pending_end=counters["pending"],
                   column_at_end=counters["column_max"],data_end=counters["data_end_max"],**values)
        sources.append(new)
        keys = {n.removeprefix(MEMCTRL):x for n,x in native_b.items() if n.startswith(MEMCTRL)}
        prev_keys = {n.removeprefix(MEMCTRL):x for n,x in native_a.items() if n.startswith(MEMCTRL)}
        stem = "Write" if direction else "Read"
        vector = [f"requestor{stem}{stat}::{requestor}" for stat in ("Accesses","Bytes","TotalLat")]
        delta = diff(prev_keys, keys, vector)
        assert values["ingress"] == delta[vector[0]], (case,boundary,new,delta)
        assert values["useful_bytes"] == delta[vector[1]], (case,boundary,new,delta)
        actual_bank = [r for r in banks if r["requestor"]==requestor and r["direction"]==direction]
        assert sum(r["scheduled"] for r in actual_bank) == values["scheduled"]
        assert sum(r["entry_to_data_end"] for r in actual_bank) == delta[vector[2]]
    for d, (dirn, noun) in enumerate((("read","Read"),("write","Written"))):
        columns = [DRAM+dirn+"Bursts", DRAM+dirn+"RowHits", DRAM+"dramBytes"+noun,
                   MEMCTRL+dirn+"Bursts", MEMCTRL+FWD_WR[d], MEMCTRL+"num"+("Wr" if d else "Rd")+"Retry"]
        change = diff(native_a,native_b,columns)
        subset = [r for r in sources if r["direction"]==d]
        get = lambda k: sum(r[k] for r in subset)
        want = [groups[d]["scheduled"],groups[d]["hit"],get("burst_bytes"),get("ingress"),
                get("merged_or_forwarded"),get("rejected")]
        assert list(change.values()) == want, (case,boundary,dirn,change,want)
        if d==0:
            for key, tail in (("entry_to_column","totQLat"),("entry_to_data_end","totMemAccLat")):
                kk = DRAM + tail
                assert groups[d][key] == native_b.get(kk,0)-native_a.get(kk,0), (case,boundary,key)
    evictions = [dict(case=case,slice=boundary,opener=key[0],issuer=key[1],rank=key[2],bank=key[3],
                      count=count-a["evict"].get(key,0))
                 for key,count in b["evict"].items() if count!=a["evict"].get(key,0)]
    assert sum(row["count"] for row in evictions) == sum(row["different_open"] for row in banks)
    for direction, stem in ((0,"Rd"),(1,"Wr")):
        vectors = defaultdict(int)
        for row in banks:
            if row["direction"] == direction:
                vectors[8*row["rank"]+row["bank"]] += row["scheduled"]
        for bank_id in range(16):
            key = DRAM+f"perBank{stem}Bursts::{bank_id}"
            assert vectors[bank_id] == native_b.get(key,0)-native_a.get(key,0), (case,boundary,key)
    return sources, banks, evictions


def endpoint_outputs(log):
    outputs = defaultdict(dict)
    for device, tick, slot, value in re.findall(
            r"DMA_SLOT system\.npu([01]) tick=(\d+) slot=(\d+) (?:tile=free|tile=\d+ ready=\d+ ready_tick=\d+ issued=(\d+) responded=\d+)", log):
        outputs[int(tick),int(device)][int(slot)] = int(value or 0)
    return outputs


def result_rows(case, run, snapshots, native, meta, log):
    a,b = snapshots[0], snapshots[-1]
    d = diff(a["gate"],b["gate"],("slots","grants","natural_idle","gate_idle","blocked0","blocked1","borrowed0","borrowed1"))
    result = dict(case=case.name, kind=case.kind, mode=case.mode, window_us=case.window_us,
                  path=run.relative_to(BATCH).as_posix(), fine_snapshots=len(snapshots), **d)
    final = native[case.window_us*US]
    endpoints = endpoint_outputs(log)
    for i,(old,new) in enumerate(zip(a["npu"],b["npu"],strict=True)):
        tile = new["complete_lifetime"] - old["complete_lifetime"]
        assert final.get(f"system.npu{i}.completedTiles",0) == tile
        output_w0 = sum(endpoints[a["tick"],i].values())
        output_w1 = sum(endpoints[b["tick"],i].values())
        native_output = final.get(f"system.npu{i}.selectedWrites",0)
        assert native_output == 16*tile + output_w1-output_w0, (case.name,i,native_output,tile,output_w0,output_w1)
        requests = new["new"] - old["new"]
        read_issued = requests-native_output
        input_partial_d = read_issued - 4*(new["next_fetch"]-old["next_fetch"])
        assert -3 <= input_partial_d <= 3, (case.name,i,input_partial_d)
        result.update({f"npu{i}_tiles":tile,f"npu{i}_requests":requests,
                       f"npu{i}_max_gap_ps":final.get(f"system.npu{i}.longestNoProgress",0),
                       f"npu{i}_unfinished_delta":requests-20*tile,
                       f"npu{i}_input_partial_delta":input_partial_d,
                       f"npu{i}_output_issued_delta":output_w1-output_w0})
    for name, i, field in (("isp",0,"overflow"),("display",1,"underflow")):
        old,new = a["stream"][i],b["stream"][i]
        result.update({f"{name}_loss":new[field]-old[field],f"{name}_due":new["raster"]-old["raster"],
                       f"{name}_delivered":new["delivered"]-old["delivered"],
                       f"{name}_requests":new["new"]-old["new"]})
    result.update({f"cpu{i}_{k}":b["cpu"][i][k]-a["cpu"][i][k]
                   for i in range(4) for k in CORE})
    result.update(same_cpu_clock=1, intervals_checked=len(snapshots)-1,
                  native_memory_segments=case.window_us//100, grant_retry_inflight=1,
                  mem_queue_continuity=1, tile_boundary=1)
    return result


def mem_total(points, field):
    return sum(row[field] for row in points["source"].values())


def exact_ratio_preserved(i,c,bi,bc):
    return 10*i*bc >= 9*bi*c


def mark_checks(case, run, meta, snapshots):
    ref = historical(case)
    ref_meta = json.loads((ref/"run.json").read_text())
    for field in ("workbegin_ticks","binaries","clock_period_ticks","dma_launch_tick","roi_start",
                  "npu_count","cpu_count","stream_types"):
        assert meta[field] == ref_meta[field], (case.name,field,meta[field],ref_meta[field])
    assert meta["roi_start"] == 25_000 * US
    assert meta["roi_end"] - meta["roi_start"] == case.window_us * US
    actual = []
    with (run/"switches.tsv").open() as f:
        for r in csv.DictReader(f, delimiter="\t"):
            target = int(r["target_tick"])
            tick = int(r["actual_tick"])
            index = int(r["phase_index"])
            cpu = int(r["cpu"])
            assert cpu in (1,3) and r["state"] == ("stream" if index%2 else "compute")
            assert target == meta["roi_start"] + index * meta["dynamic_phase_us"]*US
            assert 0 <= tick-target == int(r["error_ps"]) and tick<=meta["roi_end"]
            actual.append((cpu,index,tick-target))
    for cpu in (1,3):
        assert [index for c,index,_ in actual if c==cpu] == list(range(
            (case.window_us+meta["dynamic_phase_us"]-1)//meta["dynamic_phase_us"]))
    before, last = snapshots[0],snapshots[-1]
    assert before["tick"] == meta["roi_start"] and last["tick"] == meta["roi_end"]
    edges = [s for s in snapshots if s["edge"]]
    assert all((x["edge"],y["edge"])==("pause","resume") and y["tick"]-x["tick"]==200*US
               for x,y in zip(edges[::2],edges[1::2],strict=True))
    if case.kind == "pulse":
        assert len(edges)==20 and [((s["tick"]-before["tick"])//US) for s in edges[::2]] == list(range(500,10000,1000))
    elif case.kind == "baseline":
        assert len(edges)==20
    elif case.kind == "smoke":
        assert len(edges)==2
    else:
        assert not edges and all(s["after"]==[0,0] for s in snapshots)
    hardware = config(run/"config.ini")
    expected = config(ref/"config.ini")
    for section in (*SCOPE, *(f"system.cpu{i}.{sub}" for i in range(4)
                              for sub in ("dcache","icache","workload"))):
        actual_config, prior_config = dict(hardware[section]),dict(expected[section])
        if section.endswith(".workload"):
            # The private process sandbox changes cwd. All program and input argv are absolute.
            assert Path(actual_config.pop("cwd")).is_absolute() and Path(prior_config.pop("cwd")).is_absolute()
        assert actual_config == prior_config, (case.name,section)
    return dict(case=case.name, start=meta["roi_start"], end=meta["roi_end"],
                first_slot=before["gate"]["next_slot"], owner_phase_us=meta["dynamic_phase_us"],
                changes=len(edges), actual_marks=len(actual), max_mark_error_ps=max((x[2] for x in actual),default=0),
                original_config_match=1, absolute_edges_verified=1, phase_markers_verified=1)


def audit_one(case, allow_missing=False):
    run = official(case)
    if run is None and allow_missing:
        return None
    assert run is not None, case.name
    audit_file = run/"audit.json"
    meta = json.loads((run/"run.json").read_text())
    assert meta["cause"] == "simulate() limit reached"
    with open_raw(run,"simulation.log") as f:
        log = f.read()
    schema = json.loads((run/"probe_schema.json").read_text())
    with open_raw(run,"probe.jsonl") as f:
        snapshots = [unpack(json.loads(line),schema) for line in f]
    assert len(snapshots)==meta["probe_rows"]
    assert all(s["tick"]==s["memory_header"][0] for s in snapshots)
    phases = mark_checks(case, run, meta, snapshots)
    regions = DMA_REGION.findall(log)
    assert len(regions)==4, (case.name,regions)
    regions.sort(key=lambda x:int(x[0]))
    ranges=[]
    last=0
    for begin,length,name,rid in regions:
        begin,length,rid=int(begin),int(length),int(rid)
        assert begin>=last and begin%4096==0 and length%4096==0
        last=begin+length
        matched=schema["requestors"][rid]
        assert name.removeprefix("system.")==matched, (name,matched)
        ranges.append(dict(case=case.name,base=begin,length=length,requestor=matched,id=rid))
    orig_points, keys = original_point_keys(case)
    native = parse_stats(run,keys)
    assert set(native) == set(range(STEP, case.window_us*US+1, STEP)), (case.name,len(native),list(native)[:4])
    cut_rows = [s for s in snapshots if s["hard"]]
    assert len(cut_rows)==case.window_us//100+1
    samples, sources, allbanks, evictions, l1d = [],[],[],[],[]
    for a,b in zip(snapshots,snapshots[1:]):
        assert a["tick"] < b["tick"]
        d = verify_interval(a,b)
        due = a["gate"]["next_slot"]
        period = b["gate"]["period"]*1000
        expected = 0 if not due or due > b["tick"] else 1 + (b["tick"]-due)//period
        assert d["slots"]==expected, (case.name,a["tick"],b["tick"],d,expected)
        if due:
            assert b["gate"]["next_slot"]==due+expected*period, (case.name,due,expected)
    regress=[]
    feedback_high_streak=0
    for ordinal,(a,b,original) in enumerate(zip(cut_rows,cut_rows[1:],orig_points),1):
        native_a = native.get((ordinal-1)*STEP,{})
        native_b = native[ordinal*STEP]
        assert b["tick"] == meta["roi_start"] + ordinal*STEP
        assert len(native_b)>35, (run, ordinal,len(native_b))
        for i,cpu in enumerate(b["cpu"]):
            assert [cpu[k] for k in ("inst","cycles","native_misses","native_miss_ticks")] == core_native(native_b,i), (case.name,ordinal,i,cpu,core_native(native_b,i))
            assert cpu["target_ticks"] == cpu["native_miss_ticks"], (case.name,ordinal,i,cpu)
            delta = diff(a["cpu"][i],cpu,CORE)
            assert all(v>=0 for v in delta.values()) and delta["inst"]>0 and delta["cycles"]==100000
            assert delta["cross_targets"]<=delta["targets"] and delta["cross_ticks"]<=delta["target_ticks"]
            l1d.append(dict(case=case.name,slice=ordinal,cpu=i,**delta))
        if case.kind=="matched":
            feedback_high_streak = independently_recompute_matched(
                case,b,a,meta,ordinal,feedback_high_streak)
        elif meta["feedback"]:
            feedback = meta["feedback"][ordinal-1]
            ratios = [(b["cpu"][i]["native_miss_ticks"]-a["cpu"][i]["native_miss_ticks"]) /
                      (b["cpu"][i]["native_misses"]-a["cpu"][i]["native_misses"]) /
                      meta["calibration_wait_ps"][i]
                      if b["cpu"][i]["native_misses"] != a["cpu"][i]["native_misses"] else None
                      for i in range(4)]
            max_wait = max((r for r in ratios if r is not None), default=None)
            feedback_high_streak = feedback_high_streak+1 if max_wait is not None and max_wait>1.12 else 0
            period = b["gate"]["period"]
            after = (min(period+4,68) if feedback_high_streak>=2 else
                     max(period-4,8) if max_wait is not None and max_wait<1.05 else period)
            assert feedback == dict(tick=b["tick"],period_cycles=period,core_wait_ratios=ratios,
                                    next_period_cycles=after), (case.name,ordinal,feedback,ratios,after)
            if ordinal < len(meta["feedback"]):
                assert meta["feedback"][ordinal]["period_cycles"] == after
        sf,bf,ef = before_after_banks(a,b,native_a,native_b,case.name,ordinal)
        sources.extend(sf)
        allbanks.extend(bf)
        evictions.extend(ef)
        for i in range(2):
            npu,stream = b["npu"][i],b["stream"][i]
            old_npu,old_stream = cut_rows[0]["npu"][i],cut_rows[0]["stream"][i]
            for sfld,nfld in (("new","newRequests"),("rejected","rejected"),("retries","retries"),
                              ("rd_accepted","readRequests"),("wr_accepted","writeRequests"),
                              ("rd_returned","readResponses"),("wr_returned","writeResponses"),
                              ("complete_lifetime","completedTiles")):
                assert npu[sfld]-old_npu[sfld] == native_b.get(f"system.npu{i}.{nfld}",0), (case.name,ordinal,i,sfld)
            for sfld,nfld in (("new","newRequests"),("rejected","rejected"),("retries","retries"),
                              ("accepted_bytes","issuedBytes"),("response_bytes","responseBytes"),
                              ("raster","rasterLines"),("delivered","deliveredLines"),
                              ("overflow","overflowLines"),("underflow","underflowLines")):
                assert stream[sfld]-old_stream[sfld] == native_b.get(f"system.stream{i}.{nfld}",0), (case.name,ordinal,i,sfld)
            if stream["epoch"]:
                due_count=lambda s: max(0,(s["tick"]-stream["epoch"])*81000//10**12)
                assert stream["raster"]-a["stream"][i]["raster"] == due_count(b)-due_count(a), (case.name,ordinal,i)
            else:
                assert not stream["raster"]
        for key in ("slots","grants"):
            assert b["gate"][key] == native_b.get(f"system.dma_budget.{key}",0)
        sampled = dict(case=case.name,slice=ordinal,begin=a["tick"],end=b["tick"])
        for i in range(4):
            sampled.update({f"cpu{i}_{k}":v for k,v in diff(a["cpu"][i],b["cpu"][i],CORE).items()})
        sampled.update(slots=b["gate"]["slots"]-a["gate"]["slots"],
                       grants=b["gate"]["grants"]-a["gate"]["grants"],
                       **{f"npu{i}_tiles":b["npu"][i]["complete_lifetime"]-a["npu"][i]["complete_lifetime"]
                          for i in range(2)})
        samples.append(sampled)
        if case.kind in ("regression","calibration"):
            differences = [key for key in keys if int(original[key] or 0)!=native_b.get(key,0)]
            assert not differences, (case.name,ordinal,[(key,original[key],native_b.get(key,0)) for key in differences[:8]])
            regress.append(ordinal)
    if case.kind == "regression":
        orig = json.loads((historical(case)/"run.json").read_text())
        assert meta["feedback"] == orig["feedback"]
        assert meta["stream_start"] == orig["stream_start"] and meta["stream_end"] == orig["stream_end"]
        assert (run/"switches.tsv").read_bytes() == (historical(case)/"switches.tsv").read_bytes()
        if case.name=="m-p100-old-c2":
            row = next(r for r in l1d if r["slice"]==151 and r["cpu"]==3)
            assert (row["native_misses"],row["native_miss_ticks"]) == (2,1_684_000), row
    result = result_rows(case,run,snapshots,native,meta,log)
    result.update(reference=case.reference, native_keys_compared=len(keys), original_slices_matched=len(regress))
    table(run/"probe_coarse.csv",samples)
    table(run/"probe_requestor_coarse.csv",sources)
    table(run/"probe_bank_coarse.csv",allbanks,
          ("case","slice","requestor","direction","rank","bank",*BANK_FIELDS))
    table(run/"probe_evictions_coarse.csv",evictions,("case","slice","opener","issuer","rank","bank","count"))
    table(run/"probe_l1d_coarse.csv",l1d)
    table(run/"dma_layout.csv",ranges)
    audit_file.write_text(json.dumps(dict(result=result,phase=phases),indent=2)+"\n")
    print(f"{case.name}: {len(samples)} coarse / {len(snapshots)} checkpoints, native match {len(regress)}",flush=True)
    return result,phases


def audit_dispatch(args):
    return audit_one(*args)


def get_snapshots(run):
    schema = json.loads((run/"probe_schema.json").read_text())
    with open_raw(run,"probe.jsonl") as file:
        return [unpack(json.loads(line),schema) for line in file]


def independently_recompute_matched(case,b,a,meta,ordinal,streak):
    """Compute from the raw passive counters, independent of the live controller."""
    reading=meta["feedback"][ordinal-1]
    tuples=[diff(a["cpu"][i],b["cpu"][i],CORE) for i in range(4)]
    calibration=json.loads((BATCH/"target_calibration.json").read_text())["cores"]
    assert meta["matched_calibration"]==calibration and meta["feedback_signal"]=="matched_target"
    means=[c["wait"]/c["targets"] for c in calibration]
    assert meta["calibration_wait_ps"]==means
    ratios=[(c["target_ticks"]/c["targets"])/means[i] if c["targets"] else None
            for i,c in enumerate(tuples)]
    assert all(c["targets"] or c["target_ticks"]==0 for c in tuples)
    maximum=max((r for r in ratios if r is not None),default=None)
    dominant=ratios.index(maximum) if maximum is not None else None
    high=maximum is not None and maximum>1.12
    streak=streak+1 if high else 0
    threshold={"c2":None,"c3p8":5.349676061813812,"c3ref":1.30}[case.mode]
    assert meta["severe_threshold"]==threshold
    fast=threshold is not None and maximum is not None and maximum>threshold
    period=b["gate"]["period"]
    if fast:
        step,decision=8,"severe"
    elif streak>=2:
        step,decision=4,"confirmed"
    elif maximum is None:
        step,decision=0,"missing"
    elif maximum<1.05:
        step,decision=-4,"recover"
    else:
        step,decision=0,"unconfirmed" if high else "hold"
    after=max(8,min(68,period+step))
    apply=ordinal<len(meta["feedback"])
    assert reading==dict(tick=b["tick"],period_cycles=period,core_wait_ratios=ratios,
                         next_period_cycles=after,targets=[c["targets"] for c in tuples],
                         wait_ticks=[c["target_ticks"] for c in tuples],
                         max_wait=maximum,dominant=dominant,streak=streak,fast=fast,
                         decision=decision,requested_step=step,clipped=after!=period+step,
                         applied_delta=after-period if apply else 0,applied=apply,
                         first_pending_slot=b["gate"]["next_slot"]), (case.name,ordinal,reading,tuples)
    if apply:
        assert meta["feedback"][ordinal]["period_cycles"]==after
    assert len(meta["feedback"])==400
    return streak
