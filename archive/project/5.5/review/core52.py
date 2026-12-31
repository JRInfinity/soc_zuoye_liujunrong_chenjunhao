#!/usr/bin/env python3
"""Read-only validation of 5.1/5.2 gem5 attempts. Python 3.10, standard library."""

import argparse
from collections import Counter
from configparser import ConfigParser
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex


US = 1_000_000
STEP = 100 * US
EPOCH = 25_000 * US
END = EPOCH + 400 * STEP
MEM = "system.mem_ctrl."
DRAM = MEM + "dram."
CPU = ("inst", "cycles", "targets", "target_ticks", "cross_targets", "cross_ticks",
       "native_misses", "native_miss_ticks")
GATE = ("slots", "grants", "natural_idle", "gate_idle", "candidate0", "candidate1",
        "candidate_isp", "candidate_display", "blocked0", "blocked1", "borrowed0", "borrowed1",
        "grant0", "grant1", "grant_isp", "grant_display")
DEVICES = ("npu0", "npu1", "stream0", "stream1")
NPU_NATIVE = {"new": "newRequests", "rejected": "rejected", "retries": "retries",
              "rd_accepted": "readRequests", "wr_accepted": "writeRequests",
              "rd_returned": "readResponses", "wr_returned": "writeResponses",
              "complete_lifetime": "completedTiles"}
STREAM_NATIVE = {"new": "newRequests", "rejected": "rejected", "retries": "retries",
                 "raster": "rasterLines", "delivered": "deliveredLines", "accepted_bytes": "issuedBytes",
                 "response_bytes": "responseBytes", "overflow": "overflowLines", "underflow": "underflowLines"}
POINTER_O = "869849966c3b8989e139f75c972f1cc9d9fa660119f6b516331c912dd57e9367"
POINTER_SH = "80d62e1a1ce7ac14adf0b77d10340c31383651496d251d3835246634c6d11f67"


def check(ok, *evidence):
    if not ok:
        raise ValueError(repr(evidence))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def raw_file(folder, name):
    candidate = folder / name
    return candidate if candidate.is_file() else folder / (name + ".gz")


def raw(folder, name):
    path = raw_file(folder, name)
    return gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb")


def hash_stream(source):
    digest = sha256()
    count = 0
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        count += len(chunk)
    return count, digest.hexdigest()


def hash_file(path):
    with path.open("rb") as source:
        return hash_stream(source)


def fields(keys, values):
    return dict(zip(keys, values, strict=True))


def dvalue(a, b, key):
    return b.get(key, 0) - a.get(key, 0)


def stats(folder, schema, end=END):
    cpu = {f"system.cpu{i}.{k}" for i in range(4) for k in
           ("commitStats0.numInsts", "numCycles", f"dcache.ReadReq.misses::cpu{i}.data",
            f"dcache.ReadReq.missLatency::cpu{i}.data")}
    expected = {"simTicks", "system.dma_budget.slots", "system.dma_budget.grants", *cpu}
    for dev, props in zip(DEVICES, (NPU_NATIVE, NPU_NATIVE, STREAM_NATIVE, STREAM_NATIVE)):
        expected.update(f"system.{dev}.{key}" for key in props.values())
    expected.update(f"system.npu{i}.{key}" for i in range(2) for key in ("selectedWrites", "longestNoProgress"))
    for kind, access, endpoint in (("read", "Read", "Read"), ("write", "Write", "Written")):
        expected.update(MEM + f"requestor{access}{counter}::{name}"
                        for counter in ("Accesses", "Bytes", "TotalLat") for name in schema["requestors"])
        expected.update((DRAM + kind + "Bursts", DRAM + kind + "RowHits", DRAM + "dramBytes" + endpoint,
                         MEM + kind + "Bursts"))
    expected.update((MEM+"numRdRetry", MEM+"numWrRetry", MEM+"servicedByWrQ", MEM+"mergedWrBursts",
                     DRAM+"totQLat", DRAM+"totMemAccLat"))
    expected.update(DRAM+f"perBank{rw}Bursts::{idx}" for idx in range(16) for rw in ("Rd", "Wr"))
    encoded = {k.encode() for k in expected}
    with raw(folder, "stats.txt") as source:
        # Hash the entire uncompressed file, in the same pass as native extraction.
        digest = sha256()
        count = 0
        snapshots = {}
        current = {}
        for line in source:
            digest.update(line)
            count += len(line)
            if line.startswith(b"---------- Begin"):
                current = {}
            elif line.startswith(b"---------- End") and "simTicks" in current:
                tick = current["simTicks"]
                if tick in snapshots:
                    check(tick == end-EPOCH and current == snapshots[tick], folder, "duplicate snapshot", tick)
                snapshots[tick] = current
            else:
                key = line.split(None, 1)
                if len(key) > 1 and key[0] in encoded:
                    value = key[1].split(None, 1)[0]
                    # gem5 formats tick counters as integers. Do not cast approximate gauges.
                    check(value.isdigit(), folder, key, value)
                    current[key[0].decode()] = int(value)
    check(list(snapshots) == list(range(STEP, end-EPOCH+1, STEP)), folder, "stats boundary ticks")
    return snapshots, (count, digest.hexdigest())


def point(raw_point, schema):
    gate = fields(schema["gate"], raw_point["gate"])
    out = {"tick": raw_point["tick"], "gate": gate, "after": raw_point["after"],
           "after_period": raw_point.get("after_period", gate["period"])}
    if raw_point.get("cpu") is not None:
        out["cpu"] = [fields(CPU, v) for v in raw_point["cpu"]]
    if "banks" not in raw_point:
        return out
    memory = raw_point["memory"]
    width = len(schema["memory"])
    names = schema["requestors"]
    check(len(memory) == 4 + len(names)*2*width, out["tick"], "memory schema")
    out.update(header=fields(schema["memory_header"], memory[:4]),
               npu=[fields(schema["npu"], n) for n in raw_point["npu"]],
               stream=[fields(schema["stream"], n) for n in raw_point["stream"]],
               source={(name, rw): fields(schema["memory"], memory[4+(2*i+rw)*width:4+(2*i+rw+1)*width])
                       for i, name in enumerate(names) for rw in (0, 1)},
               banks={(names[rec[0]], *rec[1:4]): fields(schema["bank"][4:], rec[4:]) for rec in raw_point["banks"]},
               evict=Counter({tuple(rec[:4]): rec[4] for rec in raw_point["evict"]}))
    if "request_state" in raw_point:
        out["request_state"] = raw_point["request_state"]
    check(out["tick"] == gate["tick"] == out["header"]["tick"], out["tick"], "snapshot skew")
    return out


def probes(folder, schema, end=END):
    digest = sha256()
    count = 0
    coarse, fine = {}, {}
    with raw(folder, "probe.jsonl") as source:
        for line in source:
            digest.update(line)
            count += len(line)
            current = point(json.loads(line), schema)
            tick = current["tick"]
            check(tick not in fine, folder, "duplicate probe tick", tick)
            fine[tick] = {key: current[key] for key in ("tick", "gate", "after", "after_period")}
            if "banks" in current:
                coarse[tick] = current
    edge_file = raw_file(folder, "edges.jsonl")
    if edge_file.is_file():
        with raw(folder, "edges.jsonl") as source:
            for line in source:
                edge = json.loads(line)
                if isinstance(edge, dict):
                    if not {"tick", "gate", "after"} <= edge.keys():
                        continue
                    edge = point(edge, schema)
                    edge = {key: edge[key] for key in ("tick", "gate", "after", "after_period")}
                else:
                    rel, gate, mask, *rest = edge
                    gate = fields(schema["gate"], gate)
                    next_period = rest[2] if len(rest)>2 else gate["period"]
                    edge = dict(tick=EPOCH+rel*US, gate=gate, after=[mask, 0], after_period=next_period)
                tick = edge["tick"]
                if tick in fine:
                    check(edge == fine[tick], folder, "edge/hard mismatch", tick)
                fine[tick] = edge
    check(list(coarse) == list(range(EPOCH, end+1, STEP)), folder, "hard boundary ticks")
    return list(coarse.values()), [fine[t] for t in sorted(fine)], (count, digest.hexdigest())


def gate_interval(a, b):
    ga, gb = a["gate"], b["gate"]
    return {k: dvalue(ga, gb, k) for k in GATE}


def gate_audit(fine, bypass, period, schedule, width):
    if schedule == "force":
        changes = {0:(28,0), 5000:(40,0), 10000:(28,0), 15000:(28,1), 20000:(28,2), 25000:(28,0)}
    elif schedule in ("one0", "one1", "alt"):
        changes = {t+delta:(40, 0 if delta else 1 << (n%2 if schedule == "alt" else int(schedule[-1])))
                   for n, t in enumerate(range(0,40000,20)) for delta in (0,width)}
    else:
        changes = {0:(period,0)}
    coverage = {(r["tick"]-EPOCH)//US for r in fine}
    check(set(changes) <= coverage, "missing declared action snapshots", sorted(set(changes)-coverage)[:10])
    expected_first = 0 if bypass else EPOCH + (period-50_000%period)*1000
    check(fine[0]["gate"]["next_slot"]==expected_first,"prewarm carryover",schedule,period,
          fine[0]["gate"]["next_slot"],expected_first)
    total = Counter()
    actions = []
    state = (period,0)
    for a, b in zip(fine, fine[1:]):
        start, end = a["tick"], b["tick"]
        check(start < end and start%US == end%US == 0, "action tick is outside expected lattice", start,end)
        old = state
        state = changes.get((start-EPOCH)//US, state)
        p, mask = state
        check((a["gate"]["period"], a["gate"]["mask"]) == old, "unexpected pre action", start, old,
              (a["gate"]["period"], a["gate"]["mask"]))
        check((a["after_period"], a["after"][0]) == state and not a["after"][1],
              "unexpected post action", start, state, a["after_period"], a["after"])
        first = a["gate"]["next_slot"]
        check((first == 0) == bypass and (bypass or first > start), "queued opportunity at past tick", start,first)
        slots = 0 if not first or first>end else 1+(end-first)//(p*1000)
        check(b["gate"]["next_slot"] == (first+slots*p*1000 if first else 0), "next slot changed", start, end)
        d = gate_interval(a,b)
        check(min(d.values())>=0 and d["slots"] == slots, "opportunity delta", start,end,d,slots)
        check(d["slots"] == d["grants"] + d["natural_idle"] + d["gate_idle"] and
              d["slots"] == d["natural_idle"] + sum(d[k] for k in d if k.startswith("candidate")),
              "opportunity and candidate conservation", start,end,d)
        check(d["gate_idle"] == d["blocked0"]+d["blocked1"] and not (d["borrowed0"] or d["borrowed1"]),
              "masked opportunity consumed or borrowed", start,end,d)
        for i in range(2):
            check(d[f"grant{i}"] == d[f"candidate{i}"]-d[f"blocked{i}"] and
                  (d[f"grant{i}"] == 0 if mask & (1<<i) else d[f"blocked{i}"] == 0),
                  "masked source accounting", start,end,i,mask,d)
        for dev in ("isp", "display"):
            check(d[f"grant_{dev}"] == d[f"candidate_{dev}"], "video was gated", start,dev,d)
        total.update(d)
        if state != old:
            actions.append(dict(tick=start, initial_period=old[0], period=p, initial_mask=old[1], mask=mask,
                                next_slot=first, first_new_interval_end=first+p*1000 if first else 0))
    check((fine[-1]["gate"]["period"],fine[-1]["gate"]["mask"]) == state, "last gate state")
    return total, actions


def control_ledger(folder, schema, actions):
    source = raw_file(folder,"switch_control.jsonl")
    if not source.is_file():
        check(not actions,"no runtime control ledger",folder)
        return
    with raw(folder,"switch_control.jsonl") as log:
        saved = [json.loads(line) for line in log]
    check(len(saved)==len(actions),"runtime action ledger length",folder,len(saved),len(actions))
    for (t,pre,post),expected in zip(saved,actions,strict=True):
        a,b=fields(schema["gate"],pre),fields(schema["gate"],post)
        check(EPOCH+t*US==a["tick"]==b["tick"]==expected["tick"] and
              a["next_slot"]==b["next_slot"]==expected["next_slot"] and
              set(k for k in a if a[k]!=b[k]) <= {"period","mask"} and
              (a["period"],b["period"],a["mask"],b["mask"])==
              (expected["initial_period"],expected["period"],expected["initial_mask"],expected["mask"]),
              "runtime action did not preserve event and counters",folder,expected,a,b)


def transfer(data, i):
    if i < 2:
        return (data["new"], data["rd_accepted"]+data["wr_accepted"],
                data["rd_returned"]+data["wr_returned"], data["rejected"], data["retries"],
                data["inflight"], data["retained"])
    byte_keys = ("accepted_bytes", "response_bytes", "inflight_bytes", "retained_bytes")
    check(all(data[k]%64 == 0 for k in byte_keys), "fractional media transfer", data)
    return (data["new"], data["accepted_bytes"]//64, data["response_bytes"]//64,
            data["rejected"], data["retries"], data["inflight_bytes"]//64, data["retained_bytes"]//64)


def transport(a, b, i):
    d = [y-x for x,y in zip(transfer(a,i), transfer(b,i), strict=True)]
    new, accepted, received, rejected, retried, inflight, retained = d
    check(min(d[:5]) >= 0 and new-accepted == retained == rejected-retried and accepted-received == inflight,
          "request/response conservation", DEVICES[i],d)
    return new


def native_cpu(i):
    base = f"system.cpu{i}."
    return tuple(base + k for k in ("commitStats0.numInsts", "numCycles",
                 f"dcache.ReadReq.misses::cpu{i}.data", f"dcache.ReadReq.missLatency::cpu{i}.data"))


def memory_audit(a,b,x,y):
    groups, source_banks, perbank = Counter(), {}, Counter()
    bank_keys = list(b["banks"].values())[0].keys() if b["banks"] else ()
    totals = [Counter(),Counter()]
    for (name,rw,rank,bank), bankend in b["banks"].items():
        key = (name,rw,rank,bank)
        prior = a["banks"].get(key,{})
        d = {k:dvalue(prior,bankend,k) for k in bank_keys}
        check(min(d.values())>=0 and d["scheduled"]==d["hit"]+d["no_open"]+d["different_open"] and
              d["entry_to_selection"]<=d["entry_to_column"]<=d["entry_to_data_end"], "bank counters", key,d)
        totals[rw].update(d)
        source_banks.setdefault((name,rw),Counter()).update(d)
        perbank[rw,rank*8+bank] += d["scheduled"]
    check(set(a["banks"]) <= set(b["banks"]), "missing bank counter", b["tick"])
    check(sum((b["evict"]-a["evict"]).values()) == sum(v["different_open"] for v in totals) and
          not a["evict"]-b["evict"], "open-row eviction count", b["tick"])
    for (name,rw), old in a["source"].items():
        now=b["source"][name,rw]
        d = {k:dvalue(old,now,k) for k in ("pending", "ingress", "merged_or_forwarded", "rejected",
                                          "scheduled", "useful_bytes", "burst_bytes")}
        src = source_banks.get((name,rw), Counter())
        check(min(v for k,v in d.items() if k!="pending")>=0 and
              d["ingress"]-d["merged_or_forwarded"]-d["scheduled"]==d["pending"] and
              d["scheduled"]==src["scheduled"] and d["burst_bytes"]==64*src["scheduled"],
              "per-source DRAM queue and bank conservation", b["tick"],name,rw,d,src)
        check(old["column_max"]<=now["column_max"]<=now["data_end_max"] and
              old["data_end_max"]<=now["data_end_max"],"per-source absolute DRAM tails",b["tick"],name,rw)
        typ = "Write" if rw else "Read"
        vals=[dvalue(x,y,f"{MEM}requestor{typ}{k}::{name}") for k in ("Accesses","Bytes","TotalLat")]
        check(vals == [d["ingress"],d["useful_bytes"],src["entry_to_data_end"]],
              "native requestor mismatch", b["tick"],name,rw,vals,d,src)
        groups.update({(rw,k): v for k,v in d.items()})
    for rw, (typ,by,tail,abbrev) in enumerate((("read","Read","servicedByWrQ","Rd"),
                                               ("write","Written","mergedWrBursts","Wr"))):
        for row in (a,b):
            check(sum(v["pending"] for (_,w),v in row["source"].items() if w==rw)==row["header"][typ+"_queue"],
                  "queue occupancy", row["tick"],typ)
        pairs = [(DRAM+typ+"Bursts",totals[rw]["scheduled"]), (DRAM+typ+"RowHits",totals[rw]["hit"]),
                 (DRAM+"dramBytes"+by,groups[rw,"burst_bytes"]), (MEM+typ+"Bursts",groups[rw,"ingress"]),
                 (MEM+tail,groups[rw,"merged_or_forwarded"]), (MEM+"num"+abbrev+"Retry",groups[rw,"rejected"])]
        pairs += [(DRAM+f"perBank{abbrev}Bursts::{j}",perbank[rw,j]) for j in range(16)]
        if not rw:
            pairs += [(DRAM+"totQLat",totals[0]["entry_to_column"]), (DRAM+"totMemAccLat",totals[0]["entry_to_data_end"])]
        for key,val in pairs:
            check(dvalue(x,y,key)==val, "native DRAM", b["tick"],key,dvalue(x,y,key),val)


def segments(coarse, native, hz, bypass):
    for idx,(a,b) in enumerate(zip(coarse,coarse[1:]),1):
        x,y = native.get((idx-1)*STEP,{}),native[idx*STEP]
        for cpu in range(4):
            end = b["cpu"][cpu]
            want = [end[key] for key in ("inst","cycles","native_misses","native_miss_ticks")]
            raw_counts = [y.get(key,0) for key in native_cpu(cpu)]
            check(raw_counts==want and dvalue(a["cpu"][cpu],end,"cycles")==100_000,
                  "native CPU differs", idx,cpu,want,raw_counts)
            d = {k:dvalue(a["cpu"][cpu],end,k) for k in CPU}
            check(d["inst"]>0 and min(d.values())>=0 and d["cross_targets"]<=d["targets"] and
                  d["cross_ticks"]<=d["target_ticks"] and d["target_ticks"]==d["native_miss_ticks"] and
                  (d["targets"]>0 or d["target_ticks"]==0) and (d["cross_targets"]>0 or d["cross_ticks"]==0),
                  "L1D matched-cohort accounting", idx,cpu,d)
        for i,dev in enumerate(DEVICES):
            row = "npu" if i<2 else "stream"
            j = i%2
            p,q = a[row][j],b[row][j]
            stat_map = NPU_NATIVE if row == "npu" else STREAM_NATIVE
            check(all(dvalue(p,q,key)==dvalue(x,y,f"system.{dev}.{stat}") for key,stat in stat_map.items()),
                  "native device window mismatch", idx,dev)
            selected = transport(p,q,i)
            grant_key = ("grant0","grant1","grant_isp","grant_display")[i]
            check(selected==dvalue(a["gate"],b["gate"],grant_key), "device grants", idx,dev,selected)
            if i<2 and "request_state" in b:
                reconstruct_request_state(a,b,i,idx)
            if i>=2:
                epoch = 0 if bypass else EPOCH-(50*US if i==2 else 0)
                check(p["epoch"]==q["epoch"]==epoch, "media epoch", idx,dev,epoch,p["epoch"],q["epoch"])
                def due(t):
                    return max(0,(t-epoch)*1080*hz//10**12) if epoch else 0
                check(dvalue(p,q,"raster")==due(b["tick"])-due(a["tick"]), "raster deadline count", idx,dev)
        for k in ("slots","grants"):
            check(dvalue(a["gate"],b["gate"],k)==dvalue(x,y,f"system.dma_budget.{k}"), "native gate", idx,k)
        memory_audit(a,b,x,y)


def reconstruct_request_state(a,b,i,idx):
    old,new = a["request_state"][i],b["request_state"][i]
    counted = ("new","rd_accepted","wr_accepted","rd_returned","wr_returned","rejected","retries")
    names = ("inflight","retained","next_compute","next_fetch","complete_lifetime")
    offsets = (8,9,12,13,14)
    # The instrumentation counts across warm-up. probeDmaSnapshot() exposes ROI-reset statistics
    # for request transitions and absolute gauges/lifetime identifiers for the other fields.
    check(all(new[j]-old[j]==dvalue(a["npu"][i],b["npu"][i],k)
              for j,k in enumerate(counted,1)),"independent NPU transition deltas",idx,i)
    for row,values in ((a,old),(b,new)):
        summary=row["npu"][i]
        check(values[0]==row["tick"] and len(values)==50,"request state shape",idx,i,len(values))
        check(all(values[j]==summary[k] for j,k in zip(offsets,names,strict=True)),
              "independent NPU lifetime and transport counters",idx,i,values[:15],summary)
        check(0<=values[8]<=8 and values[9] in (0,1),"NPU outstanding limit",idx,i,values[8:10])
        for j in (20,26,32,38,44):
            tile,issued,received,ready,tick,eligible=values[j:j+6]
            lines=4 if j<38 else 16
            check(0<=received<=issued<=lines and ready in (0,1) and tick<=row["tick"] and eligible<=row["tick"],
                  "invalid NPU buffer endpoint",idx,i,j,values[j:j+6])
            if j>=38:
                check(tile != 2**64-1 or not (issued or received or ready),"free output holds DMA state",idx,i,j)
                check(not issued or ready,"output DMA was selected before block ready",idx,i,j)
    d = lambda j: new[j]-old[j]
    finished = d(14)
    # Every selected line lives in exactly one of the five state buffers or belongs to
    # a retired output/read tile. Residency of W means its initial four reads are a separate term.
    compute_input_retired = d(12) - int(new[17]!=2**64-1) + int(old[17]!=2**64-1)
    return_count=16*finished + d(40)+d(46)
    check(d(5)==return_count,"per-slice returned output credit",idx,i,d(5),return_count)
    read_returned=4*compute_input_retired+d(22)+d(28)+d(34)
    check(d(4)==read_returned,"per-slice returned input/weight credit",idx,i,d(4),read_returned)
    all_selected=16*finished+d(39)+d(45)+4*compute_input_retired+d(21)+d(27)+d(33)
    check(d(1)==all_selected,"per-slice granted weight/input/output credit",idx,i,d(1),all_selected)


def config(folder):
    parser = ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    with (folder/"config.ini").open(encoding="utf-8") as source:
        parser.read_file(source)
    return parser


def match_props(section, **properties):
    for key,value in properties.items():
        check(section[key]==str(value), "config.ini", section.name,key,section[key],value)


def clocks(folder, phase, first3, end=END):
    per_cpu = {1:[],3:[]}
    with (folder/"switches.tsv").open(encoding="utf-8",newline="") as source:
        for row in csv.DictReader(source,delimiter="\t"):
            i,j,t,actual,err = (int(row[key]) for key in ("cpu","phase_index","target_tick","actual_tick","error_ps"))
            check(i in per_cpu and j==len(per_cpu[i]) and actual-t == err >=0 and actual <= end,
                  "switch chronology",folder,row)
            check(row["state"] == ("stream" if j%2 else "compute") and actual%1000 == 0,
                  "switch state and CPU time",folder,row)
            per_cpu[i].append((t,actual))
    for i,values in per_cpu.items():
        first = 50 if i == 1 else first3
        expected = [EPOCH,*range(EPOCH+first*US,end,phase*US)]
        check([t for t,_ in values] == expected and max(a-t for t,a in values)<min(first,phase)*US,
              "switch target lattice",folder,i,len(values),len(expected))
    return per_cpu


def read_launch(folder):
    launch = load(folder/"launch.json")
    command = (folder/"command.txt").read_text(encoding="utf-8")
    argv = launch["argv"]
    check(shlex.split(command)==argv, "actual command/argv mismatch",folder)
    parsed = {}
    for idx,arg in enumerate(argv):
        if not arg.startswith("--"):
            continue
        k,eq,v = arg.partition("=")
        if not eq:
            v = argv[idx+1] if idx+1<len(argv) and not argv[idx+1].startswith("--") else True
        parsed[k.removeprefix("--")] = v   # argparse stores the final occurrence
    return argv, parsed


def hardware(folder, meta, opts, bypass, end=END, pointer0_sha=None, phase_sha=None):
    cfg = config(folder)
    check((meta["roi_start"],meta["roi_end"],meta["dma_launch_tick"],meta["roi_slices"],
           meta["clock_period_ticks"],meta["ticks_per_second"],meta["cpu_count"],meta["npu_count"],meta["memory_channels"])==
           (EPOCH,end,EPOCH-50*US,(end-EPOCH)//STEP,1000,10**12,4,2,1), "run.json platform",folder)
    check(meta["workbegin"]==max(meta["workbegin_ticks"])<EPOCH-50*US and
          len(meta["workbegin_ticks"])==4 and min(meta["workbegin_ticks"])>0 and
          meta["cause"]=="simulate() limit reached", "preflight/workbegin/exit cause",folder)
    check(meta["npu_start_ticks"]==([None,None] if bypass else [EPOCH-50*US]*2) and
          meta["stream_types"]==["isp","display"] and meta["dma_policy"]=="rt" and not meta["feedback"],
          "effective run activation/scheduler",folder)
    for k,v in {"cpu-count":"4", "npu-count":"2", "compute-cycles":"256", "compute-cycles-second":"256",
                "mode":"cpu-only" if bypass else "performance", "streams":"isp,display", "dma-policy":"rt",
                "reserved-pages":"17", "output-ring-tiles":"64", "max-in-flight":"8", "roi-slices":str((end-EPOCH)//STEP),
                "roi-ticks":str(end-EPOCH), "dynamic-epoch-ns":str(EPOCH//1000)}.items():
        check(opts.get(k)==v, "effective argv",folder,k,opts.get(k),v)
    check(not any(opts.get(k) for k in ("feedback-baseline","replay-budget","budget-track")),
          "undeclared feedback/replay",folder)
    match_props(cfg["system"], cache_line_size=64,mem_mode="timing")
    match_props(cfg["system.clk_domain"],clock=1000)
    match_props(cfg["system.l2cache"],size=262144,cpu_side="system.l2bus.mem_side_ports[0]",
                mem_side="system.membus.cpu_side_ports[0]")
    match_props(cfg["system.l2bus"],type="CoherentXBar",mem_side_ports="system.l2cache.cpu_side")
    match_props(cfg["system.membus"],type="CoherentXBar",mem_side_ports="system.mem_ctrl.port")
    match_props(cfg["system.mem_ctrl"],type="MemCtrl",dram="system.mem_ctrl.dram",port="system.membus.mem_side_ports[0]")
    match_props(cfg["system.mem_ctrl.dram"],type="DRAMInterface",addr_mapping="RoRaBaCoCh",range="0:536870912",
                banks_per_rank=8,ranks_per_channel=2,device_rowbuffer_size=1024,devices_per_rank=8,
                burst_length=8,device_bus_width=8,tCK=1250,read_buffer_size=32,write_buffer_size=64)
    match_props(cfg["system.dma_budget"],real_time="true",dynamic="false",borrow="false", npu_round_robin="false",
                period_cycles=int(opts["budget-period"]),clients="system.npu0 system.npu1",streams="system.stream0 system.stream1")
    check(meta["budget_period"]==int(opts["budget-period"]), "startup period mismatch", folder)
    check(len(meta["binaries"])==4 and meta["binaries"][1]==meta["binaries"][3],"effective workload",folder)
    firmware = {}
    for i,elf in enumerate(meta["binaries"]):
        prefix=f"system.cpu{i}"
        match_props(cfg[prefix],type="BaseO3CPU",clk_domain="system.clk_domain")
        match_props(cfg[prefix+".isa"],type="RiscvISA")
        for j,(kind,size) in enumerate((("icache",16384),("dcache",65536))):
            match_props(cfg[prefix+"."+kind],size=size,cpu_side=prefix+"."+kind+"_port",
                        mem_side=f"system.l2bus.cpu_side_ports[{2*i+j}]")
        workload=cfg[prefix+".workload"]["cmd"].split()[0]
        check(workload==elf,"effective workload path",i,workload,elf)
        if Path(elf).is_file():
            if elf not in firmware:
                firmware[elf] = hash_file(Path(elf))[1]
            if not i%2:
                expected = pointer0_sha if i == 0 and pointer0_sha is not None else (
                    POINTER_SH if i == 0 and meta["mapping_layout"] not in ("off","O") else POINTER_O)
                check(firmware[elf]==expected,"frozen pointer ELF",i,elf,firmware[elf],expected)
            else:
                threaded = {
                    (500,300): "135a9a072a693df7c558732c8a8bde12666e48d44227061dcae1211a2551c2e5",
                    (500,50): "8d4bcf00758eb08cd00c440a458db44910d4761b501d18b68004b3b7f71b0ef4",
                    (100,50): "aa618e1bbae2ef97ce07e435ef12e58deebafc2acb13868c8db3c1885bd46529"}
                expected=phase_sha if phase_sha is not None else threaded[int(opts["dynamic-phase-us"]),int(opts["blind-first-cpu3-us"])]
                check(firmware[elf]==expected,"expected phase executable ELF",i,elf,firmware[elf],expected)
    for i,dev in enumerate(DEVICES):
        section = cfg[f"system.{dev}"]
        match_props(section,clk_domain="system.clk_domain",max_in_flight=8,
                    dma=f"system.membus.cpu_side_ports[{i+2}]")
        check(cfg["system.membus"]["cpu_side_ports"].split()[i+2]==f"system.{dev}.dma", "DMA xbar port",dev)
        if i<2:
            match_props(section,type="TileNpu",compute_cycles=256,reserved_pages=17,output_ring_tiles=64)
        else:
            match_props(section,type="StreamDma",read=str(i==3).lower(),buffer_lines=3,width=1920,height=1080,
                        pixel_bytes=3,phase=0,fps=int(opts["stream-fps"]),prefill=50*US)
    return cfg, firmware


def endpoints(folder, coarse, native, schema, end_tick=END, cpu_page_count=1024):
    output = []
    with raw(folder,"simulation.log") as source:
        text = source.read().decode("utf-8",errors="replace")
    mapping = load(folder/"mapping.json")
    regions = [(int(base),int(n),name,int(req)) for base,n,name,req in re.findall(
        r"(?:NPU|STREAM)_DMA_REGION base=(\d+) bytes=(\d+).*?name=system\.(\S+) requestor=(\d+)",text)]
    check({r[2] for r in regions}==set(DEVICES) and len(regions)==4, "DMA regions",folder,regions)
    occupied=set()
    streams=set()
    starts={}
    for base,size,name,req in regions:
        check(schema["requestors"][req]==name and base%4096==size%4096==0,"DMA region ownership",name,base,size)
        pages=set(range(base,base+size,4096))
        check(not occupied&pages and base+size<=512*1024**2,"DMA region overlap or out of range",name)
        occupied |= pages
        if name.startswith("stream"):
            streams |= pages
        else:
            starts[name]=base
    npu_pages = mapping["npu_pages"]
    npu_active = {int(i): (int(base),[int(p) for p in page_text.split(',') if p]) for i,base,page_text in
                  re.findall(r"NPU_DMA_ACTIVE name=system\.npu([01]) base=(\d+) pages=([0-9,]+)",text)}
    check(mapping["original"]==[starts[f"npu{i}"] for i in range(2)], "original page regions",folder)
    all_npu = set(npu_pages[0]+npu_pages[1])
    check(len(all_npu)==34 and all(len(p)==17 for p in npu_pages) and
          not all_npu&streams and all(p%4096==0 for p in all_npu), "mapped DMA page alias or offset",folder)
    cpu_pages = mapping["cpu_pages"]
    pool = mapping["pool_base"]
    npu_limit = pool + mapping["npu_pool_pages"]*4096
    map_limit = pool + mapping["pool_pages"]*4096
    layout = mapping["layout"]
    if layout in ("off", "O"):
        check(not cpu_pages and all_npu==(occupied-streams),"original physically contiguous layout",folder)
    else:
        check(len(set(cpu_pages))==len(cpu_pages)==cpu_page_count and mapping["cached"] and mapping["cpu_va"]==0x60000000,
              "mapped CPU array and VA",folder)
        check(not set(cpu_pages)&(occupied|all_npu) and all(p%4096==0 and npu_limit<=p<map_limit for p in cpu_pages),
              "CPU trial mapping overlap",folder)
        check(len(npu_active)==2 and all(pool<=p<npu_limit for p in all_npu), "NPU mapped pool",folder)
        indexed = [[(p//65536%2,p//8192%8,p//131072) for p in pages] for pages in npu_pages]
        # RoRaBaCoCh: offset[12:0], bank[15:13], rank[16], row[...:17].
        for i in range(2):
            check(npu_active[i]==(npu_pages[i][0],npu_pages[i]) and
                  len(set(v[:2] for v in indexed[i]))==1,"actual NPU page list, bank and selector",folder,i)
        check(indexed[0][0][0]==indexed[1][0][0] and indexed[0][0][1]!=indexed[1][0][1],
              "D layout bank separation",folder)
        if layout in ("SDn","HDn","HDs"):
            banks=Counter((p//65536%2,p//8192%8) for p in cpu_pages)
            check((len(banks)==8 and set(banks.values())=={128}) if layout.startswith("S") else
                  (banks=={indexed[int(layout.endswith('s'))][0][:2]:1024}),
                  "CPU trial mapping rank/bank provenance",folder,banks)
    printed = {}
    for i,t,s,tile in re.findall(r"^DMA_SLOT system\.npu([01]) tick=(\d+) slot=(\d+) (.*)$",text,re.MULTILINE):
        k=(int(i),int(t),int(s))
        check(k not in printed,"duplicate output endpoint slot",k)
        m=re.search(r"\bissued=(\d+) responded=(\d+)",tile)
        vals=list(map(int,m.groups())) if m else [0,0]
        check(0<=vals[1]<=vals[0]<=16,"invalid output credit",k,vals)
        printed[k]=vals
    a,b=coarse[0],coarse[-1]
    for i,(begin,end) in enumerate(zip(a["npu"],b["npu"],strict=True)):
        tile=dvalue(begin,end,"complete_lifetime")
        write_issued=native[end_tick-EPOCH].get(f"system.npu{i}.selectedWrites",0)
        wa=sum(v[0] for k,v in printed.items() if k[:2]==(i,EPOCH))
        wb=sum(v[0] for k,v in printed.items() if k[:2]==(i,end_tick))
        ra=sum(v[1] for k,v in printed.items() if k[:2]==(i,EPOCH))
        rb=sum(v[1] for k,v in printed.items() if k[:2]==(i,end_tick))
        npu = DEVICES[i]
        check(sum(k[:2]==(i,EPOCH) for k in printed)==sum(k[:2]==(i,end_tick) for k in printed)==2,
              "output endpoint counts",npu,folder)
        check(write_issued==16*tile+wb-wa and dvalue(begin,end,"wr_returned")==16*tile+rb-ra,
              "16 writes per completed tile and boundary credits",folder,i,tile,write_issued,wa,wb,ra,rb)
        new=dvalue(begin,end,"new")
        read=new-write_issued
        fetch=dvalue(begin,end,"next_fetch")
        check(-3<=read-4*fetch<=3,"input tile credit",folder,i,read,fetch)
        output.append(dict(tiles=tile,new=new,selected_writes=write_issued,returned_writes=dvalue(begin,end,"wr_returned"),
                           unfinished_credit_delta=new-20*tile,input_partial_delta=read-4*fetch,
                           max_gap_ps=native[end_tick-EPOCH].get(f"system.npu{i}.longestNoProgress",0),
                           mapping_base=npu_pages[i][0]))
    return output


def receipt(folder, stats_digest, probe_digest):
    meta = load(folder/"receipt.json")
    check(meta["exit"]==0 and meta["archive"]=="verified", "receipt did not succeed",folder)
    expected={v["raw_file"]: v for v in meta["raw"]}
    check({"stats.txt","probe.jsonl","run.json","config.ini","switches.tsv","simulation.log"} <= expected.keys(),
          "missing receipt evidence",folder)
    evidence={}
    for name,old in expected.items():
        if name=="stats.txt":
            observed=stats_digest
        elif name=="probe.jsonl":
            observed=probe_digest
        else:
            with raw(folder,name) as source:
                observed=hash_stream(source)
        check(observed==(old["raw_bytes"],old["raw_sha256"]),"raw receipt fingerprint",folder,name,observed)
        evidence[name]=[observed[0],observed[1]]
    for name in ("command.txt","launch.json","status.json","system_used.py"):
        path=folder/name
        if path.is_file() and name not in evidence:
            evidence[name]=hash_file(path)
    return evidence


def compare_ref(folder, reference, schema, points, fine, meta, native):
    old_schema=load(reference/"probe_schema.json")
    check(old_schema["requestors"]==schema["requestors"],"history requestor labels",folder,reference)
    old_native,_=stats(reference,old_schema)
    old_points,old_fine,_=probes(reference,old_schema)
    for ix,(a,b) in enumerate(zip(old_points,points,strict=True)):
        for key in ("tick","gate","after","after_period","header","source","banks","evict","cpu","npu","stream"):
            if a[key]!=b[key]:
                details = [(k,a[key].get(k),b[key].get(k)) for k in (a[key].keys()|b[key].keys())
                           if a[key].get(k)!=b[key].get(k)][:3] if isinstance(a[key],dict) else (a[key],b[key])
                raise ValueError(("history differs",folder,reference,ix,key,details))
    for tick in native:
        a,b=old_native[tick],native[tick]
        keyset=a.keys()|b.keys()
        differing=[(k,a.get(k,0),b.get(k,0)) for k in keyset if a.get(k,0)!=b.get(k,0)]
        check(not differing,"history native counters",folder,reference,tick,differing[:10])
    old_meta=load(reference/"run.json")
    for key in ("roi_start","roi_end","dma_launch_tick","cause","workbegin_ticks","stream_start","stream_end",
                "npu_start_ticks","first_dma_bases","feedback","mapping_layout","budget_period"):
        check(meta[key]==old_meta[key],"history lifecycle",folder,key,meta[key],old_meta[key])
    for name in ("switches.tsv","mapping.json"):
        check((folder/name).read_bytes()==(reference/name).read_bytes(),"history original evidence",folder,name)
    return dict(reference=str(reference),snapshots=len(old_points),segments=len(old_points)-1,off_grid_snapshots=len(old_fine)-len(old_points))


def compare_baseline(folder, base, points, opts, markers, ef):
    base_meta=load(base/"run.json")
    check(base_meta["mode"]=="cpu-only", "non-baseline performance denominator",base)
    _,base_opts=read_launch(base)
    for k in ("stream-fps","dynamic-phase-us","blind-first-cpu3-us","layout","binary","binary-second","cpu0-binary",
              "roi-ticks","roi-slices","dynamic-epoch-ns"):
        if opts.get(k)!=base_opts.get(k) and k in ("binary","binary-second","cpu0-binary"):
            check(opts.get(k) and base_opts.get(k),"denominator missing workload",k,opts.get(k),base_opts.get(k))
            p,q=Path(opts[k]),Path(base_opts[k])
            check(p.is_file() and q.is_file() and hash_file(p)==hash_file(q),"denominator program identity",k,p,q)
        else:
            check(opts.get(k)==base_opts.get(k),"denominator launch effective parameters",k,opts.get(k),base_opts.get(k))
    check(load(base/"mapping.json")==load(folder/"mapping.json"),"denominator virtual/physical mapping",folder,base)
    cfg,firmware=hardware(base,base_meta,base_opts,True)
    if ef and firmware:
        check(sorted(ef.values())==sorted(firmware.values()),"denominator firmware fingerprint",folder,base)
    base_probe_schema=load(base/"probe_schema.json")
    base_points,_,_=probes(base,base_probe_schema)
    check(not any(p["gate"]["slots"] for p in base_points),"baseline contains DMA opportunities",base)
    base_markers=clocks(base,int(opts["dynamic-phase-us"]),int(opts["blind-first-cpu3-us"]))
    switch_deltas=[abs(a-b) for i in (1,3) for (_,a),(_,b) in zip(markers[i],base_markers[i],strict=True)]
    mask=[]
    lowest_ratio=1.0
    core_lows=Counter()
    for low,high,blo,bhi in zip(points,points[1:],base_points,base_points[1:]):
        digit=0
        for i, (a,b,c,d) in enumerate(zip(low["cpu"],high["cpu"],blo["cpu"],bhi["cpu"],strict=True)):
            x,y=dvalue(a,b,"inst"),dvalue(a,b,"cycles")
            u,v=dvalue(c,d,"inst"),dvalue(c,d,"cycles")
            check(min(x,y,u,v)>0, "empty denominator",folder,base,high["tick"],i)
            lowest_ratio=min(lowest_ratio,x*v/(u*y))
            if 10*x*v < 9*u*y:
                digit |= 1<<i
                core_lows[i]+=1
        mask.append(format(digit,"x"))
    cpu_pass=True
    ipc=[]
    for a,b,c,d in zip(points[0]["cpu"],points[-1]["cpu"],base_points[0]["cpu"],base_points[-1]["cpu"],strict=True):
        x,y=dvalue(a,b,"inst"),dvalue(a,b,"cycles")
        u,v=dvalue(c,d,"inst"),dvalue(c,d,"cycles")
        cpu_pass &= 10*x*v >= 9*u*y
        ipc.append(dict(inst=x,cycles=y,base_inst=u,base_cycles=v,ratio=x*v/(u*y)))
    longest=streak=0
    for digit in mask:
        streak=0 if digit=="0" else streak+1
        longest=max(longest,streak)
    count=sum(d!="0" for d in mask)
    return dict(base=str(base),ipc=ipc,cpu_pass=cpu_pass,low_slices=count,
                low_max_20=count<=20,low_max_40=count<=40,low_max_80=count<=80,longest_low=longest,
                low_by_core=[core_lows[i] for i in range(4)],worst_slice=lowest_ratio,
                low_mask="".join(mask), max_switch_delta_ps=max(switch_deltas))


def audit(folder, base=None, reference=None):
    schema=load(folder/"probe_schema.json")
    meta=load(folder/"run.json")
    _,opts=read_launch(folder)
    bypass=meta["mode"]=="cpu-only"
    _,firmware=hardware(folder,meta,opts,bypass)
    hz=int(opts["stream-fps"])
    check(hz in (75,90),"unexpected frame rate",folder,hz)
    phase=int(opts["dynamic-phase-us"])
    first3=int(opts["blind-first-cpu3-us"])
    check(phase in (100,500) and first3 in (50,300),"unexpected CPU phase",folder,phase,first3)
    markers=clocks(folder,phase,first3)
    coarse,fine,probe_digest=probes(folder,schema)
    gate,actions=gate_audit(fine,bypass,int(opts["budget-period"]),opts.get("direction-mode","fixed"),
                            int(opts.get("block-us",4)))
    control_ledger(folder,schema,actions)
    native,stats_digest=stats(folder,schema)
    segments(coarse,native,hz,bypass)
    outputs=endpoints(folder,coarse,native,schema)
    digests=receipt(folder,stats_digest,probe_digest)
    v0,v1=coarse[0]["stream"],coarse[-1]["stream"]
    isp,display=dvalue(v0[0],v1[0],"overflow"),dvalue(v0[1],v1[1],"underflow")
    result=dict(run=str(folder), phase_us=phase, first_cpu3_us=first3, hz=hz, segments=len(coarse)-1,
                fine_intervals=len(fine)-1,first_slot=coarse[0]["gate"]["next_slot"], gate=gate,actions=actions,
                devices=outputs,isp_due=dvalue(v0[0],v1[0],"raster"),display_due=dvalue(v0[1],v1[1],"raster"),
                isp_loss=isp,display_loss=display,firmware=firmware,evidence=digests)
    if base:
        result.update(compare_baseline(folder,base,coarse,opts,markers,firmware))
        result["joint_pass"] = result["cpu_pass"] and not (isp or display) and result["low_max_40"]
    if reference:
        result["historical"] = compare_ref(folder,reference,schema,coarse,fine,meta,native)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("attempt",type=Path)
    p.add_argument("--base",type=Path)
    p.add_argument("--reference",type=Path)
    a=p.parse_args()
    print(json.dumps(audit(a.attempt,a.base,a.reference),ensure_ascii=False,separators=(",",":")))


if __name__=="__main__":
    main()
