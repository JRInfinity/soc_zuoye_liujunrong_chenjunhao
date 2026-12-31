"""Check Phase 4C short timings, byte results, and closed-loop warmup state."""

import argparse
import hashlib
import json
import re
import struct
from collections import defaultdict
from operator import mul
from pathlib import Path

from check_run import read_stat_blocks
from dram_forensics import command_from
from media_boundary import atomic_csv, csv_rows
from media_crossover_report import configuration
from phase_reversal_stage3_metrics import COMPARED_HOST_STATS
from phase_reversal_stage1 import option
from run_cases import CYCLES, DATASETS, PHASES, POLICIES, matrix_bytes
from scale_metrics import SNAP, check


COUNTERS = ("readRequests","writeRequests","readResponses","writeResponses","rejected","retries","completedTiles",
            "newRequests","selectedWrites","writeReadyToGrantTicks","writeGrantToAcceptTicks","writeAcceptToResponseTicks")
NEW_COUNTERS = ("outputRowsReady","earlyWriteSelections","earlyWriteLeadTicks")
EVENT = re.compile(r"^(ROW_DMA|TILE_READ|PIPE_TILE) (\S+) (\w+) (.*)$")


def pairs(line):
    return dict(word.split("=",1) for word in line.split() if "=" in word)


def json_info(run):
    return json.loads((run/"run.json").read_text())


def stats_at(run, elapsed=None):
    matched = [row for row in read_stat_blocks(run/"stats.txt") if "simTicks" in row and (elapsed is None or int(row["simTicks"]) == elapsed)]
    check(matched, f"No stats for {run}, elapsed={elapsed}")
    return matched[-1]


def calc_reference(data):
    matrices = []
    for flat in struct.iter_unpack("<256b",data):
        matrices.append([flat[i:i+16] for i in range(0,256,16)])
    weight,*inputs = matrices
    columns = list(zip(*weight,strict=True))
    return [struct.pack("<256i",*(sum(map(mul,x,col)) for x in tile for col in columns)) for tile in inputs]


def old_event_log(run):
    with (run/"simulation.log").open() as src:
        return [line.strip() for line in src if line.startswith("NPU_EVENT ")]


def npu_stat(row,name):
    return int(row.get(f"system.npu.{name}", "0"))


def tick_map(run):
    return {(line.split()[1],int(pairs(line)["tile"])):int(pairs(line)["tick"]) for line in old_event_log(run)}


def actual_events(run):
    for order,line in enumerate((run/"simulation.log").open(),1):
        if m := EVENT.fullmatch(line.rstrip()):
            kind,device,label,fields = m.groups()
            payload = pairs(fields)
            yield kind,device,label,order,{k:int(v) if v.isdigit() else v for k,v in payload.items()}


def parse_transactions(run,ring,granularity,cycles):
    selected,tiles = {},defaultdict(dict)
    occupied,previous_compute = {},None
    inflight,peak,retained = 0,0,None
    rejected,retries = 0,0
    max_occupied = 0
    with (run/"simulation.log").open() as src:
        base = next(int(pairs(line)["base"]) for line in src if line.startswith("NPU_DMA_REGION "))
    for group,device,label,order,event in actual_events(run):
        tile,slot,tick = (event[k] for k in ("tile","slot","tick"))
        check(device == "system.npu",f"Unexpected trace source: {run}/{device}")
        if group == "PIPE_TILE":
            check(label not in tiles[tile],f"Duplicated tile event {run}/{tile}/{label}")
            tiles[tile][label] = (tick,order)
            if label == "slot_reserved":
                check(slot not in occupied,f"Output slot overwritten: {run}/{tile}")
                occupied[slot] = tile
                max_occupied = max(max_occupied,len(occupied))
            elif label == "compute_start":
                check(previous_compute is None and occupied.get(slot) == tile and
                      all("response" in selected[kind,k,idx] for kind,k in (("w",0),("x",tile)) for idx in range(4)),
                      f"Compute started before inputs or output reservation: {run}/{tile}")
                previous_compute = tile
            elif label == "compute_done":
                check(previous_compute == tile and tick-tiles[tile]["compute_start"][0] == cycles*1000 and
                      all("ready" in selected["y",tile,i] for i in range(16)), f"Wrong compute completion {run}/{tile}")
                previous_compute = None
            elif label == "slot_release":
                finish = [selected["y",tile,i]["response"] for i in range(16)]
                check(occupied.pop(slot) == tile and max(finish)[0] == tick and max(finish)[1] < order and
                      tiles[tile]["compute_done"][1] < order, f"Premature release: {run}/{tile}")
            continue
        row = event["row"]
        kind = "y" if group == "ROW_DMA" else event["kind"]
        width = 16 if kind == "y" else 4
        offset = (1+tile%ring)*1024 if kind == "y" else (1+slot)*256 if kind == "x" else 0
        check(0 <= row < width and event["addr"] == base+offset+row*64 and (kind == "w" or slot == tile%2),
              f"Wrong DMA row address or slot: {run}/{event}")
        key = kind,tile,row
        life = selected.setdefault(key,{})
        if label == "ready":
            begin = tiles[tile]["compute_start"][0]
            delay = cycles if granularity == "block" else 16*(row+1) if cycles == 256 else 32+row
            check(occupied.get(slot) == tile and label not in life and "selected" not in life and tick == begin+delay*1000,
                  f"Row became ready at the wrong tick: {run}/{event}")
        elif label == "selected":
            check("selected" not in life and retained is None and inflight < 8 and
                  (kind != "y" or ("ready" in life and occupied.get(slot) == tile)) and
                  (kind != "x" or tile < 2 or "compute_done" in tiles[tile-2]), f"Invalid selection or slot reuse: {run}/{event}")
        elif label == "rejected":
            check("selected" in life and "accepted" not in life and retained is None, f"Second retained DMA: {run}/{event}")
            retained = key
            rejected += 1
        elif label == "retry":
            check(retained == key,f"Retry not tied to the retained packet: {run}/{event}")
            retained = None
            retries += 1
        elif label == "accepted":
            check("selected" in life and "accepted" not in life and retained is None,f"Invalid accept: {run}/{event}")
            inflight += 1
            peak = max(peak,inflight)
        elif label == "response":
            check("accepted" in life and "response" not in life,f"Unexpected response: {run}/{event}")
            inflight -= 1
        else:
            raise ValueError(f"Unexpected event {label}")
        check(event["in_flight"] == inflight and 0 <= inflight <= 8,f"Outstanding count mismatch: {run}/{event}")
        life[label] = (tick,order)
    return selected,tiles,dict(peak_inflight=peak,rejected_all=rejected,retries_all=retries,outstanding_all=inflight,
                               retained_all=int(retained is not None),peak_occupied_output_slots=max_occupied)


def timed_outputs(entry, xacts, tiles, expected):
    summary, details = [], []
    for tile in range(2):
        begin = tiles[tile]["compute_start"][0]
        done = tiles[tile]["compute_done"][0]
        row_values = [{k:xacts["y",tile,row][k][0] for k in ("ready","selected","accepted","response")} for row in range(16)]
        for row,data in enumerate(row_values):
            check(data["ready"] <= data["selected"] <= data["accepted"] <= data["response"],
                  f"Row ordering mismatch {entry['case']}/{tile}/{row}")
            details.append(dict(case=entry["case"],cycles=entry["cycles"],granularity=entry["granularity"],tile=tile,row=row,
                                compute_start=begin,**data))
        summary.append(dict(case=entry["case"],dataset=entry["dataset"],cycles=entry["cycles"],granularity=entry["granularity"],tile=tile,
                            output_sha256=expected[tile],errors=0,compute_start=begin,compute_done=done,
                            first_ready=row_values[0]["ready"],last_ready=row_values[-1]["ready"],
                            first_selected=min(r["selected"] for r in row_values),last_response=max(r["response"] for r in row_values),
                            early_writes=sum(r["selected"] < done for r in row_values),
                            early_accepts=sum(r["accepted"] < done for r in row_values)))
    return summary,details


def functional(entry,batch):
    run = Path(entry["run"])
    data = json_info(run)
    matrix = (batch/"matrices"/f"{entry['dataset']}.bin").read_bytes()
    check(matrix == matrix_bytes(entry["dataset"]) and data["cause"] == "NPU tile pairs completed" and data["npu_count"] == data["cpu_count"] == 1,
          f"Wrong functional inputs or exit: {run}")
    raw = (run/"matrices.out.bin").read_bytes()
    refs = calc_reference(matrix)
    found = [raw[i:i+1024] for i in range(0,len(raw),1024)]
    check(len(raw) == 2048 and found == refs,f"Byte output differs from independent reference: {run}")
    sha = [hashlib.sha256(y).hexdigest() for y in found]
    stats = stats_at(run)
    control = dict(case=entry["case"], **{k:npu_stat(stats,k) for k in COUNTERS})
    check(tuple(control[k] for k in ("readRequests","writeRequests","readResponses","writeResponses","completedTiles","newRequests","selectedWrites"))
          == (12,32,12,32,2,44,32) and control["retries"] == control["rejected"],f"Functional request count mismatch: {run}")
    if entry["version"] == "old":
        t = tick_map(run)
        return [dict(case=entry["case"],dataset=entry["dataset"],cycles=entry["cycles"],granularity="block",tile=tile,
                     output_sha256=sha[tile],errors=0,compute_start=t["compute_start",tile],compute_done=t["compute_done",tile],
                     first_ready=t["compute_done",tile],last_ready=t["compute_done",tile],first_selected="",last_response=t["write_done",tile],
                     early_writes=0,early_accepts="") for tile in range(2)],[],control
    xacts,tiles,flow = parse_transactions(run,2,entry["granularity"],int(entry["cycles"]))
    result,detail = timed_outputs(entry,xacts,tiles,sha)
    check(len(xacts) == 44 and len(tiles) == 2 and flow["outstanding_all"] == flow["retained_all"] == 0 and
          flow["rejected_all"] == control["rejected"] and flow["retries_all"] == control["retries"], f"Transaction trace incomplete: {run}")
    check(npu_stat(stats,"outputRowsReady") == 32 and npu_stat(stats,"earlyWriteSelections") == sum(r["early_writes"] for r in result) and
          npu_stat(stats,"earlyWriteLeadTicks") == sum(max(0,t["compute_done"][0]-xacts["y",tile,row]["selected"][0])
                                                         for tile,t in tiles.items() for row in range(16)) and
          npu_stat(stats,"writeReadyToGrantTicks") == sum(x["selected"]-x["ready"] for x in detail),f"New row statistics mismatch: {run}")
    return result,detail,control|flow


def pipeline_edges(run):
    output = []
    with (run/"simulation.log").open() as src:
        for line_number,line in enumerate(src,1):
            if line.startswith("DMA_PIPELINE system.npu "):
                output.append(dict(order=line_number,core=pairs(line),slots=[]))
            elif line.startswith("DMA_PIPE_SLOT system.npu "):
                output[-1]["slots"].append(pairs(line))
    check(len(output) == 2 and all(len(edge["slots"]) == 2 for edge in output),f"Missing pipeline endpoints: {run}")
    return output


def inventory(edge):
    core,slots = edge["core"],edge["slots"]
    x = 4*(int(core["next_compute"])-int(core["completed"]))
    x += sum(int(s["x_selected"]) for s in slots if s["x_tile"] != "free" and int(s["x_tile"]) >= int(core["next_compute"]))
    return dict(x=x+int(core["weight_issued"]), **{kind:sum(int(s[f"y_{kind}"]) for s in slots) for kind in ("selected","ready","responded")})


def reuse_test(entry):
    run = Path(entry["run"])
    raw = json_info(run)
    start,end = pipeline_edges(run)
    a,b = start["core"],end["core"]
    check(int(a["tick"]) == raw["roi_start"] and int(b["tick"]) == raw["roi_end"] and
          raw["roi_end"]-raw["roi_start"] == 100_000_000 and raw["cause"] == "simulate() limit reached",f"Incorrect reuse window: {run}")
    xacts, tiles, flow = parse_transactions(run,2,entry["granularity"],int(entry["cycles"]))
    snapshot = stats_at(run, raw["roi_end"]-raw["roi_start"])
    stats = {k:npu_stat(snapshot,k) for k in (*COUNTERS,*NEW_COUNTERS)}
    completed = sum(start["order"] < t["slot_release"][1] < end["order"] for t in tiles.values() if "slot_release" in t)
    check(completed >= 8 and completed == stats["completedTiles"] == int(b["completed"])-int(a["completed"]) and
          flow["peak_occupied_output_slots"] == 2,f"Did not exercise both output buffers repeatedly: {run}")
    ia,ib = map(inventory,(start,end))
    change = {k:ib[k]-v for k,v in ia.items()}
    issued,accepted,responses = stats["newRequests"],stats["readRequests"]+stats["writeRequests"],stats["readResponses"]+stats["writeResponses"]
    check(issued-20*completed == change["x"]+change["selected"] and
          stats["outputRowsReady"]-16*completed == change["ready"] and
          stats["selectedWrites"]-16*completed == change["selected"] and
          stats["writeResponses"]-16*completed == change["responded"] and
          issued-accepted == stats["rejected"]-stats["retries"] == int(b["retained"])-int(a["retained"]) and
          accepted-responses == int(b["in_flight"])-int(a["in_flight"]) and
          int(b["in_flight"]) == flow["outstanding_all"] and int(b["retained"]) == flow["retained_all"],
          f"Reuse inventory or port conservation failed: {run}")
    writes = [(tile,m) for (kind,tile,_),m in xacts.items() if kind == "y" and "selected" in m and start["order"] < m["selected"][1] < end["order"]]
    done_ticks = {tile:tiles[tile]["compute_start"][0]+int(entry["cycles"])*1000 for tile,_ in writes}
    lead = [max(0,done_ticks[tile]-m["selected"][0]) for tile,m in writes]
    check(len(writes) == stats["selectedWrites"] and sum(x > 0 for x in lead) == stats["earlyWriteSelections"] and
          sum(lead) == stats["earlyWriteLeadTicks"] and
          sum(m["selected"][0]-m["ready"][0] for _,m in writes) == stats["writeReadyToGrantTicks"],f"ROI row stats differ from trace: {run}")
    slot_reuses = [sum(tile >= 2 and tile%2 == slot and "slot_reserved" in events and
                       start["order"] < events["slot_reserved"][1] < end["order"] and
                       tiles[tile-2]["slot_release"][1] < events["slot_reserved"][1]
                       for tile,events in tiles.items()) for slot in range(2)]
    check(min(slot_reuses) >= 3,f"Not enough observed output reuse in {run}")
    return dict(case=entry["case"],cycles=entry["cycles"],granularity=entry["granularity"],roi_ps=100000000,tiles=completed,
                peak_occupied=flow["peak_occupied_output_slots"],peak_inflight=flow["peak_inflight"],
                slot0_reuses=slot_reuses[0],slot1_reuses=slot_reuses[1],ready_rows=stats["outputRowsReady"],selected_rows=stats["selectedWrites"],
                responded_rows=stats["writeResponses"],early_writes=stats["earlyWriteSelections"],early_lead_ps=stats["earlyWriteLeadTicks"],
                ready_to_select_ps=stats["writeReadyToGrantTicks"],rejected=stats["rejected"],retries=stats["retries"],
                npu_unfinished_delta=issued-20*completed,x_credit_delta=change["x"],y_selected_credit_delta=change["selected"],
                y_ready_credit_delta=change["ready"],y_responded_credit_delta=change["responded"],
                in_flight_start=a["in_flight"],in_flight_end=b["in_flight"],retained_start=a["retained"],retained_end=b["retained"],pass_audit=1)


def filter_stats(path):
    optional = {x.decode() for x in COMPARED_HOST_STATS} | {f"system.npu{i}.{k}" for i in range(2) for k in NEW_COUNTERS}
    return [{k:v for k,v in r.items() if k not in optional} for r in read_stat_blocks(path/"stats.txt")]


def compare_disabled(new,old):
    a,b = map(json_info,(new,old))
    for key in ("unified_rt_warmup","trace_warmup","row_output","phase4c_dma_trace"):
        a.pop(key,None)
    check(a == b,f"Option-off changed controller or device state: {new}")
    an,bn = map(configuration,(new,old))
    for section in an.sections():
        for k in ("unified_rt_warmup","trace_warmup","row_output","phase4c_trace"):
            an[section].pop(k,None)
    check(an.sections() == bn.sections() and all(dict(an[s]) == dict(bn[s]) for s in an.sections()),f"Unexpected configuration change: {new}")
    left,right = map(filter_stats,(new,old))
    check(len(left) == len(right),f"A stats dump is missing: {new}")
    for index,(x,y) in enumerate(zip(left,right,strict=True),1):
        wrong = [k for k in x.keys()|y.keys() if x.get(k) != y.get(k)]
        check(not wrong,f"Option-off stat drift: {new} dump={index} {wrong[:8]}")
    return dict(old=str(old.parent.name),new=str(new.parent.name),stat_blocks=len(left),stat_values=sum(len(r) for r in left),
                feedback=len(a["feedback"]),exact_simulation=1)


def observations(run):
    with (run/"simulation.log").open() as source:
        lines=[line.strip() for line in source if line.startswith(("BUDGET_BOUNDARY ","BUDGET_ROI_SLOT ","DMA_PIPELINE ","DMA_PIPE_SLOT "))]
    b = next(pairs(l) for l in lines if l.startswith("BUDGET_BOUNDARY "))
    first = next(pairs(l) for l in lines if l.startswith("BUDGET_ROI_SLOT ") and " first_slot=1 " in l)
    grant = next(pairs(l) for l in lines if l.startswith("BUDGET_ROI_SLOT ") and " first_grant=1 " in l)
    endpoints = [l for l in lines if l.startswith("DMA_PIPE")]
    raw = json_info(run)
    check(len(endpoints) == 6 and int(b["tick"]) == raw["roi_start"] and int(b["previous"])-int(b["tick"]) == -8000 and
          int(first["tick"]) == int(b["next"]) == int(b["tick"])+16000 and int(b["slots"]) == 2084 and
          first["source_code"] in ("0","1","2","3","4") and int(grant["source_code"]) in range(1,5),f"Unexpected warmup boundary: {run}")
    check(first["rt"] == b["target_rt"] and first["dynamic"] == b["target_dynamic"] and first["guard"] == b["target_guard"],
          f"Target scheduling not effective on the first slot: {run}")
    return b,first,grant,endpoints,raw


def warmup(entry,rt_ref):
    run = Path(entry["run"])
    b,slot,grant,npu,data = observations(run)
    ref,_,_,refs,refdata = rt_ref
    raw_fields = ("tick","previous","next","turn","npu_turn","period","slots","grants","hash","ages")
    common = all(b[k] == ref[k] for k in raw_fields) and npu == refs and data["stream_start"] == refdata["stream_start"]
    must_match = entry["policy"] == "rt" or int(entry["unified"])
    check(not must_match or common,f"Unified warmup changed the common RT state: {run}")
    check(b["unified"] == entry["unified"],f"Wrong parameter: {run}")
    core = dict(case=entry["case"],phase=entry["phase"],policy=entry["policy"],unified=entry["unified"],
                **{k:b[k] for k in (*raw_fields,"target_rt","target_dynamic","target_age","target_service","target_guard")},
                next_offset_ps=int(b["next"])-int(b["tick"]),first_slot_source=slot["source_code"],first_grant_code=grant["source_code"],
                first_grant_tick=grant["tick"],same_rt_initial_state=int(common),required_match=int(must_match),pass_audit=1)
    ending=stats_at(run,data["roi_end"]-data["roi_start"])
    live = data["feedback"]
    check(len(live) == 5 and live[0]["period_cycles"] == 24 and data["roi_end"]-data["roi_start"] == 500_000_000 and
          all(later["period_cycles"] == earlier["next_period_cycles"] for earlier,later in zip(live,live[1:])),f"Short live feedback absent: {run}")
    core.update(slots_roi=int(ending["system.dma_budget.slots"]),npu0_tiles=int(ending["system.npu0.completedTiles"]),
                npu1_tiles=int(ending["system.npu1.completedTiles"]),isp_loss=int(ending["system.stream0.overflowLines"]),
                display_loss=int(ending["system.stream1.underflowLines"]))
    streams = {name:dict(zip(SNAP,counts,strict=True)) for name,counts in zip(data["stream_types"],data["stream_start"],strict=True)}
    for name,s in streams.items():
        check(s["underflow"] == 0 and s["discarded"] == 0,f"Media already expired during warmup: {run}/{name}")
        total_lines = s["admitted"] if name == "isp" else s["queued"]+s["delivered"]
        unselected = total_lines*90-s["grants"]
        check(unselected >= 0 and s["grants"]*64-s["accepted"] == s["retained"] and
              s["accepted"]-s["responded"] == s["inflight"],f"Warmup media queue does not conserve bytes: {run}/{name}")
        s["unselected_fragments"] = unselected
    initial = dict(case=entry["case"],budget=b,first_slot=slot,first_grant=grant,npu=npu,streams=streams,
                   workbegin=data["workbegin"],workbegin_ticks=data["workbegin_ticks"])
    return core,initial


def effective_run(entry):
    run = Path(entry["run"])
    raw = json_info(run)
    cfg = configuration(run)
    argv = command_from(run)
    npus = ["system.npu"] if raw["npu_count"] == 1 else [f"system.npu{i}" for i in range(raw["npu_count"])]
    warm = entry["group"] == "warmup"
    new = entry["version"] == "new"
    cycles = int(entry["cycles"])
    check(all(cfg[n].getint("compute_cycles") == cycles and cfg[n].getint("max_in_flight") == 8 and
              cfg[n].getboolean("row_output",fallback=False) == (entry["granularity"] == "row") for n in npus) and
          raw["memory_channels"] == 1 and raw["clock_period_ticks"] == 1000 and raw["cpu_count"] == (4 if warm else 1),
          f"Wrong effective topology, cycle count, or row mode: {run}")
    check(not warm or (cfg["system.dma_budget"].getboolean("unified_rt_warmup",fallback=False) == bool(int(entry["unified"])) and
          len(raw["feedback"]) == 5 and raw["roi_start"]-raw["workbegin"] == 50_000_000 and
          raw["npu_count"] == 2 and raw["stream_types"] == ["isp","display"] and
          [s[-1] for s in raw["stream_start"]] == [raw["workbegin"]+PHASES[entry["phase"]],raw["roi_start"]]),
          f"Wrong warmup feedback or epochs: {run}")
    return dict(case=entry["case"],version=entry["version"],mode=raw["mode"],cpu_count=raw["cpu_count"],npu_count=raw["npu_count"],
                cycles=cycles,granularity=entry["granularity"],max_in_flight=8,ring_tiles=cfg[npus[0]].getint("output_ring_tiles"),
                dma_policy=raw["dma_policy"],budget_period=raw["budget_period"],warmup_ps=raw["roi_start"]-raw["workbegin"],
                roi_ps=raw["roi_end"]-raw["roi_start"],slices=raw["roi_slices"],feedback_enabled=int(bool(raw["feedback"])),
                confirmation=option(argv,"--feedback-up-confirm") if "--feedback-up-confirm" in argv else (1 if warm else ""),
                unified=entry["unified"],media_guard=option(argv,"--media-guard-tail") if "--media-guard-tail" in argv else "",
                phase4c_trace=int(new and "--phase4c-dma-trace" in argv),exit_cause=raw["cause"],audit=1)


def output_tables(batch):
    manifests = [r for version in ("old","new") for r in csv_rows(batch/f"manifest-{version}.csv")]
    check(len(manifests) == 36 and all(r["status"] == "complete" for r in manifests),"Expected 36 successful isolated and legacy tests")
    functional_rows = [r for r in manifests if r["group"] == "functional"]
    function,detail,counters = [],[],[]
    for entry in functional_rows:
        a,b,c = functional(entry,batch)
        function.extend(a)
        detail.extend(b)
        counters.append(c)
        print(f"AUDIT {entry['case']} 2048 bytes, {c['readResponses']} reads, {c['writeResponses']} writes",flush=True)
    refs = []
    by_name = {row["case"]:row for row in manifests}
    for cycles in CYCLES:
        old = Path(by_name[f"func-old-asymmetric-c{cycles}-block"]["run"])
        new = Path(by_name[f"func-new-asymmetric-c{cycles}-block"]["run"])
        legacy = tick_map(old)
        traced = tick_map(new)
        check(legacy == {k:traced[k] for k in legacy} and (old/"matrices.out.bin").read_bytes() == (new/"matrices.out.bin").read_bytes() and
              all(npu_stat(stats_at(old),k) == npu_stat(stats_at(new),k) for k in COUNTERS),f"Legacy 2-tile comparison drift: {cycles}")
        refs.append(dict(old=old.parent.name,new=new.parent.name,cycles=cycles,old_event_matches=len(legacy),same_core_counters=1,byte_exact=1))
    reuse = [reuse_test(e) for e in manifests if e["group"] == "reuse"]
    disabled = []
    for phase,policy in ((phase,policy) for phase in PHASES for policy in POLICIES):
        a,b = (Path(by_name[f"warm-{kind}-{phase}-{policy}-off"]["run"]) for kind in ("new","old"))
        disabled.append(compare_disabled(a,b))
    initial_rt = {p:observations(Path(by_name[f"warm-new-{p}-rt-off"]["run"])) for p in PHASES}
    warm,initials = [],[]
    for e in manifests:
        if e["group"] == "warmup" and e["version"] == "new":
            a,b = warmup(e,initial_rt[e["phase"]])
            if e["policy"] == "rt":
                rt_off = Path(by_name[f"warm-new-{e['phase']}-rt-off"]["run"])
                check(filter_stats(Path(e["run"])) == filter_stats(rt_off),f"RT warmup instrumentation changed the RT continuation: {e['case']}")
                a["rt_continuation_exact"] = 1
            else:
                a["rt_continuation_exact"] = ""
            warm.append(a)
            initials.append(b)
    asym = [r for r in detail if "asymmetric" in r["case"]]
    check(len(function) == 28 and len(asym) == 128 and len(warm) == 12 and len(disabled) == 6 and len(reuse) == 4,"Incomplete table")
    for name, values in (("functional_tiles",function),("functional_requests",counters),("all_rows",detail),("asymmetric_rows",asym),
                         ("legacy_functional",refs),("disabled_regression",disabled),("slot_reuse",reuse),("warmup_short",warm),
                         ("effective_parameters",[effective_run(e) for e in manifests])):
        atomic_csv(batch/f"{name}.csv",values)
    for index in range(2):
        atomic_csv(batch/f"asymmetric_rows_part{index+1}.csv",asym[index*64:(index+1)*64])
    (batch/"warmup_initial.json").write_text(json.dumps(initials,indent=2)+"\n",encoding="utf-8")
    print("AUDIT OK: 12 isolated and 2 original functional, 4 reuse, 12 warmup short, and 6 original short",flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("batch",type=Path)
    output_tables(cli.parse_args().batch.resolve())
