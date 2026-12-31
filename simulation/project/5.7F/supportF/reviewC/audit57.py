#!/usr/bin/env python3
"""Independent SOC57A checks. No imports from the simulator, launcher, or main analysis."""
import argparse
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from fractions import Fraction as F
from functools import lru_cache
import csv, gzip, hashlib, io, json, os, struct, traceback
from pathlib import Path
import raw_counters as raw
from raw_counters import check, load, US, STEP

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
OLD=ROOT.parent/"5.6"
START=raw.EPOCH=30_000*US
END=START+400*STEP
PROGRAMS=("CHASE","LIGHT","HEAVY","STREAM","PHASE")
ROLES=("U","F40","P40")
BANKS={"H0":"B1024_000","H1":"B000_1024"}
SOURCES=[f"cpu{i}.data" for i in range(4)]+["npu0","npu1"]
CAL="0af7141d26efe8c5fe42697742c8e762c0a0d2646889419d2f9c027e64c0ab97"
SIM="fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc"
STREAM="a500b25e442f5ad00b96bb743d8a644fb7244999dc128a37e29d6baba644d722"

def csvrows(path, delimiter=","):
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f,delimiter=delimiter))

def dump(out, name, values):
    if not values:return
    buffer=io.StringIO(newline="")
    writer=csv.DictWriter(buffer,fieldnames=list(values[0]),lineterminator="\n")
    writer.writeheader()
    writer.writerows(values)
    data=buffer.getvalue().encode()
    file=out/name
    if name.endswith(".gz"):data=gzip.compress(data,mtime=0)
    temp=out/(name+".tmp")
    temp.write_bytes(data)
    temp.replace(file)

@lru_cache(maxsize=32)
def sha(path):
    return raw.hash_file(path)[1]

def calibration():
    f=ROOT/"upstream/calibration.csv"
    check(sha(f)==CAL,"4.2M input bytes")
    cal=csvrows(f)
    check([int(r["cpu"]) for r in cal]==list(range(4)) and all(r["wait"]==r["native_wait"] for r in cal),
          "unaligned calibration")
    return [F(int(r["wait"]),int(r["targets"])) for r in cal]

def findrun(root,name):
    for d in sorted((root/"runs"/name).glob("attempt-*"), reverse=True):
        if (d/"receipt.json").is_file():
            m=load(d/"receipt.json")
            if m["exit"]==0 and m["archive"]=="verified":return d
    return None

def readlog(d,name):
    with raw.raw(d,name+".jsonl") as lines:return [json.loads(line) for line in lines]

def check_pages(d,bank):
    m=load(d/"mapping.json")
    cpu=m["cpu_pages"]
    n0,n1=m["npu_pages"]
    check(m["layout"]==BANKS[bank] and m["cached"] and m["cpu_va"]==0x60000000,d,"cacheable CPU0 VA/layout")
    check(len(cpu)==1024 and len(n0)==len(n1)==17 and len(set(cpu+n0+n1))==1058,d,"logical page uniqueness")
    # row/rank/bank/column layout. Compare complete lists, not just histograms.
    def align(pa):return (pa+131071)&-131072
    nbase=align(m["pool_base"])
    cbase=align(m["pool_base"]+2048*4096)
    check(n0==[nbase+131072*i for i in range(17)]
          and n1==[nbase+131072*(i+17)+12288 for i in range(17)]
          and cpu==[cbase+(i//2)*131072+int(bank[-1])*8192+(i%2)*4096 for i in range(1024)],
          d,"physical page addresses")
    check(hashlib.sha256(struct.pack("<1024Q",*cpu)).hexdigest()==m["cpu_map_sha256"],d,"CPU page table SHA256")
    return m

def verify_program(d,name,program,bank,role,direction_name=None):
    meta=load(d/"run.json")
    argv,opts=raw.read_launch(d)
    status=load(d/"status.json")
    receipt=load(d/"receipt.json")
    check(all(r["case"]==name and r["attempt"]==d.name and r["exit"]==0 and r["argv"]==argv and
              r["started"]<=r["ended"] for r in [status,receipt]),d,"actual execution record")
    cpu_only=(role=="U")
    period=int(opts["budget-period"])
    direction=direction_name if direction_name is not None else "p40" if role=="P40" else None
    check((period==40 or (cpu_only and period==24)) and opts.get("direction-mode")==meta["online_mode"]==direction
          and not opts.get("pm-windows") and meta["block_us"]==4 and not meta["replay_periods"]
          and meta["mapping_layout"]==opts["layout"]==BANKS[bank]
          and meta["mode"]==("cpu-only" if cpu_only else "performance")
          and tuple(int(opts[k]) for k in ("dynamic-phase-us","blind-first-cpu3-us","stream-fps"))==(500,300,75),
          d,"effective role")
    # Hash real executable bytes in WSL. Do not use a batch-local hash as evidence for a different ELF.
    exe=Path(argv[0])
    check(sha(exe)==SIM,d,"5.5 instrumented gem5 fingerprint")
    expected_elf=[sha(ROOT/"firmware"/program),STREAM,raw.POINTER_O,STREAM]
    check(program!="CHASE" or expected_elf[0]==raw.POINTER_SH,d,"old and new CHASE ELF")
    check(all(Path(f).is_file() for f in meta["binaries"]),d,"program ELF unavailable")
    raw.hardware(d,meta,opts,cpu_only,end=END,expected_elf=expected_elf)
    clocks=raw.clocks(d,500,300,end=END,first1=50)
    mapping=check_pages(d,bank)
    schema=load(d/"probe_schema.json")
    check(schema["unit"]=="ps" and schema["interval"]=="(begin,end]" and schema["startup_tick"]==START,
          d,"post-event boundaries")
    return meta,period,schema,clocks,mapping,expected_elf

def bank_vector(point):
    z=[[0]*16 for _ in range(6)]
    for (src,rw,r,b),counts in point["banks"].items():
        if src not in SOURCES:continue
        i=SOURCES.index(src)
        if i<4 and rw:continue
        z[i][r*8+b]+=counts["scheduled"]
    return z

def vector_increments(points):
    a=bank_vector(points[0])
    out=[]
    for row in points[1:]:
        b=bank_vector(row)
        v=[[y-x for x,y in zip(left,right,strict=True)] for left,right in zip(a,b,strict=True)]
        check(all(min(x)>=0 for x in v),"negative DDR increment",row["tick"])
        out.append(v)
        a=b
    return out

def verify_binary_service(d,mapping,vectors):
    rec=struct.Struct("<8Q")
    actual=[[0]*16 for _ in range(400)]
    mapped=set(mapping["cpu_pages"])
    total=onpages=last=0
    with raw.raw(d,"cpu0_service.bin") as file:
        while chunk:=file.read(rec.size*8192):
            for now,entry,col,done,pa,r,b,line in rec.iter_unpack(chunk):
                check(last<=now<=END and entry<=now<=col<=done and pa%64==0 and
                      (pa>>13)==(line*16+r*8+b),d,"CPU0 physical service event",now,pa)
                last=now
                if now<=START:continue
                actual[(now-START-1)//STEP][r*8+b]+=1
                total+=1
                onpages+=int((pa & -4096) in mapped)
    check(actual==[v[0] for v in vectors],d,"physical read selection trace vs CPU0 demand services by window and bank")
    check(onpages>0,d,"CPU0 no mapped workload traffic")
    return onpages,total-onpages

def fmt(x):
    return "NA" if x is None else str(x)

def decisions(d,role,pts,vec,period,verify_logs=True):
    # Independent derivation by summing five separately differenced windows.
    # No future or label data are available here.
    cal=calibration()
    logs=readlog(d,"bank_decisions") if verify_logs else []
    if verify_logs:
        check([r["k"] for r in logs]==list(range(5,400)),d,"395 decisions")
    hist=deque(maxlen=5)
    rows=[]
    nextgate=0
    for j,(x,y,cur) in enumerate(zip(pts[:-1],pts[1:],vec,strict=True),1):
        gate=nextgate
        hist.append(cur)
        row=dict(slice=j,gate=gate)
        inst=[];targets=[];wait=[];si=[]
        for i in range(4):
            old=x["cpu"][i];new=y["cpu"][i]
            delta=lambda name:new[name]-old[name]
            inst.append(delta("inst"));targets.append(delta("targets"));wait.append(delta("target_ticks"))
            si.append(F(wait[-1],targets[-1])/cal[i] if targets[-1]>=32 else None)
        S=max((s for s in si if s is not None),default=None)
        lead=si.index(S) if S is not None else -1
        sv=sum(1<<i for i,z in enumerate(si) if z is not None)
        p=None;pc=pn=-1;pv=0
        n=[0]*6
        rs=[[] for _ in range(4)]
        if len(hist)==5:
            sums=[[sum(w[i][b] for w in hist) for b in range(16)] for i in range(6)]
            n=list(map(sum,sums));rs=[[] for _ in range(4)]
            for i in range(4):
                if min(n[i],n[4],n[5])<32:continue
                pv|=1<<i
                for k in (4,5):
                    r=F(sum(sums[i][b]*sums[k][b] for b in range(16)),n[i]*n[k])
                    rs[i].append(str(r))
                    if p is None or r>p:p,pc,pn=r,i,k-4
            if j<400 and verify_logs:
                if role=="P40" and p is not None:nextgate=int(p>F(17,20))
                wanted=dict(k=j,j=j+1,t=j*100,vectors=sums,n=n,observations=[list(pair) for pair in zip(targets,wait)],
                            R=rs,Si=[str(s) if s is not None else "" for s in si],prev_gate=gate,on=nextgate,
                            p_valid=pv,s_valid=sv,leader=lead,prev_period=period,period=period,
                            S=str(S) if S is not None else "",P=str(p) if p is not None else "",
                            high=int(S is not None and S>F(28,25)),reason="disabled",pulse=0,used=0)
                for key,val in wanted.items():
                    check(logs[j-5].get(key)==val,d,"decision mismatch",j,key,val,logs[j-5].get(key))
        row.update(P=fmt(p),S=fmt(S),p_valid=pv,s_valid=sv,p_cpu=pc,p_npu=pn,s_cpu=lead)
        for i,counts in enumerate(cur):
            row[f"bank{i}"]="|".join(map(str,counts))
            row[f"past5_{i}"]=n[i]
        for i in range(4):
            for l in range(2):
                row[f"R{i}{l}"]=rs[i][l] if rs[i] else "NA"
        for i in range(4):
            count=sum(cur[i])
            row[f"M{i}"]=fmt(F(1000*count,inst[i]) if inst[i] else None)
            row[f"S{i}"]=fmt(si[i])
            row[f"cpu{i}_reads"]=count
            row[f"cpu{i}_targets"]=targets[i]
            row[f"cpu{i}_target_ticks"]=wait[i]
            row[f"cpu{i}_inst"]=inst[i]
            row[f"cpu{i}_cycles"]=raw.dvalue(x["cpu"][i],y["cpu"][i],"cycles")
        for i in range(2):
            row[f"npu{i}_tiles"]=raw.dvalue(x["npu"][i],y["npu"][i],"complete_lifetime")
        row.update(raw.gate_interval(x,y))
        row.update(begin_tick=x["tick"],end_tick=y["tick"])
        for i in range(4):
            for field in raw.CPU:
                row[f"cpu{i}_{field}"]=raw.dvalue(x["cpu"][i],y["cpu"][i],field)
            group="npu" if i<2 else "stream"
            source=f"{group}{i%2}"
            left=x[group][i%2]
            right=y[group][i%2]
            stats=raw.NPU_NATIVE if i<2 else raw.STREAM_NATIVE
            for field,k in stats.items():
                row[source+"."+k]=raw.dvalue(left,right,field)
            fields=("new","accept","response","rejected","retry","inflight_delta","retained_delta")
            for k,lo,hi in zip(fields,raw.transfer(left,i),raw.transfer(right,i),strict=True):
                row[f"device{i}_{k}"]=hi-lo
        rows.append(row)
    return rows

def check_gate(d,role,period,schema,fine,rows):
    no_dma=(role=="U")
    times=[(p["tick"]-START)//US for p in fine]
    planned=[t for t in range(40000) if t%100==0 or (role=="P40" and t%20 in {0,4})]+[40000]
    check(times==planned,d,"actual opportunity observation coverage")
    actions=[];blocked=[];mask=0
    for a,b,t in zip(fine[:-1],fine[1:],times[:-1],strict=True):
        before=a["gate"];after=b["gate"]
        after_mask=(1<<((t//20)%2)) if t%20<4 and rows[t//100]["gate"] else 0
        check(before["mask"]==mask and a["after"]==[after_mask,0] and a["after_period"]==period
              and before["period"]==after["period"]==period and not(before["borrow"] or after["borrow"]),
              d,t,"executed cadence and RR mask")
        due=lambda tick:0 if no_dma else tick+period*1000
        slots=0 if no_dma else (b["tick"]-a["tick"])//(1000*period)
        check(before["next_slot"]==due(a["tick"]) and after["next_slot"]==due(b["tick"]) and
              after["mask"]==after_mask,d,t,"queued slot and post-event boundary")
        if mask!=after_mask:
            actions.append(dict(tick=a["tick"],next_slot=before["next_slot"],period=period,initial_period=period,
                                mask=after_mask,initial_mask=mask))
        mask=after_mask
        z=raw.gate_interval(a,b)
        check(min(z.values())>=0 and z["slots"]==slots and z["gate_idle"]==z["blocked0"]+z["blocked1"] and
              z["slots"]==z["grants"]+z["natural_idle"]+z["gate_idle"] and
              z["grants"]==z["grant0"]+z["grant1"]+z["grant_isp"]+z["grant_display"] and
              not z["borrowed0"] and not z["borrowed1"],d,t,"real opportunity conservation")
        for i in range(2):
            expect=z[f"candidate{i}"] if mask&(1<<i) else 0
            check(expect==z[f"blocked{i}"] and z[f"grant{i}"]==z[f"candidate{i}"]-expect,
                  d,t,"natural candidates and RR selection",i)
        for v in ("isp","display"):
            check(z["grant_"+v]==z["candidate_"+v],d,t,v,"RT unmasked")
        if z["gate_idle"] and (not blocked or t//100!=blocked[-1][0]):blocked.append((t//100,a["tick"],b["tick"],mask))
    raw.control_ledger(d,schema,actions)
    first=readlog(d,"first_block")
    check(len(first)==len(blocked),d,"first blocked count")
    for (t,p,q),(win,a,b,mask) in zip(first,blocked,strict=True):
        lhs,rhs=[raw.fields(schema["gate"],v) for v in [p,q]]
        i=mask.bit_length()-1
        check(t==100*win and a<rhs["tick"]<=b and lhs["next_slot"]==rhs["tick"] and
              rhs["next_slot"]==rhs["tick"]+40_000 and lhs["mask"]==rhs["mask"]==mask and
              all(rhs[k]-lhs[k]==int(k in {"slots","gate_idle",f"blocked{i}",f"candidate{i}"}) for k in raw.GATE),
              d,t,"first actual blocked candidate")
    openings=readlog(d,"openings")
    check(len(openings)==400,d,"opening sequence count")
    for j,(idx,events) in enumerate(openings,1):
        check(idx==j and len(events)==(0 if no_dma else 4),d,j,"first four real slots")
        for i,g in enumerate(events,1):
            v=raw.fields(schema["gate"],g)
            check(v["tick"]==START+(j-1)*STEP+i*40_000 and v["mask"]==(1<<((j-1)%2) if rows[j-1]["gate"] else 0),
                  d,j,i,"real opening event and applied mask")
    return len(actions),len(blocked)

def state_at(j,ticks):
    left,right=START+(j-1)*STEP,START+j*STEP
    if any(left<t<=right for t in ticks[1:]):return "mixed"
    return "stream" if sum(t<=left for t in ticks[1:])%2 else "compute"

def validate_work(d,program,native,rows,clocks):
    # CPU0 architectural counters, independently sampled at commit, are not the DDR services.
    phase=d/"cpu0_phase.tsv"
    marks=csvrows(phase,"\t") if phase.is_file() else []
    check(len(marks)==(80 if program=="PHASE" else 0),d,"CPU0 phase count")
    ticks=[]
    for j,mark in enumerate(marks):
        target=START+500*US*j
        actual=int(mark["actual_tick"])
        check((int(mark["index"]),int(mark["target_tick"]),mark["state"])==
              (j,target,("compute","stream")[j%2]) and target<=actual<target+500*US and actual%1000==0,
              d,"CPU0 phase handoff",mark)
        ticks.append(actual)
    totals=Counter()
    key="system.cpu0.commitStats0.committedInstType::"
    for j,r in enumerate(rows,1):
        old=native.get((j-1)*STEP,{})
        new=native[j*STEP]
        rd,wr,mul,total=[raw.dvalue(old,new,key+k) for k in ("MemRead","MemWrite","IntMult","total")]
        check(min(rd,wr,mul)>=0 and total==r["cpu0_inst"],d,j,"architectural instruction count")
        phase_name=program.lower()
        if program in ("CHASE","LIGHT","HEAVY"):
            n={"CHASE":0,"LIGHT":1,"HEAVY":16}[program]
            # The first/last iteration may straddle a sampling boundary.
            check(rd>0 and wr==0 and abs(mul-n*rd)<=n and abs(total-rd*(3+4*n))<3+4*n,
                  d,j,"commit mix of pointer loops",rd,wr,mul,total)
        else:
            check(abs(rd-wr)<=1,d,j,"sequential in-place update at commit",rd,wr)
            if program=="PHASE":
                phase_name=state_at(j,ticks)
            if phase_name=="compute":
                check(rd==wr==0 and mul>0,d,j,"CPU0 marked compute interior",rd,wr,mul)
            elif phase_name=="stream":
                check(rd>0 and wr>0 and mul==0,d,j,"CPU0 marked stream interior",rd,wr,mul)
        r.update(cpu0_commit_read=rd,cpu0_commit_write=wr,cpu0_commit_mul=mul,cpu0_phase=phase_name)
        r.update(work_MemRead=rd,work_MemWrite=wr,work_IntMult=mul,work_total=total,
                 work_IntAlu=raw.dvalue(old,new,key+"IntAlu"))
        r["cpu0_state"]=phase_name if program=="PHASE" else "steady"
        for i in (1,3):r[f"cpu{i}_state"]=state_at(j,[v for t,v in clocks[i]])
        totals.update(cpu0_commit_read=rd,cpu0_commit_write=wr,cpu0_commit_mul=mul,
                      cpu0_compute_only=int(phase_name=="compute"),cpu0_stream_only=int(phase_name=="stream"),
                      cpu0_mixed=int(phase_name=="mixed"))
    return dict(totals,cpu0_marks=len(ticks))

def native_digest(native):
    return hashlib.sha256(json.dumps(native,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def inspect(d,program,bank,role,historic=False):
    name=d.parent.name
    meta,period,schema,clocks,mapping,elf=verify_program(d,name,program,bank,role)
    pts,fine,probe_digest=raw.probes(d,schema,END)
    native,stats_digest=raw.stats(d,schema,END)
    raw.segments(pts,native,75,role=="U")
    endpoints=raw.endpoints(d,pts,native,schema,END)
    proof=raw.receipt(d,stats_digest,probe_digest)
    vectors=vector_increments(pts)
    onpage,other=verify_binary_service(d,mapping,vectors)
    for j,row in enumerate(vectors,1):
        for i in range(2):
            check(sum(row[i+4])==row[i+4][i],d,j,"NPU bank mismatch",i)
    if role=="U":
        check(all(not p["gate"]["slots"] and not any(dev["new"] for dev in p["npu"]+p["stream"]) for p in pts),
              d,"U must disable all four DMA sources")
    if not historic:
        check(sha(d/"system_used.py")==sha(ROOT/"system_direction.py"),d,"system configuration source changed")
    rows=decisions(d,role,pts,vectors,period)
    work=validate_work(d,program,native,rows,clocks)
    switches,blocked=check_gate(d,role,period,schema,fine,rows)
    for j,(x,y) in enumerate(zip(pts,pts[1:])):
        rows[j]["isp_loss"]=raw.dvalue(x["stream"][0],y["stream"][0],"overflow")
        rows[j]["display_loss"]=raw.dvalue(x["stream"][1],y["stream"][1],"underflow")
    for i,ep in enumerate(endpoints):
        check(sum(row[f"npu{i}_tiles"] for row in rows)==ep["tiles"],d,"tile total")
    fields=("case","stats_sha256","probe_sha256","native_sha256","command_sha256","mapping_sha256","gates","blocks")
    sig=dict(zip(fields,[name,stats_digest[1],probe_digest[1],native_digest(native),sha(d/"command.txt"),sha(d/"mapping.json"),
                         switches,blocked],strict=True))
    sig.update(attempt=d.name,probe_points=len(pts),native_windows=len(native),fine_points=len(fine),
               cpu0_mapped_reads=onpage,cpu0_other_reads=other,simulator_sha256=SIM,cpu0_elf=elf[0],
               firmware_checked=4,receipt_fields=len(proof))
    sig.update(work)
    # Compare actual same-script inputs, including program hashes and target times, before any paired score.
    pairing=(mapping,elf,meta["workbegin_ticks"],[[t for t,_ in clocks[i]] for i in (1,3)],meta["roi_start"],meta["roi_end"])
    return dict(rows=rows,proof=proof,signature=sig,pairing=pairing,endpoints=endpoints,clocks=clocks)

def compare_a2(old,new):
    ref=old["signature"];current=new["signature"]
    check(old["pairing"]==new["pairing"] and old["clocks"]==new["clocks"],current["case"],"5.6 A2 metadata")
    keys=("probe.jsonl","edges.jsonl","mapping.json","switch_control.jsonl","switches.tsv",
          "bank_decisions.jsonl","first_block.jsonl","openings.jsonl","cpu0_service.bin")
    for k in keys:
        check(old["proof"][k]==new["proof"][k],current["case"],"5.6 A2 raw decoded bytes differ",k)
    check(ref["native_sha256"]==current["native_sha256"],current["case"],"5.6 A2 selected raw counters")
    check(old["rows"]==new["rows"] and old["endpoints"]==new["endpoints"],current["case"],"5.6 A2 data")
    return dict(case=current["case"],reference=ref["case"],old_attempt=ref["attempt"],new_attempt=current["attempt"],
                coarse=401,fine=current["fine_points"],native_windows=400,raw_streams=len(keys),mismatches=0,
                native_sha256=current["native_sha256"],probe_sha256=current["probe_sha256"])

def score(mix,base):
    case=mix["signature"]["case"]
    check(mix["pairing"]==base["pairing"],case,"U metadata diverged")
    totals=Counter()
    streak=longest=0;rows=[]
    for r,u in zip(mix["rows"],base["rows"],strict=True):
        check(r["slice"]==u["slice"],case,"mismatched U index")
        mask=0
        details={}
        for i in range(4):
            key=f"cpu{i}_inst";cy=f"cpu{i}_cycles"
            totals.update({key:r[key],cy:r[cy],"u_"+key:u[key],"u_"+cy:u[cy]})
            numerator=r[key]*u[cy];denom=r[cy]*u[key]
            check(min(numerator,denom)>0,case,"positive counts required")
            if 10*numerator<9*denom:mask|=1<<i
            details.update({"u_"+key:u[key],"u_"+cy:u[cy],f"cpu{i}_ratio":str(F(numerator,denom))})
        totals.update(low_slices=int(bool(mask)),low_core_slices=mask.bit_count(),gate=r["gate"])
        streak=streak+1 if mask else 0
        longest=max(longest,streak)
        row=dict(case=case,slice=r["slice"],mask=mask)
        for k in "gate P S M0 M1 M2 M3 cpu0_inst cpu1_inst cpu2_inst cpu3_inst npu0_tiles npu1_tiles".split():row[k]=r[k]
        row.update(r);row.update(details)
        rows.append(row)
    for j,r in enumerate(rows):
        r["next_mask"]=rows[j+1]["mask"] if j+1<len(rows) else "NA"
        r["onset"]=int(not r["mask"] and bool(r["next_mask"])) if j+1<len(rows) else "NA"
    ratios=[]
    for i in range(4):
        key=f"cpu{i}_inst";cy=f"cpu{i}_cycles"
        ratios.append(F(totals[key]*totals["u_"+cy],totals[cy]*totals["u_"+key]))
    cpu_ok=min(ratios)>=F(9,10)
    vloss=[sum(row[key] for row in rows) for key in ("isp_loss","display_loss")]
    valid=cpu_ok and not any(vloss)
    num=totals["low_slices"]
    summary=dict(case=case,low_slices=num,pass40=int(valid and num<=40),tiles=sum(q["tiles"] for q in mix["endpoints"]),
                 base_case=base["signature"]["case"],low_core_slices=totals["low_core_slices"],longest_low=longest,
                 gate_windows=totals["gate"],isp_loss=vloss[0],display_loss=vloss[1],pass_unlimited=int(valid),
                 low_mask="".join(format(r["mask"],"x") for r in rows))
    for i,f in enumerate(ratios):summary[f"cpu{i}_ratio"]=str(f)
    for i,ep in enumerate(mix["endpoints"]):
        summary[f"npu{i}_tiles"]=ep["tiles"]
        summary[f"npu{i}_max_gap_ps"]=ep["max_gap_ps"]
    return summary,rows

def group(item):
    program,bank,selftest,pending=item
    out=[];base=None;fixed=None
    for role in ROLES:
        case="-".join([program,bank,role]);name=f"A2-{bank}-{role}" if selftest else case
        f=findrun(OLD if selftest else ROOT,name)
        if not f:
            if pending:
                if role=="U":break
                continue
            raise RuntimeError("No successful attempt for "+name)
        audit=inspect(f,program,bank,role,historic=selftest)
        ref=None
        if program=="CHASE" and not selftest:
            old=findrun(OLD,f"A2-{bank}-{role}")
            ref=compare_a2(inspect(old,program,bank,role,historic=True),audit)
        if role=="U":base=audit
        if role=="F40":fixed=audit
        if role=="P40" and fixed is not None:
            check(fixed["rows"][:5]==audit["rows"][:5],name,"first five open windows, fixed vs feedback")
        summary,windows=score(audit,base)
        out.append((summary,windows,audit["signature"],ref))
        print("Verified",name,"windows",len(windows),"low",summary["low_slices"],"tiles",summary["tiles"],flush=True)
    return out

def check_plan():
    plan=csvrows(ROOT/"cases.csv")
    expected={f"{p}-{b}-{r}" for p in PROGRAMS for b in BANKS for r in ROLES}
    check(len(plan)==len(expected) and {r["case"] for r in plan}==expected,"30 unique registered roles")
    firmware=ROOT/"firmware"
    records=load(firmware/"manifest.json")
    check(len(records)==len(PROGRAMS) and {z["name"] for z in records}==set(PROGRAMS),"all firmware builds")
    for z in records:
        check(sha(firmware/z["name"])==z["sha256"] and sha(firmware/(z["name"]+".S"))==z["source_sha256"]
              and z["nodes_va"]=="0x60000000" and z["order_va"]=="0x411200"
              and z["common_code_sha256"]==records[0]["common_code_sha256"],z["name"],"firmware evidence")
    for r in plan:
        p,b,role=r["case"].split("-")
        check((r["role"],r["program"],r["bank"],r["layout"],r["base_case"])==(role,p,b,BANKS[b],f"{p}-{b}-U")
            and (r["hz"],r["seed"],r["epoch_ms"],r["first1_us"],r["first3_us"],r["window_us"])==
            ("75","e","30","50","300","40000"),r["case"],"registered plan fields")
    return plan

def dispatch(args):
    check(1<=args.jobs<=4,"jobs must be in 1..4")
    calibration()
    if not args.selftest:check_plan()
    out=HERE/("selftest" if args.selftest else "partial" if args.allow_pending else ".")
    out.mkdir(exist_ok=True)
    plans=[(p,b,args.selftest,args.allow_pending) for p in (["CHASE"] if args.selftest or args.anchors else PROGRAMS) for b in BANKS]
    receipts=[];records=[];summary=[];regression=[]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for wave in ([plans[:2],plans[2:]] if len(plans)>2 else [plans]):
            for result in pool.map(group,wave):
                for row,windows,sig,reg in result:
                    summary.append(row);records.extend(windows);receipts.append(sig)
                    if reg:regression.append(reg)
    if args.selftest:
        baseline={r["case"]:r for r in csvrows(OLD/"review/output/summary.csv")}
        for row in summary:
            ref=baseline[row["case"]]
            for k,v in row.items():
                if k!="tiles":check(str(v)==ref[k],k,v,ref[k])
            check(row["tiles"]==int(ref["npu0_tiles"])+int(ref["npu1_tiles"]),row["case"],"A2 known block totals")
    if not args.allow_pending:
        check(len(summary)==(6 if args.selftest else 30) and len(records)==400*len(summary),"coverage")
        if not args.selftest:check(len(regression)==6,"A2 baseline regressions")
    dump(out,"summary.csv",summary);dump(out,"windows.csv.gz",records)
    dump(out,"audit_receipts.csv",receipts);dump(out,"a2_regression.csv",regression)
    print(json.dumps(dict(verified=len(summary),windows=len(records),regression=len(regression),selftest=args.selftest)))

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--selftest",action="store_true",help="Read the six old A2 runs only")
    ap.add_argument("--allow-pending",action="store_true",help="Write available verified groups into review/partial/")
    ap.add_argument("--anchors",action="store_true",help="Only CHASE regression, writes review/partial/")
    ap.add_argument("--jobs",type=int,default=2)
    opts=ap.parse_args()
    if opts.anchors:opts.allow_pending=True
    try:dispatch(opts)
    except Exception:
        err=HERE/("failure-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")+".txt")
        err.write_text(traceback.format_exc(),encoding="utf-8")
        raise
