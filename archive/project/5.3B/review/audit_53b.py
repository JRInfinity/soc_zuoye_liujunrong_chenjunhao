#!/usr/bin/env python3
"""Read-only 5.3B verification against native statistics and passive snapshots."""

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
import traceback

import core52 as raw


HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
PROJECT = BATCH.parent
SOURCE = PROJECT/"5.1-5.2"
OLDER = PROJECT/"4.4C"
EPOCH = raw.EPOCH
END = raw.END
STEP = raw.STEP
CPU_NAMES = [f"cpu{i}.data" for i in range(4)]
NPU_NAMES = [f"npu{i}" for i in range(2)]
B1 = (64, 128, 256, 384, 512)
B2 = (1024, 768, 512, 256, 0)
STATS = "stats.txt"
PREDICT = Fraction(1, 4)
ALIAS = {"B128_128":"SDn", "B1024_000":"HDn"}
OUT = HERE/"cases"


def checked(ok, *notes):
    if not ok:
        raise ValueError(notes)


def pair_name(b0, b1):
    return f"B{b0:03d}_{b1:03d}"


def expected_cases():
    lines = {}
    for name, settings, modes in (
        ("B1", [(v,v) for v in B1], ("cpu-only","fixed28","fixed36","fixed40","fixed42")),
        ("B2", [(v,1024-v) for v in B2], ("cpu-only","fixed40","one0","one1","alt")),
    ):
        for b0,b1 in settings:
            layout = pair_name(b0,b1)
            for mode in modes:
                case=f"e75{layout}-{mode}"
                if case in lines:
                    lines[case]["groups"].append(name)
                    continue
                lines[case]=dict(case=case,layout=layout,b0=b0,b1=b1,mode=mode,groups=[name],
                                 baseline=f"e75{layout}-cpu-only")
    checked(len(lines)==48 and sum(len(r["groups"]) for r in lines.values())==50,"frozen physical/role count")
    return lines


def protected(path):
    checked(path.resolve().is_relative_to(HERE.resolve()),"write outside review",path)
    return path


def csv_file(path, rows, header=None):
    values=list(rows)
    fields=header or list(values[0])
    path=protected(path)
    temp=path.with_name(path.name+".tmp")
    with temp.open("w",encoding="utf-8",newline="") as output:
        w=csv.DictWriter(output,fields,lineterminator="\n")
        w.writeheader()
        w.writerows(values)
    temp.replace(path)


def json_file(path, value):
    path=protected(path)
    temp=path.with_name(path.name+".tmp")
    temp.write_text(json.dumps(value,ensure_ascii=False,separators=(",",":"),sort_keys=True)+"\n",encoding="utf-8")
    temp.replace(path)


def tagged_attempt(root, case):
    root=root/"runs"/case
    for attempt in sorted(root.glob("attempt-*"),reverse=True):
        receipt=attempt/"receipt.json"
        if receipt.is_file():
            meta=raw.load(receipt)
            if meta["exit"]==0 and meta["archive"]=="verified":
                return attempt
    return None


def read_mapping(path):
    m=raw.load(path/"mapping.json")
    checked(len(m["cpu_pages"])==1024,path,"4MiB CPU working-set map")
    return m


def decode(addr):
    return (addr>>16)&1, (addr>>13)&7, addr>>17, addr&8191


def quotas(p,q):
    rest=1024-p-q
    checked(rest>=0,p,q)
    return [p,q,*(rest//6+int(b<rest%6) for b in range(6))]


def pair_order(want):
    odd=[j for j,n in enumerate(want) if n%2]
    capacity=[q//2 for q in want]+[len(odd)//2]
    budget=capacity.copy()
    debt=[0]*9
    chosen=[]
    for _ in range(512):
        for j,c in enumerate(capacity):
            debt[j]+=c
        winner=min((j for j,c in enumerate(budget) if c),key=lambda j:(-debt[j],j))
        debt[winner]-=512
        budget[winner]-=1
        if winner==8:
            chosen.extend(odd[:2])
            del odd[:2]
        else:
            chosen.extend((winner,winner))
    checked(not odd and sum(budget)==0,"pair rotation ledger")
    return chosen


def mapping_audit(run, item):
    map_=read_mapping(run)
    baseline=read_mapping(tagged_attempt(SOURCE,"e75HDn-cpu-only"))
    checked(map_["npu_pages"]==baseline["npu_pages"] and map_["original"]==baseline["original"] and
            map_["pool_base"]==baseline["pool_base"] and map_["npu_pool_pages"]==baseline["npu_pool_pages"] and
            map_["pool_pages"]==baseline["pool_pages"],run,"retained Dn devices and reservation")
    checked(map_["cpu_va"]==baseline["cpu_va"]==0x60000000 and map_["cached"] is True,
            run,"CPU VA and physical cache policy")
    assigned=[decode(x) for x in map_["cpu_pages"]]
    orig=[decode(x) for x in baseline["cpu_pages"]]
    checked(len(set(map_["cpu_pages"]))==1024 and
            all(p[0]==q[0]==0 and p[2:]==q[2:] and p[3] in (0,4096) for p,q in zip(assigned,orig,strict=True)),
            run,"all logical pages preserve rank/row/half")
    got=Counter(x[1] for x in assigned)
    want=quotas(item["b0"],item["b1"])
    checked([got[i] for i in range(8)]==want,run,"bank page budget",got,want)
    checked([p[1] for p in assigned]==pair_order(want),run,"bank pair interleaving")
    groups={}
    for rank,bank,row,half in assigned:
        groups.setdefault((rank,row),{})[half]=bank
    checked(len(groups)==512 and all(len(v)==2 for v in groups.values()),run,"logical row pairs")
    split=sum(pair[0]!=pair[4096] for pair in groups.values())
    checked(split==sum(q%2 for q in want)//2,run,"minimum split row pairs",split,want)
    measured=[]
    for i,pages in enumerate(map_["npu_pages"]):
        counted=Counter(decode(p)[:2] for p in pages)
        checked(dict(counted)=={(0,i):17},run,"active NPU rank/bank",i,counted)
        measured.append(list(counted)[0])
    if item["layout"] in ALIAS:
        old=read_mapping(tagged_attempt(SOURCE,"e75"+ALIAS[item["layout"]]+"-cpu-only"))
        checked(map_["cpu_pages"]==old["cpu_pages"],run,"same hardware page table at isomorphic layout",ALIAS[item["layout"]])
    return dict(cpu_pages=want,split_pairs=split,npu_page_locations=measured,
                mapping_sha256=raw.hash_file(run/"mapping.json")[1])


def read_native(run):
    schema=raw.load(run/"probe_schema.json")
    meta=raw.load(run/"run.json")
    argv,opts=raw.read_launch(run)
    bypass=meta["mode"]=="cpu-only"
    cfg,firmware=raw.hardware(run,meta,opts,bypass)
    phase=int(opts["dynamic-phase-us"])
    first=int(opts["blind-first-cpu3-us"])
    hz=int(opts["stream-fps"])
    checked((phase,first,hz)==(500,300,75),run,"frozen guest timing")
    clocks=raw.clocks(run,phase,first)
    coarse,fine,probe_hash=raw.probes(run,schema)
    period=int(opts["budget-period"])
    schedule=opts.get("direction-mode","fixed")
    width=int(opts.get("block-us",4))
    totals,actions=raw.gate_audit(fine,bypass,period,schedule,width)
    raw.control_ledger(run,schema,actions)
    native,stats_hash=raw.stats(run,schema)
    raw.segments(coarse,native,hz,bypass)
    dev_reports=raw.endpoints(run,coarse,native,schema)
    digests=raw.receipt(run,stats_hash,probe_hash)
    return dict(run=run,meta=meta,schema=schema,opts=opts,fw=firmware,clocks=clocks,coarse=coarse,
                fine=fine,native=native,digests=digests,period=period,schedule=schedule,width=width,
                gate=totals,actions=actions,devices=dev_reports,bypass=bypass,argv=argv)


def gate_parameters(x,item):
    role=item["mode"]
    mode="performance" if role!="cpu-only" else "cpu-only"
    period=24 if role=="cpu-only" else 40 if role in ("one0","one1","alt") else int(role[5:])
    rule=role if role in ("one0","one1","alt") else "fixed"
    checked(x["period"]==period and x["schedule"]==rule and x["width"]==4 and x["meta"]["mode"]==mode and
            x["meta"]["mapping_layout"]==item["layout"],item["case"],"registered active parameters")
    if rule=="fixed":
        checked(not x["actions"],item["case"],"fixed cannot have actions")
    else:
        checked(len(x["actions"])==4000,item["case"],"one drive transition each hold/release",len(x["actions"]))


def bank_vectors(a,b):
    vectors={name:[0]*16 for name in [*CPU_NAMES,*NPU_NAMES]}
    actual=[]
    for key,row in b["banks"].items():
        src, direction, rank,bank=key
        delta={k:raw.dvalue(a["banks"].get(key,{}),row,k) for k in row}
        if not delta["scheduled"]:
            continue
        if src in vectors and (direction==0 or src in NPU_NAMES):
            vectors[src][rank*8+bank]+=delta["scheduled"]
        actual.append(dict(source=src,direction="RW"[direction],rank=rank,bank=bank,**delta))
    return vectors,actual


def distribution(vectors):
    c=[vectors[k] for k in CPU_NAMES]
    n=[vectors[k] for k in NPU_NAMES]
    z0,z1=map(sum,n)
    means,contrast=[],[]
    ballots={}
    for i,c0 in enumerate(c):
        t=sum(c0)
        if min(z0,z1,t)<32:
            means.append(None)
            contrast.append(None)
            ballots[i]="NA"
            continue
        r0=Fraction(sum(x*y for x,y in zip(c0,n[0],strict=True)),t*z0)
        r1=Fraction(sum(x*y for x,y in zip(c0,n[1],strict=True)),t*z1)
        delta=r0-r1
        means.append((r0+r1)/2)
        contrast.append(delta)
        ballots[i]="0" if delta>PREDICT else "1" if delta< -PREDICT else "a"
    votes=set(ballots.values()) & {"0","1"}
    eligible=[i for i in range(4) if means[i] is not None]
    chosen="NA" if not eligible else next(iter(votes)) if len(votes)==1 else "a"
    leader=max(eligible,key=lambda i:(means[i],-i),default=None)
    return means,contrast,leader,[ballots[i] for i in range(4)],chosen


def fraction(value):
    return "NA" if value is None else f"{value.numerator}/{value.denominator}"


def vector_row(case,j,vectors):
    means,contrasts,lead,ballots,vote=distribution(vectors)
    return dict(case=case,slice=j,A0=fraction(means[0]),A=fraction(means[lead]) if lead is not None else "NA",
                D0=fraction(contrasts[0]),A_core=lead if lead is not None else "NA",vote=vote,
                **{f"A{i}":fraction(a) for i,a in enumerate(means) if i},
                **{f"D{i}":fraction(a) for i,a in enumerate(contrasts) if i},
                **{f"vote{i}":v for i,v in enumerate(ballots)},
                **{k:"|".join(map(str,vectors[k])) for k in (*CPU_NAMES,*NPU_NAMES)})


def read_reference(x,item):
    if item["layout"] not in ALIAS:
        return None
    old_case="e75"+ALIAS[item["layout"]]+"-"+item["mode"]
    found=[]
    for source in (SOURCE,OLDER):
        ref=tagged_attempt(source,old_case)
        if ref is None:
            continue
        _,opts=raw.read_launch(ref)
        if (opts.get("budget-period"),opts.get("direction-mode","fixed"),int(opts.get("block-us",10 if source==OLDER else 4))) != (
                str(x["period"]),x["schedule"],x["width"]) and not (
                    x["schedule"]=="fixed" and opts.get("budget-period")==str(x["period"]) and "direction-mode" not in opts):
            continue
        old_map=raw.load(ref/"mapping.json")
        new_map=raw.load(x["run"]/"mapping.json")
        checked(all(new_map[k]==old_map[k] for k in ("npu_pages","cpu_pages","cpu_va","cached","pool_base","pool_pages","original")),
                item["case"],ref,"legacy identical physical mapping")
        schema=raw.load(ref/"probe_schema.json")
        checked(schema["requestors"]==x["schema"]["requestors"],item["case"],ref,"legacy source names")
        coarse,fine,_=raw.probes(ref,schema)
        count=0
        for j,(a,b) in enumerate(zip(coarse,x["coarse"],strict=True)):
            for k in ("tick","gate","after","after_period","cpu","npu","stream","header","source","banks","evict"):
                if a[k]!=b[k]:
                    raise ValueError((item["case"],str(ref),"legacy probe differs",j,k,a[k] if k in ("tick","after") else ""))
                count+=1
        checked(fine==x["fine"],item["case"],ref,"legacy fine schedule equality")
        old_stat,_=raw.stats(ref,schema)
        for t,s in old_stat.items():
            n=x["native"][t]
            diff=[k for k in s.keys()|n.keys() if s.get(k,0)!=n.get(k,0)]
            checked(not diff,item["case"],ref,"legacy native stat difference",t,diff[:8])
        checked((x["run"]/"switches.tsv").read_bytes()==(ref/"switches.tsv").read_bytes(),
                item["case"],ref,"legacy software timing")
        found.append(dict(case=item["case"],ref=ref.relative_to(PROJECT).as_posix(),coarse=401,
                          fine=len(fine),native=400,fields=count,differences=0))
        # Same-binary 5.2 is primary. If it lacks a case, 4.4C provides a compatible fixed check.
        break
    return found


def masks_and_counts(x,item, base):
    if base==x["run"]:
        base_points=x["coarse"]
    else:
        base_points,_,_=raw.probes(base,raw.load(base/"probe_schema.json"))
    parts=raw.compare_baseline(x["run"],base,x["coarse"],x["opts"],x["clocks"],x["fw"])
    case=item["case"]
    all_segments=[]
    actual=[]
    vectors=[]
    a0=x["coarse"][0]
    a1=x["coarse"][-1]
    for j,(a,b,u,v) in enumerate(zip(x["coarse"],x["coarse"][1:],base_points,base_points[1:]),1):
        row=dict(case=case,slice=j,begin_tick=a["tick"],end_tick=b["tick"])
        mask=0
        for i,(now,after,base0,base1) in enumerate(zip(a["cpu"],b["cpu"],u["cpu"],v["cpu"],strict=True)):
            for k in raw.CPU:
                row[f"cpu{i}_{k}"]=raw.dvalue(now,after,k)
                row[f"base_cpu{i}_{k}"]=raw.dvalue(base0,base1,k)
            n=row[f"cpu{i}_inst"]*row[f"base_cpu{i}_cycles"]
            q=row[f"base_cpu{i}_inst"]*row[f"cpu{i}_cycles"]
            checked(min(n,q)>0,case,"positive baseline ROI",j,i)
            if 10*n < 9*q:
                mask |= 1<<i
        row["mask"]=format(mask,"x")
        checked(row["mask"]==parts["low_mask"][j-1],case,"independent exact low mask",j,mask)
        for k,value in raw.gate_interval(a,b).items():
            row[k]=value
        for i,(old,new) in enumerate(zip(a["npu"],b["npu"],strict=True)):
            for k in raw.NPU_NATIVE:
                row[f"npu{i}_{k}"]=raw.dvalue(old,new,k)
            row[f"npu{i}_inflight_delta"]=raw.dvalue(old,new,"inflight")
            row[f"npu{i}_retained_delta"]=raw.dvalue(old,new,"retained")
        for i,(old,new) in enumerate(zip(a["stream"],b["stream"],strict=True)):
            label=("isp","display")[i]
            for k in raw.STREAM_NATIVE:
                row[f"{label}_{k}"]=raw.dvalue(old,new,k)
            row[f"{label}_inflight_delta"]=raw.dvalue(old,new,"inflight_bytes")//64
            row[f"{label}_retained_delta"]=raw.dvalue(old,new,"retained_bytes")//64
        vv, bank_rows=bank_vectors(a,b)
        r=vector_row(case,j,vv)
        vectors.append(r)
        actual.extend(dict(case=case,slice=j,**x) for x in bank_rows)
        all_segments.append(row)
    whole,banks=bank_vectors(a0,a1)
    offset=vector_row(case,0,whole)
    for key in [*CPU_NAMES,*NPU_NAMES]:
        subtotal=[0]*16
        for v in vectors:
            for i,entry in enumerate(v[key].split("|")):
                subtotal[i]+=int(entry)
        checked(subtotal==whole[key],case,"bank windows sum to endpoints",key,subtotal,whole[key])
    return parts,all_segments,actual,[offset,*vectors],banks


def audit_one(run,item,base,history=True):
    item_case=item["case"]
    result_path=protected(OUT/item_case/run.name)
    result_path.mkdir(parents=True,exist_ok=True)
    core=read_native(run)
    gate_parameters(core,item)
    pages=mapping_audit(run,item)
    parts,segments,banks,vectors,full_banks=masks_and_counts(core,item,base)
    initial=core["coarse"][0]
    last=core["coarse"][-1]
    totals={name:raw.dvalue(a,b,"raster") for name,a,b in zip(("isp","display"),initial["stream"],last["stream"],strict=True)}
    losses={"isp":raw.dvalue(initial["stream"][0],last["stream"][0],"overflow"),
            "display":raw.dvalue(initial["stream"][1],last["stream"][1],"underflow")}
    checked(list(totals.values())==([0,0] if core["bypass"] else [3240,3240]),item_case,"expected raster lines",totals)
    time=Counter()
    same_tick=Counter()
    for a,b in zip(core["fine"],core["fine"][1:]):
        elapsed=b["tick"]-a["tick"]
        g=raw.gate_interval(a,b)
        for i in range(2):
            if a["after"][0] & (1<<i):
                time[f"mask{i}_ps"]+=elapsed
                time[f"mask{i}_slots"]+=g["slots"]
        if b["after"]!=a["after"] and g["slots"] and a["gate"]["next_slot"]+(g["slots"]-1)*a["after_period"]*1000==b["tick"]:
            same_tick["edges_at_slot"]+=1
    dev=core["devices"]
    if item["mode"] in ("one0","one1","alt"):
        checked(sum(time[f"mask{i}_ps"] for i in (0,1))==8_000*raw.US,item_case,"declared mask duration",time)
    else:
        checked(not time,item_case,"fixed mode mask duration",time)
    whole=vectors[0]
    cpu_video=parts["cpu_pass"] and not any(losses.values())
    summary=dict(case=item_case,layout=item["layout"],mode=item["mode"],groups="|".join(item["groups"]),
                 run=run.relative_to(PROJECT).as_posix(),base_case=item["baseline"],attempt=run.name,period=core["period"],
                 b0=item["b0"],b1=item["b1"],cpu_pages="|".join(map(str,pages["cpu_pages"])),
                 split_pairs=pages["split_pairs"],mapping_sha256=pages["mapping_sha256"],
                 low=parts["low_slices"],low_core=sum(parts["low_by_core"]),longest_low=parts["longest_low"],
                 min_ipc=min(c["ratio"] for c in parts["ipc"]),worst_slice=parts["worst_slice"],
                 cpu_pass=int(parts["cpu_pass"]) if not core["bypass"] else "",
                 media_pass=int(not any(losses.values())) if not core["bypass"] else "",
                 pass_unlimited=int(cpu_video) if not core["bypass"] else "",
                 pass20=int(cpu_video and parts["low_slices"]<=20) if not core["bypass"] else "",
                 pass40=int(cpu_video and parts["low_slices"]<=40) if not core["bypass"] else "",
                 pass80=int(cpu_video and parts["low_slices"]<=80) if not core["bypass"] else "",
                 npu0_tiles=dev[0]["tiles"],npu1_tiles=dev[1]["tiles"],tiles=dev[0]["tiles"]+dev[1]["tiles"],
                 npu0_gap_ps=dev[0]["max_gap_ps"],npu1_gap_ps=dev[1]["max_gap_ps"],
                 npu0_requests=dev[0]["new"],npu1_requests=dev[1]["new"],
                 npu0_unfinished=dev[0]["unfinished_credit_delta"],npu1_unfinished=dev[1]["unfinished_credit_delta"],
                 isp_due=totals["isp"],display_due=totals["display"],isp_loss=losses["isp"],display_loss=losses["display"],
                 slots=core["gate"]["slots"],grants=core["gate"]["grants"],isp_requests=core["gate"]["grant_isp"],
                 display_requests=core["gate"]["grant_display"],mask0_ps=time["mask0_ps"],mask1_ps=time["mask1_ps"],
                 mask0_slots=time["mask0_slots"],mask1_slots=time["mask1_slots"],edges_at_slot=same_tick["edges_at_slot"],
                 forced_idle=core["gate"]["gate_idle"],natural_idle=core["gate"]["natural_idle"],
                 **{key:whole[key] for key in ("A0","A","D0","A_core","vote")},
                 stats_bytes=core["digests"][STATS][0],stats_sha256=core["digests"][STATS][1],
                 command_sha256=core["digests"]["command.txt"][1])
    for i,row in enumerate(parts["ipc"]):
        summary.update({f"cpu{i}_{k}":v for k,v in row.items()})
    old=read_reference(core,item) if history else None
    all_tiles=summary["tiles"]
    summary.update(tiles_per_s=all_tiles*25,
                   npu0_share=dev[0]["tiles"]/all_tiles if all_tiles else "",
                   npu1_share=dev[1]["tiles"]/all_tiles if all_tiles else "",
                   isp_delivered=raw.dvalue(initial["stream"][0],last["stream"][0],"delivered"),
                   display_delivered=raw.dvalue(initial["stream"][1],last["stream"][1],"delivered"))
    csv_file(result_path/"segments.csv",segments)
    csv_file(result_path/"distribution.csv",vectors)
    with gzip.open(protected(result_path/"banks.csv.gz"),"wt",encoding="utf-8",newline="") as output:
        fields=list(banks[0]) if banks else ["case","slice","source","direction","rank","bank","scheduled"]
        out=csv.DictWriter(output,fields,lineterminator="\n")
        out.writeheader()
        out.writerows(banks)
    csv_file(result_path/"service_full.csv",full_banks)
    json_file(result_path/"audit.json",dict(summary=summary,low_mask=parts["low_mask"],historical=old or [],
               verified_coarse=len(core["coarse"]),verified_intervals=len(core["fine"])-1,
               first_slot=core["coarse"][0]["gate"]["next_slot"],firmware=core["fw"],gates=core["gate"],
               evidence=core["digests"],transport=True,dram_native=True,action_count=len(core["actions"])))
    return summary


def read_manifest():
    with (BATCH/"manifest.csv").open(encoding="utf-8-sig",newline="") as f:
        manifest=[v for v in csv.DictReader(f) if v["kind"]=="main"]
    with (BATCH/"roles.csv").open(encoding="utf-8-sig",newline="") as f:
        roles=list(csv.DictReader(f))
    roster=expected_cases()
    checked(len(manifest)==48 and {r["case"] for r in manifest}==set(roster),"main manifest population")
    checked(len(roles)==50 and {(r["group"],r["case"]) for r in roles}=={
        (group,n) for n,x in roster.items() for group in x["groups"]},"role coverage")
    for v in manifest:
        x=roster[v["case"]]
        checked((v["addr"],v["mode"],v["base_case"],v["layout"],v["phase"],v["hz"],v["block"],v["seed"],v["window_us"])==(
            x["layout"],x["mode"],x["baseline"],"A","500","75","4","e","40000"),"frozen manifest parameters",v)
    return roster


def allocation_smoke(run):
    candidate=run.parent.name
    m=re.fullmatch(r"e75B(\d+)_(\d+)-fixed28-smoke",candidate)
    checked(m is not None,candidate,"expected smoke role")
    b0,b1=map(int,m.groups())
    item=dict(case=candidate,layout=pair_name(b0,b1),b0=b0,b1=b1)
    meta=raw.load(run/"run.json")
    rec=raw.load(run/"receipt.json")
    checked(rec["exit"]==0 and rec["archive"]=="verified" and meta["roi_slices"]==2 and
            (meta["roi_start"],meta["roi_end"])==(EPOCH,EPOCH+2*STEP),candidate,"functional exit and scope")
    page=mapping_audit(run,item)
    _,opts=raw.read_launch(run)
    elements=0
    for i in range(2):
        a=Path(opts["input" if i==0 else "input-second"]).read_bytes()
        intake=struct.unpack("<768b",a)
        expected=[struct.pack("<256i",*(sum(intake[256*(t+1)+r*16+k]*intake[16*k+c] for k in range(16))
                    for r in range(16) for c in range(16))) for t in (0,1)]
        data=(run/f"ring{i}.bin").read_bytes()
        checked(len(data)==64*1026 and set(data[::1026])==set(range(64)),candidate,i,"64 observed ring slots")
        for offset in range(0,len(data),1026):
            t=data[offset+1]
            checked(t==data[offset]%2 and data[offset+2:offset+1026]==expected[t],candidate,i,"matrix ring mismatch",offset)
        elements+=16384
    result=dict(case=candidate,run=run.relative_to(PROJECT).as_posix(),elements=elements,**page)
    json_file(HERE/(candidate+".json"),result)
    print("smoke verified",candidate,elements,page["cpu_pages"],flush=True)


def classify(value, legacy=False):
    if value is None:
        return "NA"
    if value < Fraction(9,100):
        return "low"
    if value > PREDICT or (legacy and value==PREDICT):
        return "high"
    return "mid"


def as_frac(cell):
    return Fraction(cell) if cell and cell!="NA" else None


def sign(a,b):
    return "0" if a>b else "1" if b>a else "tie"


def cpu0(s):
    return Fraction(s["cpu0_inst"]*s["cpu0_base_cycles"],s["cpu0_base_inst"]*s["cpu0_cycles"])


def selected_paths(spec):
    return {name:tagged_attempt(BATCH,name) for name in spec}


def summarize(spec,available):
    kept={}
    history=[]
    boundaries=[]
    diagnostics=Counter()
    for c,attempt in available.items():
        if not attempt:
            continue
        p=OUT/c/attempt.name/"audit.json"
        if not p.is_file():
            continue
        audit=raw.load(p)
        row=audit["summary"]
        kept[c]=row
        history.extend(audit["historical"])
        by_field=Counter()
        with (p.parent/"distribution.csv").open(encoding="utf-8",newline="") as f:
            for v in csv.DictReader(f):
                scope="full" if v["slice"]=="0" else "window"
                for key in ("A","A0"):
                    value=as_frac(v[key])
                    by_field[(scope,key,"eq009")]+=value==Fraction(9,100)
                    by_field[(scope,key,"eq025")]+=value==PREDICT
                    by_field[(scope,key,"class_changed")]+=classify(value)!=classify(value,legacy=True)
                    by_field[(scope,key,"valid")]+=value is not None
        for scope in ("full","window"):
            for key in ("A","A0"):
                boundaries.append(dict(case=c,scope=scope,field=key,**{k:by_field[scope,key,k]
                    for k in ("eq009","eq025","class_changed","valid")}))
        if row["mode"].startswith("fixed"):
            for tag,threshold,non_strict in (("over009",Fraction(9,100),False), ("over025",PREDICT,False),
                                             ("legacy_high025",PREDICT,True)):
                for key in ("A","A0"):
                    value=as_frac(row[key])
                    flag=value>=threshold if non_strict and value is not None else value>threshold if value is not None else None
                    cls="NA" if flag is None else {
                        (True,True):"TP",(True,False):"FP",(False,True):"FN",(False,False):"TN"}[flag,not bool(row["pass40"])]
                    diagnostics[(key,tag,cls)]+=1
    if kept:
        csv_file(HERE/"independent.csv",kept.values())
    csv_file(HERE/"historical.csv",history,("case","ref","coarse","fine","native","fields","differences"))
    csv_file(HERE/"boundary_equalities.csv",boundaries,("case","scope","field","eq009","eq025","class_changed","valid"))
    csv_file(HERE/"boundary_diagnostic.csv",(dict(field=key,test=method,level=cls,cases=count)
             for (key,method,cls),count in sorted(diagnostics.items())),("field","test","level","cases"))
    directions=[]
    comparisons=[]
    for name,row in kept.items():
        if row["mode"]!="fixed40" or "B2" not in spec[name]["groups"]:
            continue
        prefix=name.rsplit("-",1)[0]
        others={m:kept.get(prefix+"-"+m) for m in ("one0","one1","alt")}
        x,y=others["one0"],others["one1"]
        if x and y:
            dif=cpu0(x)-cpu0(y)
            cpu_pref=sign(cpu0(x),cpu0(y))
            low_pref=sign(y["low"],x["low"])
            pred=row["vote"]
            directions.append(dict(case=name,layout=row["layout"],A0=row["A0"],A=row["A"],D0=row["D0"],vote=pred,
                    one0_cpu0=fraction(cpu0(x)),one1_cpu0=fraction(cpu0(y)),cpu0_delta=fraction(dif),
                    cpu0_direction=cpu_pref,low_direction=low_pref,one0_low=x["low"],one1_low=y["low"],
                    cpu0_matches="" if pred not in ("0","1") or cpu_pref=="tie" else int(pred==cpu_pref),
                    low_matches="" if pred not in ("0","1") or low_pref=="tie" else int(pred==low_pref)))
        pool=[row,*[p for p in others.values() if p]]
        for i,u in enumerate(pool):
            for v in pool[i+1:]:
                n_u=u["npu0_requests"]+u["npu1_requests"]
                n_v=v["npu0_requests"]+v["npu1_requests"]
                joint=bool(u["pass40"] and v["pass40"])
                comparisons.append(dict(layout=u["layout"],first=u["case"],second=v["case"],pass_both=int(joint),
                    first_tiles=u["tiles"],second_tiles=v["tiles"],first_requests=n_u,second_requests=n_v,
                    req_abs_diff=abs(n_u-n_v),req_delta_over_min_pct=100*abs(n_u-n_v)/min(n_u,n_v) if min(n_u,n_v) else "",
                    flow_over_1pct=int(100*abs(n_u-n_v)>min(n_u,n_v)) if min(n_u,n_v) else "",
                    first_throughput_over_second=u["tiles"]/v["tiles"] if joint and v["tiles"] else ""))
    csv_file(HERE/"directions.csv",directions,("case","layout","A0","A","D0","vote","one0_cpu0","one1_cpu0","cpu0_delta",
                "cpu0_direction","low_direction","one0_low","one1_low","cpu0_matches","low_matches"))
    csv_file(HERE/"flow_pairs.csv",comparisons,("layout","first","second","pass_both","first_tiles","second_tiles",
             "first_requests","second_requests","req_abs_diff","req_delta_over_min_pct","flow_over_1pct","first_throughput_over_second"))
    coverage=[]
    for group in ("B1","B2","all"):
        considered=[r for n,r in kept.items() if r["mode"]!="cpu-only" and (group=="all" or group in spec[n]["groups"])]
        coverage.append(dict(group=group,mixed=len(considered),**{k:sum(r[k] for r in considered) for k in
            ("cpu_pass","media_pass","pass20","pass40","pass80","pass_unlimited")}))
    csv_file(HERE/"coverage.csv",coverage)
    print("verified",len(kept),"physical main",sum(r["mode"]=="cpu-only" for r in kept.values()),
          "baselines",len(history),"legacy references",flush=True)
    return kept


def compare(ours, table):
    """Compare common externally reported columns while retaining numeric precision."""
    def scalar(value):
        if isinstance(value,str) and value.lower() in ("true","false"):
            return int(value.lower()=="true")
        return value

    def eq(a,b):
        a,b=scalar(a),scalar(b)
        if a==b:
            return True
        try:
            if "." in str(a) or "." in str(b) or "e-" in str(a) or "e-" in str(b):
                return abs(float(Fraction(str(a)))-float(Fraction(str(b))))<=1e-12
            return Fraction(str(a))==Fraction(str(b))
        except (TypeError,ValueError,ZeroDivisionError):
            return False

    aliases={"low":("low","low_slices"),"low_core":("low_core","low_core_slices"),
             "longest_low":("longest_low","longest_low_slices"),"min_ipc":("min_ipc","min_ratio"),
             "pass40":("pass40","joint_pass","passes"),"A0":("A0","a0"),"A":("A","a"),"D0":("D0","d0"),
             "forced_idle":("forced_idle","gate_idle")}
    mandatory={"min_ipc","low","npu0_tiles","npu1_tiles","isp_loss","display_loss","pass40"}
    numeric={*mandatory,*aliases,"cpu_pass","media_pass","pass20","pass80","pass_unlimited","tiles","slots","grants",
             "npu0_requests","npu1_requests","isp_requests","display_requests","isp_due","display_due","vote",
             *(f"cpu{i}_{kind}" for i in range(4) for kind in ("inst","cycles","ratio"))}
    with table.open(encoding="utf-8-sig",newline="") as f:
        reported=list(csv.DictReader(f))
    found={r["case"]:r for r in reported}
    checked(len(found)==len(reported),"external table has duplicate case names",table)
    output=[]
    for case,r in ours.items():
        ext=found.get(case)
        if ext is None:
            output.append(dict(case=case,matched=0,diffs=0,missing="case",changes=""))
            continue
        missing=[]
        differs=[]
        comparable=0
        for key in sorted(numeric):
            ext_key=next((k for k in aliases.get(key,(key,)) if k in ext),None)
            if ext_key is None:
                if key in mandatory:
                    missing.append(key)
                continue
            if r["mode"]=="cpu-only" and ext[ext_key] in ("","NA") and key in ("pass20","pass40","pass80","pass_unlimited","cpu_pass","media_pass"):
                continue
            comparable+=1
            if not eq(r[key],ext[ext_key]):
                differs.append(f"{key}={r[key]}!={ext[ext_key]}")
        output.append(dict(case=case,matched=comparable-len(differs),diffs=len(differs),
                           missing="|".join(missing),changes="|".join(differs)))
    csv_file(HERE/"comparison.csv",output,("case","matched","diffs","missing","changes"))
    checked(not any(x["diffs"] or x["missing"] for x in output),"see comparison.csv")


def run_item(args):
    attempt,item,base,history=args
    name=item["case"]
    try:
        value=audit_one(attempt,item,base,history)
    except Exception:
        dest=protected(OUT/name/attempt.name)
        dest.mkdir(parents=True,exist_ok=True)
        files=list(dest.glob("failure-*.txt"))
        with (dest/f"failure-{len(files)+1:02d}.txt").open("x",encoding="utf-8") as f:
            f.write(traceback.format_exc())
        raise
    print("PASS",name,"low",value["low"],"A0/A/D0",value["A0"],value["A"],value["D0"],flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--smoke",type=Path,action="append",default=[])
    p.add_argument("--summarize",action="store_true",help="only aggregate existing review receipts")
    p.add_argument("--jobs",type=int,default=2)
    p.add_argument("--force",action="store_true",help="repeat offline audit of the same selected raw attempt")
    p.add_argument("--no-history",action="store_true",help="omit historical raw equality checks for troubleshooting")
    p.add_argument("--compare",type=Path,help="cross-check the already scored cases against an external summary CSV")
    a=p.parse_args()
    checked(1<=a.jobs<=4,"limit audit workers")
    spec=read_manifest()
    for run in a.smoke:
        allocation_smoke(run.resolve())
    if a.smoke and not a.case and not a.summarize:
        return
    available=selected_paths(spec)
    if not a.summarize:
        todo=[]
        for name in a.case or spec:
            item=spec[name]
            attempt=available[name]
            base=available[item["baseline"]]
            if attempt and base and (a.force or not (OUT/name/attempt.name/"audit.json").is_file()):
                todo.append((attempt,item,base,not a.no_history))
            elif a.case and (not attempt or not base):
                raise ValueError((name,"main or matched U raw attempt unavailable"))
        with ProcessPoolExecutor(max_workers=a.jobs) as pool:
            list(pool.map(run_item,todo))
    combined=summarize(spec,available)
    if a.compare:
        compare(combined,a.compare)


if __name__=="__main__":
    main()
