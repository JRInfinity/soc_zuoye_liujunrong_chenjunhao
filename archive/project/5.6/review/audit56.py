#!/usr/bin/env python3
"""Independent SOC56 audit. Read archived attempts and write only review/output."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from fractions import Fraction
from functools import lru_cache
import hashlib
from itertools import combinations
import json
from pathlib import Path
import re
import struct
import traceback

import raw_calibration
import raw_counters as evidence


HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
OLD55 = BATCH.parent / "5.5"
OLD54 = BATCH.parent / "5.4C"
OUTPUT = HERE / "output"
US, STEP = evidence.US, evidence.STEP
NEVER = 2**64 - 1
SOURCE_NAMES = [f"cpu{i}.data" for i in range(4)] + ["npu0", "npu1"]
ONLINE = {"P40", "PS40", "Once40"}
GATED = ONLINE | {"RR40", "shift100", "shift198"}
SCORE_ROLES = {"U", "F40", "F42"} | GATED


def require(condition, *detail):
    if not condition:
        raise ValueError(detail)


def csv_read(path, delimiter=","):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter=delimiter))


def csv_write(path, rows, header=None):
    if not rows and header is None:
        return
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, header or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def load_lines(path, name):
    raw = evidence.raw_file(path, name)
    if not raw.is_file():
        return []
    with evidence.raw(path, name) as stream:
        return [json.loads(line) for line in stream]


def fingerprint(rows):
    data = json.dumps(rows, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(data).hexdigest()


def choose_attempt(root, case):
    for path in sorted((root / "runs" / case).glob("attempt-*"), reverse=True):
        if not (path / "receipt.json").is_file():
            continue
        receipt = evidence.load(path / "receipt.json")
        if receipt.get("exit") == 0 and receipt.get("archive") == "verified":
            return path
    return None


def decode(pa):
    return ((pa >> 16) & 1, (pa >> 13) & 7, pa >> 17, pa & 8191)


def chain_layout(code):
    return {"B": (512, 512), "H0": (1024, 0), "H1": (0, 1024)}[code]


def expected_spec(the_row):
    spec = dict(the_row)
    for column in ("version", "hz", "epoch_ms", "first1_us", "first3_us", "window_us"):
        spec[column] = int(spec[column])
    require(spec["role"] in SCORE_ROLES, spec["case"], "unrecognized role")
    require(re.fullmatch(r"[A-Za-z0-9_-]+", spec["case"]), spec["case"], "invalid case name")
    require(spec["window_us"] > 0 and spec["window_us"] % 100 == 0, spec["case"], "whole samples")
    if spec["kind"] == "main":
        require(spec["window_us"] == 40000 and spec["hz"] in (75, 90) and
                spec["epoch_ms"] == (25 if spec["version"] == 1 else 30), spec["case"], "registered experiment length")
        require((spec["first1_us"], spec["first3_us"]) in ((50, 300), (180, 430)), spec["case"], "registered CPU phases")
    return spec


def verify_map(path, spec):
    mm = evidence.load(path / "mapping.json")
    pages, npu = mm["cpu_pages"], mm["npu_pages"]
    require(mm["layout"] == spec["layout"] and mm["cached"] is True and mm["cpu_va"] == 0x60000000,
            path, "configured physical/cached map")
    require(len(npu) == 2 and all(len(v) == 17 for v in npu), path, "NPU logical page geometry")
    used = pages + npu[0] + npu[1]
    require(len(used) == len(set(used)) and all(0 <= p < 512*1024**2 and p % 4096 == 0 for p in used),
            path, "page aliases/misalignment")
    require(all(decode(p)[:2] == (0, i) for i, bank in enumerate(npu) for p in bank), path, "fixed NPU bank placement")
    sections = [pages[j:j+1024] for j in range(0, len(pages), 1024)]
    all_rows = [set(decode(p)[:3] for p in section) for section in sections]
    npu_rows = {decode(p)[:3] for side in npu for p in side}
    require(all(not npu_rows & v for v in all_rows), path, "separate CPU/NPU physical rows")
    if spec["version"] <= 2:
        wanted = [tuple(map(int, re.fullmatch(r"B(\d+)_(\d+)", spec["layout"]).groups()))]
    else:
        layout = spec["layout"].split("-")
        chains = [layout[1], layout[-1]]
        wanted = [chain_layout(c) for c in chains]
        require(len(all_rows) == 2 and not all_rows[0] & all_rows[1] and mm["second_va"] == 0x60400000,
                path, "two separate same-sized cached chains")
    require(len(pages) == 1024*len(wanted), path, "4 MiB per CPU0 chain")
    for lp, planned in zip(sections, wanted, strict=True):
        counts = Counter(decode(pa)[:2] for pa in lp)
        require(counts == Counter({(0, 0): planned[0], (0, 1): planned[1]}), path, counts, planned)
    if "cpu_map_sha256" in mm:
        actual_hash = hashlib.sha256(struct.pack(f"<{len(pages)}Q", *pages)).hexdigest()
        require(mm["cpu_map_sha256"] == actual_hash, path, "physical page table content fingerprint")
    return mm, wanted


def chain_marks(path, spec, start, end):
    marks_path = path / "chain.tsv"
    marks = []
    if marks_path.is_file():
        rows = csv_read(marks_path, "\t")
        for row in rows:
            marks.append(tuple(int(row[k]) for k in ("code", "target_tick", "actual_tick", "error_ps")))
    expected = [] if spec["version"] <= 2 else [start + x*US for x in (10000, 30000) if start+x*US < end]
    if spec["kind"] != "main" and spec.get("switch_us"):
        expected = [start + int(x)*US for x in spec["switch_us"].split("|") if start+int(x)*US < end]
    require([r[1] for r in marks] == expected, path, "real chain markers versus target times", marks, expected)
    for j, (code, target, actual, error) in enumerate(marks, 7001):
        require(code == j and actual-target == error >= 0 and start < actual < end and actual%1000 == 0,
                path, "chain marker chronology", code, target, actual, error)
    return marks


@lru_cache(maxsize=2)
def registered_firmware():
    root=BATCH/"engineering"
    rows=csv_read(root/"firmware_manifest.csv")
    expected={}
    for r in rows:
        if r["probe"]=="0":
            require(evidence.hash_file(root/r["path"])==(int(r["bytes"]),r["sha256"]) and
                    evidence.hash_file(root/r["source"])[1]==r["source_sha256"],r["name"],"archived source and executable hashes")
            expected[r["name"]]=r["sha256"]
    return expected


def executable_expectation(spec):
    h=registered_firmware()
    seed=spec["seed"]
    ptr0=(seed+"-SH" if spec["version"]<3 else "e-A3" if spec["version"]==3 else seed+"-dual")
    phase="phase-"+("offset" if spec["first1_us"]==180 else "original")+f"-{spec['epoch_ms']}"
    return [h[ptr0],h[phase],h[seed+"-O"],h[phase]]


@lru_cache(maxsize=4)
def simulator_evidence(old, actual):
    require(actual==(old/"new_binary.txt").read_text(encoding="utf-8").strip(),old,"enrolled Gem5 executable",actual)
    frozen=dict(reversed(r.split(maxsplit=1)) for r in (old/"frozen_inputs.sha256").read_text(encoding="utf-8").splitlines())
    expected=frozen[actual]
    physical=Path(actual)
    if physical.is_file():
        observed=evidence.hash_file(physical)[1]
        require(observed==expected,old,"actual immutable Gem5 SHA-256",observed,expected)
        return observed,1
    return expected,0


def read_case(path, spec, full=True):
    m = evidence.load(path / "run.json")
    argv, opts = evidence.read_launch(path)
    start = spec["epoch_ms"] * 1000 * US
    end = start + spec["window_us"] * US
    evidence.EPOCH = start
    bypass = spec["role"] == "U"
    period = 24 if bypass else 42 if spec["role"] == "F42" else 40
    require(opts.get("budget-period") == str(period) and m["mode"] == ("cpu-only" if bypass else "performance"),
            path, "initial period and DMA enable")
    require(tuple(int(opts[k]) for k in ("stream-fps", "dynamic-phase-us", "blind-first-cpu3-us")) ==
            (spec["hz"], 500, spec["first3_us"]), path, "registered CPU phase/frequency")
    custom_replay=spec["role"] in ("shift100", "shift198")
    require(not m["replay_periods"] and m["block_us"] == 4 and bool(opts.get("pm-windows"))==custom_replay,
            path, "only authorized gate table; no budget replay")
    expected_online = spec["mode"] if spec["role"] in GATED else None
    require(m.get("online_mode") == expected_online and opts.get("direction-mode") == expected_online, path,
            "actual enrolled role", expected_online, m.get("online_mode"), opts.get("direction-mode"))
    require(not any(opts.get(k) for k in ("feedback-baseline", "budget-track", "replay-budget")), path,
            "legacy feedback and budget replay disabled")
    expected_program = executable_expectation(spec)
    _, elf = evidence.hardware(path, m, opts, bypass, end, expected_elf=expected_program)
    old=OLD54 if path.is_relative_to(OLD54) else OLD55
    binary_sha,binary_verified=simulator_evidence(old,argv[0])
    clocks = evidence.clocks(path, 500, spec["first3_us"], end, spec["first1_us"])
    marks = chain_marks(path, spec, start, end)
    mapping, quotas = verify_map(path, spec)
    schema = evidence.load(path / "probe_schema.json")
    require(schema["interval"] == "(begin,end]" and schema["unit"] == "ps" and schema["startup_tick"] == start,
            path, "event-after ROI semantics")
    points, fine, probes_hash = evidence.probes(path, schema, end)
    if not full:
        return dict(path=path, spec=spec, meta=m, opts=opts, mapping=mapping, points=points, fine=fine,
                    start=start, end=end, schema=schema, proof={}, period=period, clocks=clocks, marks=marks, elf=elf)
    native, stats_hash = evidence.stats(path, schema, end)
    require(all("request_state" in p for p in points), path, "every coarse point retains NPU buffer state")
    evidence.segments(points, native, spec["hz"], bypass)
    endpoint = evidence.endpoints(path, points, native, schema, end, cpu_page_count=len(mapping["cpu_pages"]))
    proof = evidence.receipt(path, stats_hash, probes_hash)
    status=evidence.load(path/"status.json")
    require(status["exit"]==0 and status["argv"]==argv and status["attempt"]==path.name and status["case"]==spec["case"] and
            status["started"]<=status["ended"],path,"verified actual attempt lifecycle")
    return dict(path=path, spec=spec, meta=m, opts=opts, mapping=mapping, points=points, fine=fine, native=native,
                start=start, end=end, schema=schema, proof=proof, period=period, clocks=clocks, marks=marks, elf=elf,
                quotas=quotas, endpoint=endpoint, binary_sha256=binary_sha,binary_verified=binary_verified,
                firmware_files_verified=len(elf))


def bank_cumulative(point):
    totals = [[0]*16 for _ in SOURCE_NAMES]
    for (name, rw, rank, bank), field in point["banks"].items():
        if name in SOURCE_NAMES and (name.startswith("npu") or rw == 0):
            totals[SOURCE_NAMES.index(name)][rank*8+bank] += field["scheduled"]
    return totals


def signal(bank0, bank1, a, b, coefficients):
    vectors = [[q-p for p, q in zip(old, new, strict=True)] for old, new in zip(bank0, bank1, strict=True)]
    amounts = [sum(row) for row in vectors]
    require(all(k >= 0 for values in vectors for k in values), b["tick"], "decreasing bank counters")
    overlaps = []
    waits, observations = [], []
    for i, (x, y) in enumerate(zip(a["cpu"], b["cpu"], strict=True)):
        row = []
        if min(amounts[i], *amounts[4:]) >= 32:
            for j in (4, 5):
                dot = sum(c*n for c, n in zip(vectors[i], vectors[j], strict=True))
                row.append(Fraction(dot, amounts[i]*amounts[j]))
        overlaps.append(row)
        n, w = [evidence.dvalue(x, y, k) for k in ("targets", "target_ticks")]
        target, wait = coefficients[i]
        observations.append([n,w])
        waits.append(Fraction(w*target, n*wait) if n>=32 else None)
    highest = max((r for row in overlaps for r in row), default=None)
    leader = max((i for i in range(4) if waits[i] is not None), key=lambda i: (waits[i],-i), default=-1)
    return dict(vectors=vectors, n=amounts, p_valid=sum(1<<i for i in range(4) if overlaps[i]),
                s_valid=sum(1<<i for i in range(4) if waits[i] is not None), leader=leader, R=overlaps,
                P=highest, S=waits[leader] if leader>=0 else None, Si=waits, observations=observations)


def exact_string(x):
    return "" if x is None else str(x)


def gate_controller(case, coefficients, forced=None):
    role, path = case["spec"]["role"], case["path"]
    rows = case["points"]
    initial = case["period"]
    n = len(rows)-1
    state, period = role == "RR40", initial
    epochs = {j: (period,state) for j in range(1,min(n,5)+1)}
    banks = [bank_cumulative(row) for row in rows]
    records, pulses = [], []
    logs = load_lines(path, "bank_decisions.jsonl")
    want = range(5,n)
    require([x["k"] for x in logs] == list(want), path, "each decision uses an elapsed window, no terminal decision")
    for k, original in zip(want, logs, strict=True):
        j = k+1
        sig = signal(banks[k-5], banks[k], rows[k-1], rows[k], coefficients)
        before, last = state, pulses[-1] if pulses else 0
        if role in ("P40", "PS40") or role == "Once40" and k == 5:
            if sig["P"] is not None:
                state = 20*sig["P"] > 17
        if forced is not None:
            state = j in forced
        high = sig["S"] is not None and 25*sig["S"] > 28
        same = bool(last and (last-6)//10 == (j-6)//10)
        close = bool(last and j-last < 5)
        cap = len(pulses)>=40
        reason = "disabled"
        if role == "PS40":
            reason = ("missing" if sig["S"] is None else "normal" if not high else "block" if same else
                      "spacing" if close else "cap" if cap else "pulse")
        pulse = reason == "pulse"
        expected = dict(k=k,j=j,t=k*100,prev_gate=int(before),prev_period=period,on=int(state),
                        period=initial+pulse, high=int(high), used=len(pulses), last=last, same=int(same),
                        close=int(close), cap=int(cap), reason=reason, pulse=int(pulse), **sig)
        for name, value in expected.items():
            if name in ("P", "S"):
                value = exact_string(value)
            elif name == "Si":
                value = [exact_string(x) for x in value]
            elif name == "R":
                value = [[exact_string(x) for x in each] for each in value]
            require(original.get(name) == value, path, "past-only decision vs original", j, name, original.get(name), value)
        period = initial+pulse
        epochs[j] = (period,state)
        if pulse:
            pulses.append(j)
        records.append(dict(case=case["spec"]["case"], k=k,j=j,decision_tick=rows[k]["tick"],
                            gate=int(state),was_gate=int(before), period=period,P=exact_string(sig["P"]),
                            S=exact_string(sig["S"]),p_valid=sig["p_valid"],s_valid=sig["s_valid"],
                            leading_cpu=sig["leader"],high=int(high),pulse=int(pulse),reason=reason))
    require(len(epochs) == n and n>=1, path, "one control state per effective window")
    return epochs, records


def window_delta(a,b):
    return evidence.gate_interval(a,b)


def actual_gate(case, control):
    """For each interval, check post-event issuing cadence with the queued slot retained."""
    path, start, end = (case[k] for k in ("path","start","end"))
    regular = case["spec"]["role"] in GATED
    bypass = case["spec"]["role"] == "U"
    fine = case["fine"]
    expected_times = [step for j in range(len(control)) for step in (
        [j*100+d for d in (0,4,20,24,40,44,60,64,80,84)] if regular else [j*100])]
    require([p["tick"] for p in fine] == [start+t*US for t in expected_times]+[end], path,
            "real composite gate and 100us boundaries")
    first_tick = start+(case["period"] - 50000%case["period"])*1000 if not bypass else 0
    require(fine[0]["gate"]["next_slot"] == first_tick, path, "physically queued first opportunity", first_tick)
    actions, totals, intervals = [], Counter(), []
    for a,b,t in zip(fine[:-1],fine[1:],expected_times,strict=True):
        old,new = a["gate"], b["gate"]
        j = t//100+1
        period,on = control[j]
        mask = (1<<((t//20)%2)) if on and t%20<4 else 0
        require(a["after"] == [mask,0] and a["after_period"] == period and not old["borrow"] and not new["borrow"],
                path, t, "executed interval mask and period", a["after"], a["after_period"], mask, period)
        first = old["next_slot"]
        require(bool(first) != bypass and (not first or first>a["tick"]), path, t, "scheduled slot not canceled or reissued")
        n = (b["tick"]-first)//(period*1000)+1 if first and first<=b["tick"] else 0
        next_slot = first+n*period*1000 if first else 0
        delta = window_delta(a,b)
        require(min(delta.values())>=0 and delta["slots"]==n and new["next_slot"]==next_slot and
                (new["period"],new["mask"]) == (period,mask), path,t,"actual slots (begin,end]",delta, n,next_slot)
        require(delta["slots"] == delta["grants"]+delta["natural_idle"]+delta["gate_idle"] and
                delta["slots"] == delta["natural_idle"]+sum(v for k,v in delta.items() if k.startswith("candidate")) and
                delta["grants"] == sum(delta[k] for k in ("grant0","grant1","grant_isp","grant_display")) and
                delta["gate_idle"] == delta["blocked0"]+delta["blocked1"] and not (delta["borrowed0"]+delta["borrowed1"]),
                path,t,"opportunity/candidate/actual grant identity",delta)
        for i in range(2):
            masked = bool(mask & (1<<i))
            require(delta[f"grant{i}"]==delta[f"candidate{i}"]-delta[f"blocked{i}"] and
                    delta[f"grant{i}" if masked else f"blocked{i}"]==0, path,t,i,"gate only removes an eligible NPU grant")
            if masked:
                totals[f"mask{i}_ps"]+=b["tick"]-a["tick"]
                totals[f"mask{i}_slots"]+=n
        require(all(delta["candidate_"+d] == delta["grant_"+d] for d in ("isp","display")), path,t,"video arbitration remains RT")
        if (old["period"],old["mask"]) != (period,mask):
            actions.append(dict(tick=a["tick"],next_slot=first,initial_period=old["period"],period=period,
                                initial_mask=old["mask"],mask=mask))
        totals["slots_at_boundary"] += int(bool(n) and next_slot-period*1000==b["tick"])
        totals.update(delta)
        intervals.append(dict(slice=j,t_us=t,start=a["tick"],end=b["tick"],mask=mask,period=period,first=first,next=next_slot,**delta))
    require(fine[-1]["after"] == [fine[-1]["gate"]["mask"],0] and fine[-1]["after_period"]==fine[-1]["gate"]["period"],
            path,"no action after ROI")
    evidence.EPOCH = start
    evidence.control_ledger(path, case["schema"], actions)
    return totals, intervals


def candidate_events(case, intervals, decisions):
    """Independently identify first observed losses/releases, rather than only programmed mask edges."""
    path = case["path"]
    schema = case["schema"]["gate"]
    blocked = {}
    by_window = {}
    by_time = {}
    for row in intervals:
        by_time[row["t_us"]] = row
        by_window.setdefault(row["slice"], row)
        if row["gate_idle"]:
            blocked.setdefault(row["slice"], row)

    def validate_event(pre,post,row,changed):
        a,b = [evidence.fields(schema,x) for x in (pre,post)]
        tick = b["tick"]
        require(row["start"]<tick<=row["end"] and a["next_slot"]==tick and
                (tick-row["first"])%(1000*row["period"])==0 and b["next_slot"]==tick+1000*row["period"] and
                a["period"]==b["period"]==row["period"] and a["mask"]==b["mask"]==row["mask"] and
                not (a["borrow"] or b["borrow"]) and all(b[k]-a[k]==int(k in changed) for k in evidence.GATE),
                path,"isolated physical opportunity",row,pre,post,changed)
        return tick

    first_block = {}
    source = load_lines(path,"first_block.jsonl")
    require([t//100+1 for t,*_ in source]==sorted(blocked), path,"first physical blocked event per affected window")
    for t,pre,post in source:
        j=t//100+1
        w = blocked[j]
        n = w["mask"].bit_length()-1
        first_block[j] = validate_event(pre,post,w,{"slots","gate_idle",f"blocked{n}",f"candidate{n}"})

    opening = load_lines(path,"openings.jsonl")
    require([j for j,*_ in opening] == list(by_window),path,"one actual opening trace per measured window")
    for j, slots in opening:
        w = by_window[j]
        require(len(slots)==(0 if case["spec"]["role"]=="U" else 4), path,j,"first actual opportunities")
        for i,item in enumerate(slots):
            row=evidence.fields(schema,item)
            tick=w["first"]+1000*w["period"]*i
            require(row["tick"]==tick and row["next_slot"]==tick+1000*w["period"] and
                    row["mask"]==w["mask"] and row["period"]==w["period"] and
                    row["slots"]==row["grants"]+row["natural_idle"]+row["gate_idle"], path,j,i,"actual opening sequence")

    flips = [(d["k"]*100,d["gate"]) for d in decisions if d["gate"]!=d["was_gate"]]
    releases = {}
    candidate_release = {}
    for (lo, on),(hi,_) in zip(flips,(flips+[((case["end"]-case["start"])//US,0)])[1:]):
        if on:
            continue
        for t in range(lo,hi,20):
            row = by_time[t]
            n=(t//20)%2
            if row[f"grant{n}"]:
                candidate_release[lo]=(row,n)
                break
    actual = load_lines(path,"first_release.jsonl")
    require([t for t,*_ in actual]==list(candidate_release),path,"release coincides with real would-be-blocked grant")
    for t,pre,post in actual:
        row,n = candidate_release[t]
        releases[t] = validate_event(pre,post,row,{"slots","grants",f"grant{n}",f"candidate{n}"})
    return first_block,releases


def service_and_markers(case):
    path, start, end = (case[k] for k in ("path","start","end"))
    if not evidence.raw_file(path,"cpu0_service.bin").is_file():
        return dict()
    all_pages = {pa//4096:i//1024 for i,pa in enumerate(case["mapping"]["cpu_pages"])}
    expected = Counter()
    banks = [bank_cumulative(p)[0] for p in case["points"]]
    for j,(a,b) in enumerate(zip(banks,banks[1:]),1):
        for i,(x,y) in enumerate(zip(a,b,strict=True)):
            if y-x:
                expected[j,i]=y-x
    rec = struct.Struct("<8Q")
    actual, total = Counter(), Counter()
    prev=-1
    first={}
    ticks=[row[2] for row in case["marks"]]
    version=case["spec"]["version"]
    with evidence.raw(path,"cpu0_service.bin") as handle:
        while chunk:=handle.read(rec.size*8192):
            require(not len(chunk)%rec.size,path,"full binary service records")
            for now,entry,column,data,pa,rank,bank,row in rec.iter_unpack(chunk):
                require(prev<=now and entry<=now<=column<=data and pa%64==0 and decode(pa)[:3]==(rank,bank,row),
                        path,"actual DDR service address and timing",now,entry,column,data,pa,rank,bank,row)
                prev=now
                if now<=start:
                    total["before_roi"]+=1
                    continue
                require(now<=end,path,"service after scheduled exit",now,end)
                j=(now-start-1)//STEP+1
                actual[j,rank*8+bank]+=1
                section=all_pages.get(pa//4096)
                total["other" if section is None else f"mapped{section}"]+=1
                leg=sum(t<now for t in ticks)
                target=leg%2 if version==4 else 0
                if section is not None:
                    if section==target:
                        if leg:
                            first.setdefault(leg,now)
                    else:
                        total["old_chain_service"]+=1
    require(actual==expected,path,"native CPU0 per-bank selected service versus binary trace",sum(actual.values()),sum(expected.values()))
    if version==3:
        require(not total["mapped1"],path,"v3 retains the same chain after both markers")
    if version==4 and ticks:
        require(set(first)==set(range(1,len(ticks)+1)),path,"real accesses to intended next chain after each marker",first)
    return dict(cpu0_mapped0=total["mapped0"],cpu0_mapped1=total["mapped1"],cpu0_unmapped=total["other"],
                earlier_chain_selections=total["old_chain_service"], first_target1_tick=first.get(1,""),
                first_target2_tick=first.get(2,""), cpu0_selection_count=sum(actual.values()))


def old_case_spec(spec,path,role=None):
    role = role or spec["role"]
    mode = {"U":"cpu-only", "F40":"fixed40", "F42":"fixed42"}.get(role,role.lower())
    return {**spec, "case":path.parent.name,"role":role,"mode":mode,"kind":"main"}


def path_from_reference(spec):
    field = spec.get("reference","")
    if field:
        path=(BATCH/field).resolve()
        require(any(path.is_relative_to(old) for old in (OLD54,OLD55)),spec["case"],"unexpected historical root",path)
        return path
    return None


def shift_plan(case, baseline, coefficients, cache):
    spec = case["spec"]
    old = path_from_reference(spec) or choose_attempt(OLD55,spec["layout"]+"-P40")
    require(old and old.is_dir(), case["path"],"original P40 coverage table absent")
    require(old.parent.name==spec["layout"]+"-P40",case["path"],"correct corresponding (own-scene) old P40")
    if old not in cache:
        historic=read_case(old,old_case_spec(spec,old,"P40"))
        declared,_=gate_controller(historic,coefficients)
        seen={j: historic["points"][j-1]["after"][0] != 0 for j in range(1,401)}
        require(seen=={j:on for j,(_,on) in declared.items()},old,"P40 archived real opening mask matches its declared state")
        score,parts=progress_counts(historic,baseline,declared)
        phases=region_stats(historic,parts)
        cache[old]=(seen,historic["proof"]["stats.txt"][1],[snapshot_signature(p) for p in historic["points"]],score,phases)
    seen, source_sha, old_points, old_score, old_phases=cache[old]
    seq = [seen[j] for j in range(6,401)]
    shift = int(spec["role"].removeprefix("shift"))
    target=[seq[(i-shift)%len(seq)] for i in range(len(seq))]
    chosen={j for j,on in enumerate(target,6) if on}
    raw=case["opts"].get("pm-windows")
    actual = [] if raw == "none" else [int(x) for x in raw.split(",")]
    require(actual == sorted(chosen) and sum(seq)==sum(target),case["path"],"actual fixed rotation preserves exposure",old,shift)
    def exposure(bits):
        cuts = []
        for j, on in enumerate(bits,6):
            if on:
                cuts.extend(((j-1)*5 + s)%2 for s in range(5))
        return [4*cuts.count(i) for i in range(2)]
    old_time, new_time = exposure(seq), exposure(target)
    common=next((j-1 for j,(a,b) in enumerate(zip(seq,target,strict=True),6) if a!=b),400)
    for j,(point,old_hash) in enumerate(zip(case["points"][:common+1],old_points[:common+1],strict=True)):
        require(snapshot_signature(point)==old_hash,case["path"],old,j,"same physical state up to first shifted-action divergence")
    # The 395-window circular boundary is odd, so equal total time need not imply equal per-device time.
    return chosen,dict(case=spec["case"],source=old.parent.name,source_stats_sha256=source_sha,shift_windows=shift,
                       source_window_count=sum(seq),new_window_count=sum(target),original_prefix_windows=common,
                       same_mask_windows=sum(a==b for a,b in zip(seq,target,strict=True)),
                       source_mask0_us=old_time[0],source_mask1_us=old_time[1],new_mask0_us=new_time[0],new_mask1_us=new_time[1],
                       source_low=old_score["low_slices"],source_hot_low=sum(r["low_windows"] for r in old_phases if r["chain_class"]!="B"),
                       source_npu0_tiles=old_score["npu0_tiles"], source_npu1_tiles=old_score["npu1_tiles"],
                       source_npu_grants=old_score["npu0_new"]+old_score["npu1_new"],source_pass40=old_score["pass40"],
                       source_gate_bits="00000"+"".join("1" if x else "0" for x in seq),
                       planned_gate_bits="00000"+"".join("1" if x else "0" for x in target))


def compare_snapshot_rows(a,b):
    names=("tick","gate","cpu","source","banks","evict","npu","stream","header","request_state","after","after_period")
    return [name for name in names if a.get(name)!=b.get(name)]


def snapshot_signature(p):
    order=[]
    for name in ("tick","gate","cpu","source","banks","evict","npu","stream","header","request_state"):
        value=p.get(name)
        if name in ("source","banks","evict"):
            value=list(sorted(value.items()))
        order.append(value)
    return fingerprint(order)


def compare_reference(case, path):
    reference = read_case(path,old_case_spec(case["spec"],path))
    a,b = case["points"],reference["points"]
    require(case["mapping"]==reference["mapping"], case["path"],path,"old and new effective physical addresses match")
    require(case["clocks"]==reference["clocks"] and case["marks"]==reference["marks"],case["path"],path,
            "old and new actual CPU phase and chain marks match")
    require(case["meta"]["workbegin_ticks"]==reference["meta"]["workbegin_ticks"],case["path"],path,"same initial software phase")
    for j,(lhs,rhs) in enumerate(zip(a,b,strict=True)):
        delta=compare_snapshot_rows(lhs,rhs)
        require(not delta,case["path"],path,j,"endpoint/100us historical mismatch",delta)
    changes=case["native"]!=reference["native"]
    if changes:
        for tick,now in case["native"].items():
            old=reference["native"].get(tick,{})
            if now!=old:
                require(False,case["path"],path,tick,"historical native mismatch",[(k,now.get(k),old.get(k)) for k in now.keys()|old.keys()
                                                                                     if now.get(k)!=old.get(k)][:10])
    require(case["fine"]==reference["fine"],case["path"],path,"old and new actual fine gate state and slots match")
    return dict(case=case["spec"]["case"],reference=path.parent.name,attempt=path.name,coarse_points=len(a),
                native_windows=len(case["native"]),fine_points=len(case["fine"]),page_tables_match=1,phase_marks_match=1,
                stats_sha256=reference["proof"]["stats.txt"][1],matches=1)


def paired_baseline(case, baseline):
    src, src_u = case["path"], baseline["path"]
    require((case["start"],case["end"],case["mapping"],case["spec"]["hz"])==
            (baseline["start"],baseline["end"],baseline["mapping"],baseline["spec"]["hz"]),src,src_u,"paired identical inputs and ROI")
    a,b=case["meta"],baseline["meta"]
    same_files=a["binaries"]==b["binaries"]
    a_sha=[case["elf"].get(t) for t in a["binaries"]]
    b_sha=[baseline["elf"].get(t) for t in b["binaries"]]
    require(a["workbegin_ticks"]==b["workbegin_ticks"] and (same_files or all(a_sha) and a_sha==b_sha),
            src,src_u,"same effective executable files or hashes and pre-warmup workbegin")
    marks=lambda run: ([r[1] for r in run["marks"]],{k:[t for t,_ in v] for k,v in run["clocks"].items()})
    require(marks(case)==marks(baseline),src,src_u,"same nominal workload boundaries; actual timing audited separately")
    for q in baseline["points"]:
        require(q["gate"]["slots"]==0 and all(v["new"]==0 for v in (*q["npu"],*q["stream"])),src_u,
                "CPU-only turns off all four sources",q["tick"])


def progress_counts(case, baseline, control):
    path=case["path"]
    base = baseline or case
    paired_baseline(case,base)
    lhs, rhs = case["points"], base["points"]
    totals=Counter()
    out=[]
    ratio_min=Fraction(1)
    low=[]
    streak=longest=0
    for j,(a,b,u,v) in enumerate(zip(lhs,lhs[1:],rhs,rhs[1:]),1):
        row=dict(case=case["spec"]["case"],slice=j,begin_tick=a["tick"],end_tick=b["tick"],
                 period=control[j][0],gate_on=int(control[j][1]),snapshot_sha256=snapshot_signature(b))
        bit=0
        for i in range(4):
            inc={field:evidence.dvalue(a["cpu"][i],b["cpu"][i],field) for field in evidence.CPU}
            uinc={field:evidence.dvalue(u["cpu"][i],v["cpu"][i],field) for field in ("inst","cycles")}
            require(min(inc["inst"],inc["cycles"],uinc["inst"],uinc["cycles"])>0,path,j,i,"four active CPU workloads")
            row.update({f"cpu{i}_{name}":num for name,num in inc.items()})
            row.update({f"u_cpu{i}_{name}":num for name,num in uinc.items()})
            for name in ("inst","cycles"):
                totals[f"cpu{i}_{name}"]+=inc[name]
                totals[f"u_cpu{i}_{name}"]+=uinc[name]
            lhs_num=inc["inst"]*uinc["cycles"]
            rhs_num=uinc["inst"]*inc["cycles"]
            ratio=Fraction(lhs_num,rhs_num)
            ratio_min=min(ratio_min,ratio) if j>1 or i else ratio
            row[f"cpu{i}_ratio"]=exact_string(ratio)
            if 10*lhs_num<9*rhs_num:
                bit|=1<<i
                totals[f"cpu{i}_low"]+=1
            totals["equal_90_core_slices"]+=int(10*lhs_num==9*rhs_num)
        row["low_mask"]=format(bit,"x")
        low.append(bit)
        streak=streak+1 if bit else 0
        longest=max(streak,longest)
        delta=window_delta(a,b)
        row.update(delta)
        for i,name in enumerate(("npu0","npu1","isp","display")):
            old,new=(x["npu" if i<2 else "stream"][i%2] for x in (a,b))
            d=[y-x for x,y in zip(evidence.transfer(old,i),evidence.transfer(new,i),strict=True)]
            for field,val in zip(("new","accepted","returned","rejected","retried","inflight_delta","pending_delta"),d,strict=True):
                row[f"{name}_{field}"]=val
                totals[f"{name}_{field}"]+=val
            if i<2:
                tile=evidence.dvalue(old,new,"complete_lifetime")
                row[f"{name}_tiles"]=tile
                row[f"{name}_unfinished_credit_delta"]=d[0]-20*tile
                totals[f"{name}_tiles"]+=tile
            else:
                for field,key in (("due","raster"),("delivered","delivered"),("loss", "overflow" if i==2 else "underflow")):
                    value=evidence.dvalue(old,new,key)
                    row[f"{name}_{field}"]=value
                    totals[f"{name}_{field}"]+=value
        out.append(row)
    ratios={}
    for i in range(4):
        n,d=(totals[f"cpu{i}_inst"]*totals[f"u_cpu{i}_cycles"],totals[f"cpu{i}_cycles"]*totals[f"u_cpu{i}_inst"])
        ratios[i]=Fraction(n,d)
        totals[f"cpu{i}_ratio"]=exact_string(ratios[i])
        totals[f"cpu{i}_low"]+=0
    low_count=sum(bool(m) for m in low)
    cpu_pass=min(ratios.values())>=Fraction(9,10)
    video_pass=not (totals["isp_loss"] or totals["display_loss"])
    joint=cpu_pass and video_pass
    for i,dev in enumerate(case["endpoint"]):
        require(dev["tiles"]==totals[f"npu{i}_tiles"] and dev["new"]==totals[f"npu{i}_new"],path,i,"NPU endpoint and delta totals")
        for k in ("max_gap_ps","unfinished_credit_delta","input_partial_delta"):
            totals[f"npu{i}_{k}"]=dev[k]
    return dict(totals, low_mask="".join(format(v,"x") for v in low),low_slices=low_count,
                low_core_slices=sum(v.bit_count() for v in low), longest_low=longest,
                worst_slice_ratio=exact_string(ratio_min), min_ipc=exact_string(min(ratios.values())),
                cpu_pass=int(cpu_pass),video_pass=int(video_pass), pass20=int(joint and low_count<=20),
                pass40=int(joint and low_count<=40),pass80=int(joint and low_count<=80),pass_unlimited=int(joint)),out


def transition_summary(case, control, decisions, blocks, releases, windows):
    marks=case["marks"]
    if not marks:
        return []
    spec=case["spec"]
    places=spec["layout"].split("-")
    states=[places[1],places[-1],places[1]] if spec["version"]==4 else [places[1]]*3
    flips=[(d["decision_tick"],bool(d["gate"])) for d in decisions if d["gate"]!=d["was_gate"]]
    out=[]
    for i,(code,target,t0,error) in enumerate(marks):
        right=marks[i+1][2] if i+1<len(marks) else case["end"]+1
        need_on=states[i+1]!="B"
        j=(t0-case["start"]-1)//STEP+1
        t1=t2=t3=None
        if states[i]==states[i+1]:
            outcome="same_class"
        elif spec["role"] not in ("P40","PS40"):
            outcome="other_role"
        elif control[j][1]==need_on:
            outcome="already_in_state"
        else:
            t1=next((t for t,on in flips if t0<=t<right and on==need_on),None)
            outcome="no_target_decision"
            if t1 is not None:
                upper=next((t for t,on in flips if t1<t<right and on!=need_on),right)
                selected=(min((t for t in blocks.values() if t1<t<upper),default=None) if need_on
                          else releases.get((t1-case["start"])//US))
                if selected is not None and t1<selected<upper:
                    t2=selected
                outcome="effective" if t2 else "no_affected_opportunity"
        segment=[w for w in windows if t0<w["end_tick"]<right]
        low=[w["low_mask"]!="0" for w in segment]
        first_low=next((idx for idx,is_low in enumerate(low) if is_low), None)
        if first_low is not None:
            recovered=next((n for n in range(first_low+1,len(low)-2) if not any(low[n:n+3])),None)
            if recovered is not None:
                t3=segment[recovered+2]["end_tick"]
        out.append(dict(case=spec["case"],code=code,from_state=states[i],to_state=states[i+1],target_tick=target,
                        t0=t0,t1=t1,t2=t2,t3=t3,late_ps=error,decision_lag_ps=t1-t0 if t1 else "",
                        effect_lag_ps=t2-t0 if t2 else "",outcome=outcome,already_recovered_before_effect=int(bool(t2 and t3 and t3<t2)),
                        includes_straddling_window=int((t0-case["start"])%STEP!=0), switch_window=j,
                        first10_low=sum(low[:10]),first10_windows=len(low[:10]),phase_low=sum(low),phase_windows=len(low),
                        first_low_tick=segment[first_low]["end_tick"] if first_low is not None else "",
                        recovery=("no_low_window" if first_low is None else "recovered" if t3 else "not_recovered")))
    return out


def region_stats(case,windows):
    tokens=case["spec"]["layout"].split("-")
    edge=[m[2] for m in case["marks"]]
    seq=([tokens[1],tokens[-1],tokens[1]] if case["spec"]["version"]==4 else [tokens[1]]*3) if edge else [tokens[0]]
    totals=[Counter() for _ in range(len(edge)+1)]
    longest=[0]*len(totals)
    streak=[0]*len(totals)
    for row in windows:
        stage=sum(m<=row["end_tick"] for m in edge)
        c=totals[stage]
        c["windows"]+=1
        c["straddling_windows"]+=int(any(row["begin_tick"]<m<=row["end_tick"] for m in edge))
        c["gate_windows"]+=row["gate_on"]
        low=row["low_mask"]!="0"
        c["low_windows"]+=int(low)
        streak[stage]=streak[stage]+1 if low else 0
        longest[stage]=max(longest[stage],streak[stage])
        for key in ("npu0_tiles","npu1_tiles","npu0_new","npu1_new","isp_loss","display_loss","cpu0_inst","u_cpu0_inst"):
            c[key]+=row[key]
    return [dict(case=case["spec"]["case"],stage=i+1,chain_class=seq[i],begin_tick=([case["start"]]+edge)[i],
                 end_tick=(edge+[case["end"]])[i],longest_low=longest[i],**counter) for i,counter in enumerate(totals)]


def audit_one(spec,path,baseline,coefficients,cache):
    case=read_case(path,spec)
    forced=shift=None
    if spec["role"].startswith("shift"):
        forced,shift=shift_plan(case,baseline,coefficients,cache)
    control,decisions=gate_controller(case,coefficients,forced)
    totals,intervals=actual_gate(case,control)
    blocks,releases=candidate_events(case,intervals,decisions)
    scores,windows=progress_counts(case,baseline,control)
    for i,name in enumerate(("npu0","npu1","isp","display")):
        slot_name=("grant0","grant1","grant_isp","grant_display")[i]
        require(scores[f"{name}_new"]==totals[slot_name],path,name,"all-start/finish arbitration counter agreement")
    service=service_and_markers(case)
    require(service,path,"new archive contains actual CPU0 trace required by 5.6")
    transition=transition_summary(case,control,decisions,blocks,releases,windows)
    regions=region_stats(case,windows)
    for row in windows:
        j=row["slice"]
        row["first_block_tick"]=blocks.get(j,"")
        row["first_release_tick"]=releases.get((j-1)*100,"")
    hist=path_from_reference(spec)
    regression=None
    if spec["group"]=="A" and spec["version"] in (1,4):
        require(hist and hist.is_dir(),path,"both A endpoint regressions required")
    if hist and spec["group"]!="B":
        regression=compare_reference(case,hist)
    controls=dict(gate_windows=sum(int(on) for _,on in control.values()),
                  gate_changes=sum(d["gate"]!=d["was_gate"] for d in decisions),
                  pulses=sum(d["pulse"] for d in decisions),highs=sum(d["high"] for d in decisions),
                  budget_rejected=sum(d["reason"] in {"block","spacing","cap"} for d in decisions),
                  gate_bits="".join(str(int(on)) for _,on in control.values()),
                  periods="|".join(str(p) for p,_ in control.values()))
    count_fields={k:totals[k] for k in (*evidence.GATE,"mask0_ps","mask1_ps","mask0_slots","mask1_slots","slots_at_boundary")}
    summary=dict(case=spec["case"],group=spec["group"],role=spec["role"],input=spec["input"],base_case=spec["base_case"],
                 attempt=path.name,epoch_ms=spec["epoch_ms"],hz=spec["hz"],seed=spec["seed"],layout=spec["layout"],
                 version=spec["version"],windows=len(windows),first1_us=spec["first1_us"],first3_us=spec["first3_us"],
                 stats_sha256=case["proof"]["stats.txt"][1],command_sha256=case["proof"]["command.txt"][1],
                 mapping_sha256=case["proof"].get("mapping.json",[0,""])[1],
                 startup_sha256=snapshot_signature(case["points"][0]),firmware_files_verified=case["firmware_files_verified"],
                 binary_sha256=case["binary_sha256"],binary_verified=case["binary_verified"],
                 checked_cfg=1,checked_controller=1,checked_requests=1,native_windows=len(case["native"]),
                 **scores,**count_fields,**controls,**service)
    if shift:
        require(controls["gate_bits"]==shift["planned_gate_bits"] and
                [totals[f"mask{i}_ps"]//US for i in (0,1)]==[shift["new_mask0_us"],shift["new_mask1_us"]],
                path,"executed shifted gate exposure vs planned",shift)
        shift.update(new_low=scores["low_slices"],new_hot_low=sum(r["low_windows"] for r in regions if r["chain_class"]!="B"),
                     new_npu0_tiles=scores["npu0_tiles"],new_npu1_tiles=scores["npu1_tiles"],new_pass40=scores["pass40"],
                     new_npu_grants=totals["grant0"]+totals["grant1"])
        shift["grant_difference_over_1pct"]=int(100*abs(shift["new_npu_grants"]-shift["source_npu_grants"])>shift["source_npu_grants"])
    return dict(summary=summary,windows=windows,decisions=decisions,transition=transition,regions=regions,shift=shift,regression=regression)


def roster(manifest):
    rows=[expected_spec(r) for r in csv_read(manifest) if r["kind"]=="main"]
    indexed={r["case"]:r for r in rows}
    require(len(rows)==len(indexed),manifest,"duplicate cases")
    if len(rows)==244:
        require(Counter(r["group"] for r in rows)=={"A":24,"B":8,"C":100,"D":112},manifest,"registered full matrix counts")
    for label,minimum,roles in (("A",3,{"U","F40","P40"}),("B",2,{"shift100","shift198"}),
                               ("C",5,{"U","F40","F42","P40","PS40"}),("D",7,{"U","F40","F42","RR40","Once40","P40","PS40"})):
        for tag in {z["input"] for z in rows if z["group"]==label}:
            points=[z for z in rows if z["group"]==label and z["input"]==tag]
            if len(points)==minimum:
                require({z["role"] for z in points}==roles,manifest,tag,"enrolled per-input roles")
    return indexed


def read_base(spec,index):
    base_name=spec["base_case"]
    if spec["group"]=="B":
        path=choose_attempt(OLD55,base_name)
        require(path,spec["case"],base_name,"archived B baseline")
        return read_case(path,old_case_spec(spec,path,"U"))
    require(base_name in index and index[base_name]["role"]=="U",spec["case"],base_name,"matching U in roster")
    path=choose_attempt(BATCH,base_name)
    return read_case(path,index[base_name]) if path else None


def save_result(out,result,receipt_digest,program_digest):
    for name in ("windows","decisions","transition","regions"):
        csv_write(out/(name+".csv"),result[name])
    for name in ("summary","shift","regression"):
        if result[name]:
            csv_write(out/(name+".csv"),[result[name]])
    small={k:result[k] for k in ("summary","shift","regression","transition","regions")}
    small.update(receipt_hash=receipt_digest,audit_fingerprint=program_digest,window_table=(out/"windows.csv").relative_to(HERE).as_posix())
    tmp=out/"audit.tmp"
    tmp.write_text(json.dumps(small,ensure_ascii=True,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    tmp.replace(out/"audit.json")
    return small


def work(item):
    rows,index,coefficients,repeat,program_digest=item
    successes, errors, pending = [], [], []
    baseline=None
    cache={}
    for spec in rows:
        name=spec["case"]
        path=choose_attempt(BATCH,name)
        if not path:
            pending.append(dict(case=name,status="NO_VERIFIED_ATTEMPT"))
            continue
        attempt=OUTPUT/name/path.name
        attempt.mkdir(parents=True,exist_ok=True)
        digest=evidence.hash_file(path/"receipt.json")[1]
        prior=attempt/"audit.json"
        if prior.is_file() and not repeat:
            old=evidence.load(prior)
            if old["receipt_hash"]==digest and old["audit_fingerprint"]==program_digest:
                successes.append(old)
                print("CACHED",name,flush=True)
                continue
        out = attempt
        if prior.exists() or (attempt/"failure.txt").exists():
            num=1
            while (attempt/f"check-{num:03d}").exists():
                num+=1
            out=attempt/f"check-{num:03d}"
            out.mkdir()
        try:
            if baseline is None and spec["role"]!="U":
                baseline=read_base(spec,index)
                if baseline is None:
                    pending.append(dict(case=name,status="NO_VERIFIED_BASELINE"))
                    continue
            result=audit_one(spec,path,baseline,coefficients,cache)
            stored=save_result(out,result,digest,program_digest)
            if out != attempt:
                tmp=attempt/"audit.tmp"
                tmp.write_text(json.dumps(stored,ensure_ascii=True,indent=2,sort_keys=True)+"\n",encoding="utf-8")
                tmp.replace(prior)
            successes.append(stored)
            print("PASS",name,path.name,flush=True)
        except Exception as exc:
            (out/"failure.txt").write_text(traceback.format_exc(),encoding="utf-8")
            errors.append(dict(case=name,status="AUDIT_FAILURE",detail=str(exc),review_path=out.relative_to(HERE).as_posix()))
            print("FAIL",name,str(exc)[:1000],flush=True)
    return successes,errors,pending


def aggregate(name,rows):
    if not rows:
        return
    header=list(dict.fromkeys(k for r in rows for k in r))
    csv_write(OUTPUT/(name+".csv"),rows,header)


def phase_prefix_and_common(all_success):
    pairs, comparisons, errors = [], [], []
    strata={}
    for result in all_success:
        s=result["summary"]
        if s["role"]!="U":
            strata.setdefault((s["group"],s["input"]),[]).append(result)
    for (group,inp),runs in strata.items():
        if len(runs)<2:
            continue
        windows={r["summary"]["role"]:csv_read(HERE/r["window_table"]) for r in runs}
        for ra,rb in combinations(runs,2):
            a,b=ra["summary"],rb["summary"]
            x,y=windows[a["role"]],windows[b["role"]]
            compare=zip(x,y,strict=True)
            first=None
            kept=0
            # F42 uses 42 cycles from device warmup, other mixed roles use 40.
            # Their periods diverge 50 us before the first measured snapshot.
            pa,pb=(int(ww[0]["period"]) for ww in (x,y))
            require((pa,pb)==tuple(42 if z["role"]=="F42" else 40 for z in (a,b)),inp,"initial periods from controlled traces")
            same_warm=pa==pb
            raw_start_diff=int(a["startup_sha256"]!=b["startup_sha256"])
            if not same_warm:
                require(raw_start_diff and 50000%pa!=50000%pb,inp,"distinct actual pre-ROI clocks")
            start_bad=int(same_warm and raw_start_diff)
            first_bad=0 if start_bad else None
            bad=start_bad
            for j,(wx,wy) in enumerate(compare,1):
                if (wx["period"],wx["gate_on"])!=(wy["period"],wy["gate_on"]):
                    first=j
                    break
                unequal=wx["snapshot_sha256"]!=wy["snapshot_sha256"]
                bad+=int(unequal)
                if unequal and first_bad is None:
                    first_bad=j
                kept+=1
            pairs.append(dict(group=group,input=inp,case=a["case"],compared_to=b["case"],
                              same_warmup=int(same_warm),warm_period_a=pa,warm_period_b=pb,raw_startup_different=raw_start_diff,
                              first_different_action_window=first,matching_action_prefix_windows=kept,
                              queued_and_native_snapshot_mismatches=bad,first_mismatch_window=first_bad,
                              all_controls_same=int(first is None),matches=int(not bad)))
            if bad:
                errors.append(dict(case=a["case"],status="PREFIX_MISMATCH",detail=f"{b['case']} window {first_bad}",review_path="output/prefix.csv"))
            total_a=a["npu0_tiles"]+a["npu1_tiles"]
            total_b=b["npu0_tiles"]+b["npu1_tiles"]
            both=a["pass40"] and b["pass40"]
            grants_a=a["grant0"]+a["grant1"]
            grants_b=b["grant0"]+b["grant1"]
            comparisons.append(dict(group=group,input=inp,case=a["case"],compared_to=b["case"],
                                    pass40_a=a["pass40"],pass40_b=b["pass40"],common_pass40=int(both),
                                    tiles_a=total_a,tiles_b=total_b,
                                    tiles_delta_if_common=total_a-total_b if both else "",
                                    tile_ratio_if_common=str(Fraction(total_a,total_b)) if both and total_b else "",
                                    a_npu_grants=grants_a,b_npu_grants=grants_b,grants_delta=grants_a-grants_b,
                                    low_difference=a["low_slices"]-b["low_slices"],
                                    mask0_us_a=a["mask0_ps"]//US,mask1_us_a=a["mask1_ps"]//US,
                                    mask0_us_b=b["mask0_ps"]//US,mask1_us_b=b["mask1_ps"]//US))
    aggregate("prefix",pairs)
    aggregate("paired_results",comparisons)
    return errors


def verified_seed_probe():
    """Recompute the actual exported RV64 ring order. No toolchain or guest run."""
    labels= {"g":0x69da093c113d3b73,"h":0x69da093c113d3bc7}
    rows=[]
    for seed,key in labels.items():
        indices=list(range(65536))
        value=key
        wrap=(1<<64)-1
        for i in range(len(indices)-1,0,-1):
            value ^= (value<<13)&wrap
            value ^= value>>7
            value ^= (value<<17)&wrap
            j=value%(i+1)
            indices[i],indices[j]=indices[j],indices[i]
        expected=struct.pack("<65536I",*indices)
        historic=BATCH/"engineering"/"expected"/f"{seed}-chain.u32le"
        require(historic.read_bytes()==expected,seed,"unsigned xorshift64/Fisher-Yates independent full permutation")
        for kind in ("O","SH","dual"):
            probe_root=BATCH/"probe_runs"/f"{seed}-{kind}"
            valid=[]
            for folder in sorted(probe_root.glob("attempt-*")):
                if (folder/"audit.json").is_file() and (folder/"status.json").is_file():
                    status=evidence.load(folder/"status.json")
                    if status.get("exit")==0 and status.get("accepted")==1:
                        valid.append((folder,status))
            if not valid:
                continue
            folder,status=valid[-1]
            receipt=evidence.load(folder/"probe_exit.json")
            require(receipt["code"]==0 and receipt["kind"]==kind and receipt["selector"]==0,folder,"actual RV64 probe completion")
            require(evidence.hash_file(folder/"command.txt")[1]==status["command_sha256"],folder,"probe command integrity")
            probe_bin=BATCH/"engineering"/"bin"/f"{seed}-{kind}-probe"
            require(evidence.hash_file(probe_bin)[1]==receipt["binary_sha256"]==status["binary_sha256"],folder,"actual exporter ABI ELF")
            observed=(folder/"observed-chain.bin").read_bytes()
            if kind=="dual":
                require(observed[:24]==struct.pack("<3Q",0,40000000,60000000),folder,"dual chain selector and absolute switch schedules")
                pulled=observed[24:]
            else:
                pulled=observed
            count=2 if kind=="dual" else 1
            require(pulled==expected*count,folder,"actual exported chain order for all 65536 nodes on each track")
            rows.append(dict(seed=seed,program=kind,case=status["case"],attempt=folder.name,
                             chain_count=count,nodes=len(indices),seed_hex=hex(key),
                             observed_file_sha256=hashlib.sha256(observed).hexdigest(),
                             expected_and_observed_chain_sha256=hashlib.sha256(expected).hexdigest(),
                             first256_sha256=hashlib.sha256(expected[:1024]).hexdigest(),matches=1))
    aggregate("seed_probe",rows)
    return rows


def main():
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--manifest",type=Path,default=BATCH/"manifest.csv")
    arg.add_argument("--case",action="append",default=[],help="repeat to select multiple cases")
    arg.add_argument("--groups",default="ABCD",help="choose group letters, for example AB")
    arg.add_argument("--jobs",type=int,default=2)
    arg.add_argument("--allow-pending",action="store_true")
    arg.add_argument("--repeat",action="store_true",help="verify input again and keep previous audit attempts")
    cli=arg.parse_args()
    require(1<=cli.jobs<=8,cli.jobs,"audit job count")
    index=roster(cli.manifest)
    require(all(name in index for name in cli.case),"requested case absent from actual manifest",cli.case)
    groups={}
    for spec in index.values():
        if spec["group"] in cli.groups and (not cli.case or spec["case"] in cli.case):
            groups.setdefault((spec["group"],spec["input"]),[]).append(spec)
    OUTPUT.mkdir(exist_ok=True)
    coefficients,cal=raw_calibration.calibration(True)
    frozen=csv_read(BATCH/"upstream"/"calibration.csv")
    require(coefficients==[(int(r["targets"]),int(r["wait"])) for r in frozen],"frozen 5.6 control calibration coefficients")
    digest=fingerprint([(p.name,evidence.hash_file(p)[1]) for p in sorted(HERE.glob("*.py"))]+[("calibration",coefficients)])
    csv_write(OUTPUT/"calibration.csv",cal)
    args=[(specs,index,coefficients,cli.repeat,digest) for specs in groups.values()]
    all_errors,all_pending=[],[]
    with ProcessPoolExecutor(max_workers=cli.jobs) as pool:
        for _,errors,pending in pool.map(work,args):
            all_errors+=errors
            all_pending+=pending
    all_success=[]
    for spec in index.values():
        path=choose_attempt(BATCH,spec["case"])
        if path:
            report=OUTPUT/spec["case"]/path.name/"audit.json"
            if report.is_file():
                obj=evidence.load(report)
                if obj.get("audit_fingerprint")==digest:
                    all_success.append(obj)
    aggregate("summary",[r["summary"] for r in all_success])
    aggregate("shift",[r["shift"] for r in all_success if r["shift"]])
    aggregate("regression",[r["regression"] for r in all_success if r["regression"]])
    aggregate("transitions",[t for r in all_success for t in r["transition"]])
    aggregate("regions",[t for r in all_success for t in r["regions"]])
    all_errors+=phase_prefix_and_common(all_success)
    if any(group in cli.groups for group in "CD"):
        seeds=verified_seed_probe()
        if len(seeds)!=6:
            all_pending.append(dict(case="holdout-seed-probes",status=f"RV64_PROBES_VERIFIED_{len(seeds)}_OF_6"))
    tag = cli.groups + ("-"+fingerprint(cli.case)[:12] if cli.case else "")
    csv_write(OUTPUT/f"failure-{tag}.csv",all_errors,["case","status","detail","review_path"])
    csv_write(OUTPUT/f"pending-{tag}.csv",all_pending,["case","status"])
    print(f"SOC56 verified={len(all_success)} selected={sum(map(len,groups.values()))} failed={len(all_errors)} pending={len(all_pending)}",flush=True)
    return int(bool(all_errors or (all_pending and not cli.allow_pending)))


if __name__ == "__main__":
    raise SystemExit(main())
