"""Independent raw-counter, topology, timing and causal decision audits."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from hashlib import sha256
import json
from pathlib import Path
import struct

from plan import BATCH,B44,C43,EPOCH,ONLINE,ROOT,SEEDS,US,mains,preflights,probes
from run import official
from native_support import (DMA_REGION, config, diff, get_snapshots, open_raw, parse_stats,
                            result_rows, table, verify_interval)
from audit_native import clocks,hardware,verify_dram_and_sources

STEP=100*US
PROBED=("active","neutral","probe")
GATE_COUNTERS=("slots","grants","natural_idle","gate_idle","candidate0","candidate1",
    "candidate_isp","candidate_display","blocked0","blocked1","borrowed0","borrowed1",
    "grant0","grant1","grant_isp","grant_display")


def load(path):
    return json.loads(path.read_text())


def compact_hash(data):
    return sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def get_logs(run,name):
    with open_raw(run,name) as f:
        return [json.loads(line) for line in f]


def seq_intervals(mode,choices,stop):
    result={}
    for start in range(0,stop,1000):
        k=start//1000
        if mode in PROBED:
            first=1<<(k%2)
            result.update({start:0,start+60:first,start+120:0,start+180:3^first,start+240:0})
        if mode=="probe":
            continue
        for j in range(12 if mode in PROBED else 0,50):
            begin=start+20*j
            if mode=="both":
                mask,hold=3,5
            else:
                choice=choices.get(k,"a") if mode in ("bank","active") else mode[-1] if mode in ("one0","one1") else "a"
                mask,hold=1<<(j%2 if choice=="a" else int(choice)),10
            result[begin]=mask
            result[begin+hold]=0
    return result


def single_vote(values,decision):
    return "0" if "0" in values and "1" not in values else "1" if "1" in values and "0" not in values else "a"


def banks_between(a,b):
    vectors=[[0]*16 for _ in range(6)]
    names=("cpu0.data","cpu1.data","cpu2.data","cpu3.data","npu0","npu1")
    for key,end in b["bank"].items():
        source,kind,rank,bank=key
        if source in names and (not kind or source.startswith("npu")):
            vectors[names.index(source)][8*rank+bank]+=end["scheduled"]-a["bank"].get(key,{}).get("scheduled",0)
    return vectors


def verify_bank(case,coarse,votes):
    audited={}
    rows=[]
    assert len(votes)==case.window_us//1000-1
    for k,vote in enumerate(votes,1):
        a,b=coarse[k*10-1:k*10+1]
        vec=banks_between(a,b)
        assert vec==vote["vectors"] and vote["k"]==k
        n0,n1=map(sum,vec[4:])
        ballots=[]
        for c in vec[:4]:
            z=sum(c)
            hn=sum(c[i]*(vec[4][i]*n1-vec[5][i]*n0) for i in range(16))
            hd=z*n0*n1
            results=(0,1) if min(z,n0,n1)>=32 else ()
            selected=[j for j in results if 4*(1-2*j)*hn>hd]
            ballots.append(str(selected[0]) if selected else "a")
        choice=single_vote(ballots,vote)
        assert (ballots,choice)==(vote["votes"],vote["choice"])
        rows.append(dict(case=case.name,k=k,**{
            name:"|".join(map(str,v)) for name,v in zip(("c0","c1","c2","c3","n0","n1"),vec)},choice=choice))
        audited[k]=choice
    return audited,rows


def edge_residual(edge):
    return edge[4]


def window_cross(marks,lo,hi):
    return any(lo<actual<=hi for values in marks.values() for _,actual,_ in values)


def verify_probe(case,edges,votes,marks):
    audited={}
    compact=[]
    full=[]
    audit=dict(case=case.name,mask0=0,mask1=0,res0=0,res1=0,first_residual=0,second_residual=0,
               cross0=0,cross1=0,cross_windows=0,valid_core_votes=0,vote0=0,vote1=0,abstain=0,windows_verified=0)
    assert len(votes)==case.window_us//1000
    for k,vote in enumerate(votes):
        source_start=k*1000
        offset=((10,60,70,120),(130,180,190,240))
        by_order=[]
        remaining=[]
        cross_checks=[]
        for order,v in enumerate(offset):
            a,b,c,d=[edges[source_start+t] for t in v]
            z=list(zip(a[3],b[3],c[3],d[3],strict=True))
            assert len(z)==4
            assert all(y[1]-x[1]==w[1]-v0[1]==50_000 for x,y,v0,w in z)
            assert all(e[1][0]==EPOCH+(source_start+t)*US for e,t in zip((a,b,c,d),v,strict=True))
            by_order.append([[y[0]-x[0],w[0]-v0[0],y[2]-x[2],w[2]-v0[2]] for x,y,v0,w in z])
            remaining.append(edge_residual(c))
            assert len(remaining[-1])==6 and min(remaining[-1])>=0
            span=[EPOCH+(source_start+t)*US for t in v]
            cross=[window_cross(marks,span[0],span[1]),window_cross(marks,span[2],span[3])]
            cross_checks.append(cross)
            audit["cross_windows"]+=sum(cross)
            audit["windows_verified"]+=2
            audit["first_residual" if order==0 else "second_residual"]+=any(remaining[-1])
        if k%2:
            by_order.reverse()
            remaining.reverse()
            cross_checks.reverse()
        metrics=[a+b for a,b in zip(*by_order,strict=True)]
        assert metrics==vote["cpu"] and remaining==vote["residual"] and vote["k"]==k
        ballots=[]
        for x0,x1,m0,m1,y0,y1,n0,n1 in metrics:
            ballot="a"
            if min(x0,x1,y0,y1)>0 and min(m0,m1,n0,n1)>=32:
                audit["valid_core_votes"]+=1
                xdiff,y_diff=x1-x0,y1-y0
                margin=100*(xdiff*y1-y_diff*x1)
                if 20*xdiff>=x1 and margin>x1*y1:
                    ballot="0"
                if 20*y_diff>=y1 and -margin>x1*y1:
                    ballot="1"
            ballots.append(ballot)
        choice=single_vote(ballots,vote)
        applied=choice if case.mode=="active" else "a"
        assert (ballots,choice,applied)==(vote["votes"],vote["choice"],vote["applied"])
        for i in range(2):
            audit[f"mask{i}"]+=1
            audit[f"res{i}"]+=bool(any(remaining[i]))
            audit[f"cross{i}"]+=bool(any(cross_checks[i]))
        audit[{"0":"vote0","1":"vote1","a":"abstain"}[choice]]+=1
        audited[k]=applied
        compact.append(dict(case=case.name,k=k,**{f"c{i}":"|".join(map(str,c)) for i,c in enumerate(metrics)},
                            choice=choice,res0=int(any(remaining[0])),res1=int(any(remaining[1]))))
        for device,begin in [(k%2,60),(1-k%2,180)]:
            before,after=[edges[source_start+begin+t][1] for t in (0,60)]
            full.append(dict(case=case.name,k=k,device=device,first=int(begin==60),begin_us=source_start+begin,
                res=int(any(remaining[device])),probe_grants=sum(after[18:22])-sum(before[18:22]),
                cross_before=int(cross_checks[device][0]),cross_after=int(cross_checks[device][1])))
    return audited,compact,audit,full


def verify_slots(case,coarse,edges,program):
    totals=Counter()
    by_time={p["tick"]:p for p in coarse}
    gkeys=list(coarse[0]["gate"])
    if not edges:
        edges=[[int((row["tick"]-EPOCH)//US),list(row["gate"].values()),0,None,None] for row in coarse]
    expected=0
    changes=[]
    for t,raw,after,*_ in edges:
        assert raw[0]==EPOCH+t*US and raw[1]==expected and raw[2]==0
        if raw[0] in by_time:
            sample=by_time[raw[0]]
            assert [sample["gate"][k] for k in gkeys]==raw and sample["after"][0]==after
        after_mask=program.get(t,expected) if t<case.window_us else expected
        assert after==after_mask,(case.name,t,after,after_mask)
        if after!=expected:
            changes.append((t,after))
        expected=after
    assert set(program).issubset({t for t,*_ in edges})
    assert edges[0][0]==0 and edges[-1][0]==case.window_us
    first_due=edges[0][1][4]
    assert (first_due==0)==(case.mode=="cpu-only")
    for (start,a,mask,*_),(end,b,after,*_) in zip(edges,edges[1:]):
        old,new=dict(zip(gkeys,a)),dict(zip(gkeys,b))
        tick_a,tick_b=a[0],b[0]
        first=old["next_slot"]
        period=case.period*1000
        assert old["period"]==new["period"]==case.period
        assert tick_b>tick_a and (not first or first>tick_a)
        slots=1+(tick_b-first)//period if first and first<=tick_b else 0
        assert new["next_slot"]==(first+slots*period if first else 0)
        d=diff(old,new,GATE_COUNTERS)
        assert min(d.values())>=0 and d["slots"]==slots
        assert d["slots"]==d["grants"]+d["natural_idle"]+d["gate_idle"]
        assert d["slots"]==d["natural_idle"]+sum(d[key] for key in GATE_COUNTERS if key.startswith("candidate"))
        assert d["gate_idle"]==d["blocked0"]+d["blocked1"] and not d["borrowed0"] and not d["borrowed1"]
        assert d["grant_isp"]==d["candidate_isp"] and d["grant_display"]==d["candidate_display"]
        for i in range(2):
            assert d[f"grant{i}"]==d[f"candidate{i}"]-d[f"blocked{i}"]
            if mask&(1<<i):
                assert d[f"grant{i}"]==0
                totals[f"mask{i}_us"]+=end-start
                totals[f"mask{i}_slots"]+=slots
            else:
                assert d[f"blocked{i}"]==0
        if slots and first+(slots-1)*period==tick_b and mask!=after:
            totals["same_tick_slots"]+=1
    limit=case.window_us//1000*(120 if case.mode=="probe" else 500) if case.mode in ONLINE else 0
    assert totals["mask0_us"]+totals["mask1_us"]==limit,(case.name,totals,limit)
    return {**{k:totals[k] for k in ("mask0_us","mask1_us","mask0_slots","mask1_slots","same_tick_slots")},
            "first_slot_offset_ps":first_due-EPOCH if first_due else "", "edges":len(edges),
            "transition_sha256":compact_hash(changes),"transitions":len(changes)}


def mapping_check(case,run,meta):
    mp=load(run/"mapping.json")
    layout=case.addr if case.addr!="O" else "off"
    assert mp["layout"]==meta["mapping_layout"]==layout
    if case.addr=="O":
        assert not mp["cpu_pages"] and not mp["cached"] and not mp["pool_pages"]
        old=load(C43/"runs/cA75-fixed24/attempt-01/run.json")
        assert len(old["binaries"])==4
        return mp
    pref=B44/"runs"/(case.addr+"-a")/"attempt-01"
    historical=load(pref/"mapping.json")
    assert mp==historical,(case.name,mp["pool_base"],historical["pool_base"])
    assert [p[0] for p in mp["npu_pages"]]==meta["first_dma_bases"]
    assert mp["cached"] and mp["cpu_va"]==0x60000000
    assert len(set(mp["cpu_pages"]+mp["npu_pages"][0]+mp["npu_pages"][1]))==1058
    return mp


def validation(case,force=False):
    run=official(case)
    assert run,case.name
    audit_path=run/"audit.json"
    if audit_path.exists() and not force:
        return load(audit_path)
    meta=load(run/"run.json")
    hardware(case,run,meta)
    marks=clocks(case,run)
    mp=mapping_check(case,run,meta)
    with open_raw(run,"simulation.log") as f:
        log=f.read()
    schema=load(run/"probe_schema.json")
    regions=sorted((int(a),int(b),name,int(src)) for a,b,name,src in DMA_REGION.findall(log))
    assert len(regions)==4
    for i,(a,b,name,src) in enumerate(regions):
        assert a%4096==b%4096==0 and (not i or a>=regions[i-1][0]+regions[i-1][1])
        assert schema["requestors"][src]==name.removeprefix("system.")
    if mp["pool_pages"]:
        begin=mp["pool_base"]
        end=begin+4096*mp["pool_pages"]
        assert all(a+b<=begin or a>=end for a,b,_,_ in regions)
    coarse=get_snapshots(run)
    assert len(coarse)==meta["probe_rows"]
    assert [p["tick"] for p in coarse]==list(range(EPOCH,meta["roi_end"]+1,STEP))
    assert not meta["feedback"]
    for a,b in zip(coarse,coarse[1:]):
        verify_interval(a,b,check_gate_mask=False)
    edges=get_logs(run,"edges.jsonl")
    votes=get_logs(run,"votes.jsonl")
    by_t={edge[0]:edge for edge in edges}
    assert len(by_t)==len(edges)
    decision={}
    rows=[]
    probe_diag={}
    probe_detail=[]
    if case.mode=="bank":
        decision,rows=verify_bank(case,coarse,votes)
    elif case.mode in PROBED:
        decision,rows,probe_diag,probe_detail=verify_probe(case,by_t,votes,marks)
    else:
        assert not votes
    program=seq_intervals(case.mode,decision,case.window_us) if case.mode in ONLINE else {}
    gate=verify_slots(case,coarse,edges,program)
    native=parse_stats(run,set())
    assert list(native)==list(range(STEP,(case.window_us+100)*US,STEP)),(case.name,len(native))
    segments=verify_dram_and_sources(case,coarse,native,run)
    result=result_rows(case,run,coarse,native,meta,log)
    for source in ("npu0","npu1","isp","display"):
        ident={"npu0":"grant0","npu1":"grant1","isp":"grant_isp","display":"grant_display"}[source]
        assert result[f"{source}_requests"]==coarse[-1]["gate"][ident]-coarse[0]["gate"][ident]
    for i in range(4):
        for field in ("inst","cycles","native_misses","native_miss_ticks"):
            k=f"cpu{i}_{field}"
            assert result[k]==sum(row[k] for row in segments)
    result.update(gate, max_error_ps=max(t1-t0 for core in marks.values() for t0,t1,_ in core),
                  max_skew_ps=max(abs((a[1]-a[0])-(b[1]-b[0])) for a,b in zip(marks[1],marks[3],strict=True)),
                  memory_intervals=len(segments), mapping_sha256=compact_hash(mp), probe_diag=probe_diag)
    table(run/"segments_100us.csv",segments)
    if rows:
        table(run/"votes_compact.csv",rows)
    if probe_detail:
        table(run/"probe_checks.csv",probe_detail)
    audit_path.write_text(json.dumps(result,indent=2)+"\n")
    print(f"{case.name}: {len(segments)} native intervals, {gate['edges']} gate receipts, {len(rows)} decisions PASS",flush=True)
    return result


def seed_verify():
    rows=[]
    for case in probes():
        run=official(case)
        if not run:
            continue
        variant="O" if case.addr=="O" else "SH"
        seed=SEEDS[case.seed]
        expected=(BATCH/"seeds"/case.seed/"expected-chain.u32le").read_bytes()
        name="observed-chain.u32le" if variant=="O" else "cpu0-ring.bin"
        actual=(run/name).read_bytes()
        assert actual==expected
        order=struct.unpack("<65536I",actual)
        assert set(order)==set(range(65536))
        if variant=="O":
            assert "code=0 cause=exiting with last active thread context" in (run/"simulation.log").read_text()
        else:
            mapping_check(case,run,load(run/"run.json"))
        rows.append(dict(seed=case.seed,probe_program=("O" if variant=="O" else case.addr[0]),
           main_sha256=sha256((BATCH/"seeds"/case.seed/f"pointer-{variant}.elf").read_bytes()).hexdigest(),
           nodes_va="0x11200" if variant=="O" else "0x60000000",order_va="0x411200",node_count=65536,
           node_bytes=64,unique_nodes=len(set(order)),ring_closure=1,seed_hex=f"0x{seed:016x}",
           observed_chain_sha256=sha256(actual).hexdigest(),
           observed_first256_sha256=sha256(actual[:1024]).hexdigest(),match=1,case=case.name,
           run=run.relative_to(BATCH).as_posix()))
    if rows:
        table(BATCH/"seed_fingerprints.csv",rows)
    return len(rows)


def old_reference(case):
    if case.reference=="mapped":
        return B44/"runs/HDs-a/attempt-01"
    return C43/"runs/cA75-fixed24/attempt-01"


def regression(cases):
    rows=[]
    keys=GATE_COUNTERS+("tick","mask","borrow","turn","next_slot","period")
    for case in cases:
        if not case.reference or not official(case):
            continue
        our,old=official(case),old_reference(case)
        a,b=get_snapshots(our),[r for r in get_snapshots(old) if r["hard"]]
        assert len(a)==len(b)
        fields=["tick","cpu","npu","stream","source","bank","evict","memory_header","gate"]
        comparison={k:sum(x[k]!=y[k] for x,y in zip(a,b,strict=True)) for k in fields}
        assert not any(comparison.values()),(case.name,comparison)
        for f in ("switches.tsv","mapping.json"):
            if (old/f).exists():
                assert (old/f).read_bytes()==(our/f).read_bytes()
        na,nb=(parse_stats(path,set()) for path in (our,old))
        prefixes=("system.cpu","system.npu","system.stream","system.dma_budget","system.mem_ctrl")
        mismatches=Counter()
        assert na.keys()==nb.keys()
        for t,x in na.items():
            y=nb[t]
            mismatches.update(k for k in x.keys()|y.keys() if k.startswith(prefixes) and x.get(k,0)!=y.get(k,0))
        assert not mismatches,(case.name,mismatches.most_common(20))
        rows.append(dict(case=case.name,reference=old.relative_to(BATCH.parent).as_posix(),
                         segments=len(a)-1,fields="|".join(fields),divergences=0,native_match=1))
    if rows:
        table(BATCH/"regression.csv",rows)
    return len(rows)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("group",choices=("checks","main","pilot","ready","case"))
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--jobs",type=int,default=4)
    p.add_argument("--force",action="store_true")
    a=p.parse_args()
    if a.group=="checks":
        work=preflights()
    elif a.group=="pilot":
        work=[c for c in mains() if c.input=="e75HDn"]
    elif a.group=="case":
        work=[c for c in (*mains(),*preflights()) if c.name in a.case]
    else:
        work=mains()
    if a.group=="ready":
        work=[c for c in work if official(c)]
    with ProcessPoolExecutor(max_workers=a.jobs) as executor:
        errors=[]
        tasks=[executor.submit(validation,c,a.force) for c in work]
        for c,t in zip(work,tasks,strict=True):
            try:
                t.result()
            except Exception as ex:
                errors.append(c.name)
                print(f"{c.name}: {type(ex).__name__} {ex}",flush=True)
        if errors:
            raise RuntimeError(errors)
    if a.group=="checks":
        assert seed_verify()==6
        assert regression(work)==2

if __name__=="__main__":
    main()

