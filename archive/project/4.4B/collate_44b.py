"""Measured DMA, CPU and DRAM contrasts for the twelve ordered page layouts."""
import argparse
from collections import Counter,defaultdict
from fractions import Fraction
from hashlib import sha256
import json

from address_layout import PAGE, VA, RANK, FIRST_BANK, BANKS, addresses, decode, page_hash
from analyze import grade, cost_cases, phase_at
from effects_44a import dose, insts
from native_support import CORE,csv_rows,table
from pulse_44b import at,series
from runner_support import BATCH,ROOT,digest,official
from schedule import LAYOUTS,T,G,HOLD,ROI,plan
from service_44a import map_a,requestors,window

ROLES=("a","b0","b1","b01")
DOSE="input t arm slots video n0 n1 blocked replaced forced_idle natural_idle tiles0 tiles1 residual".split()
CONSERVATION=("case slots grants natural_idle gate_idle npu0_requests npu1_requests isp_requests display_requests "
              "npu0_unfinished_delta npu1_unfinished_delta isp_due display_due "
              "grant_retry_inflight mem_queue_continuity tile_boundary intervals_checked native_memory_segments").split()
PREFIX=("case layout t arm a_case a_run prefix_shots prefix_hard prefix_coarse diff_a prefix_match prefix_sha256 "
        "onset_slot_offset_ps release_slot_offset_ps slots blocked replaced forced_idle natural_idle n0 n1 residual "
        "npu0_drain_ps npu1_drain_ps").split()

def read_json(path):
    return json.loads(path.read_text())

def conservation(n):
    r={k:n[k] for k in CONSERVATION}
    assert r["slots"]==r["grants"]+r["natural_idle"]+r["gate_idle"]
    assert r["grants"]==sum(r[src+"_requests"] for src in ("npu0","npu1","isp","display"))
    for i in (0,1):
        assert n[f"npu{i}_requests"]==20*n[f"npu{i}_tiles"]+n[f"npu{i}_unfinished_delta"]
    assert r["grant_retry_inflight"]==r["mem_queue_continuity"]==r["tile_boundary"]==1
    assert r["intervals_checked"]==r["native_memory_segments"]==100
    return r

def read_mapping(layout,run,u,build_hash):
    m=read_json(run/"mapping.json")
    assert (run/"mapping.json").read_bytes()==(u/"mapping.json").read_bytes()
    p,q,cpu=addresses(layout,m["pool_base"])
    assert [p,q]==m["npu_pages"] and cpu==m["cpu_pages"] and m["cached"]
    geometry=[{k:v for k,v in r.items() if k!="case"} for r in csv_rows(run/"dma_layout.csv")]
    state=dict(original=m["original"],pool_base=m["pool_base"],pool_pages=m["pool_pages"],
               npu_pool_pages=m["npu_pool_pages"],reserved=geometry)
    j=json.dumps(state,sort_keys=True,separators=(",",":"),ensure_ascii=True)
    small=dict(layout=layout,pa0=p[0],pa1=q[0])
    r0,k0,b0,f0=decode(p[0]);r1,k1,b1,f1=decode(q[0])
    small.update(rank0=k0,rank1=k1,bank0=b0,bank1=b1,row0=r0,row1=r1,cpu0_pages=1024,
                 cpu0_map_sha256=page_hash(cpu),cpu0_program_sha256=build_hash,other_sha256=sha256(j.encode("ascii")).hexdigest())
    npu_pages=[]
    for i,pages in enumerate((p,q)):
        owner="P" if (i==0)==(layout[2]=="n") else "Q"
        for idx,pa in enumerate(pages):
            row,rank,bank,off=decode(pa)
            npu_pages.append(dict(layout=layout,cpu_layout=layout[0],relation=layout[1],owner=owner,npu=i,
                                  page=idx,pa=pa,rank=rank,bank=bank,row=row,offset=off))
    cp=[]
    for j,pa in enumerate(cpu):
        row,rank,bank,off=decode(pa)
        cp.append(dict(cpu_layout=layout[0],idx=j,va=VA+j*PAGE,pa=pa,rank=rank,bank=bank,row=row,offset=off))
    assert Counter(r["bank"] for r in cp)==({FIRST_BANK:1024} if layout[0]=="H" else dict.fromkeys(range(BANKS),128))
    assert {r["rank"] for r in cp}=={RANK}
    return small,npu_pages,cp

def summarize(c,run,u,base):
    n=read_json(run/"audit.json")
    segments=csv_rows(run/"segments_100us.csv")
    output=grade(c,{c.name:n},segments,base)
    output.update(input=c.layout,layout=c.layout,arm=c.arm,base_case=f"{c.layout}-U",
          run=run.relative_to(BATCH).as_posix(),attempt=run.name,base_run=u.relative_to(BATCH).as_posix())
    assert n["same_cpu_clock"]==1 and len(output["low_mask"])==100
    for i in range(4):
        for k in ("inst","cycles"):
            field=f"cpu{i}_{k}"
            a=sum(int(s[field]) for s in segments)
            b=sum(int(s[field]) for s in base)
            assert n[field]==a
            output[field]=a;output["base_"+field]=b
    return output,n

def gain_rows(layout,t,by_arm):
    begin,end=t+G,t+HOLD
    vals={key:insts(s,begin,end) for key,s in by_arm.items()}
    actual={k:phase_at(s[2],(begin,end),"actual_tick") for k,s in by_arm.items()}
    nominal={k:phase_at(s[2],(begin,end),"target_tick") for k,s in by_arm.items()}
    for cpu in range(4):
        values={a:vals[a][cpu] for a in ("u",*ROLES)}
        assert values["u"]>0
        yield dict(layout=layout,t=t,cpu=cpu,**values), actual, nominal

def xrows(paired):
    by_point=defaultdict(dict)
    for r in paired:
        l=r["layout"]
        by_point[l[:2],r["t"],r["cpu"]][l[-1]]=r
    results=[]
    for (pair,t,cpu),combo in by_point.items():
        if set(combo)!={"n","s"}:
            continue
        n,s=(combo[k] for k in "ns")
        assert n["u"]==s["u"]
        xn,xs=(Fraction(r["b0"]-r["b1"],r["u"]) for r in (n,s))
        signed=lambda x:(x>0)-(x<0)
        definite=lambda x: signed(x) if abs(x)>Fraction(1,100) else 0
        results.append(dict(pair=pair,t=t,cpu=cpu,layout_n=n["layout"],layout_s=s["layout"],
            x_n_num=n["b0"]-n["b1"],x_s_num=s["b0"]-s["b1"],u=n["u"],
            x_n=float(xn),x_s=float(xs),difference_x_s_minus_n=float(xs-xn),
            sign_flip=int(signed(xn)*signed(xs)==-1),flip_gt_one_pp=int(definite(xn)*definite(xs)==-1)))
    return results

def effects(row,actual,nominal):
    denom=row["u"]
    a,b0,b1,b01=(row[k] for k in ("a","b0","b1","b01"))
    values=dict(g0_num=b0-a,g1_num=b1-a,g01_num=b01-a,x_num=b0-b1,interaction_num=b01-b0-b1+a)
    d={k.removesuffix("_num"):float(Fraction(v,denom)) for k,v in values.items()}
    return dict(layout=row["layout"],t=row["t"],cpu=row["cpu"],denominator=denom,**values,**d,
                **{f"phase_{k}":v for k,v in actual.items()},nominal=nominal["a"])

def main():
    p=argparse.ArgumentParser()
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--layout",choices=LAYOUTS)
    modes.add_argument("--pair",choices=tuple(x[:2] for x in LAYOUTS[::2]))
    args=p.parse_args()
    selection=args.layout or args.pair
    selected=tuple(x for x in LAYOUTS if not selection or x.startswith(selection))
    dest=BATCH/("interim-"+selection) if selection else BATCH
    dest.mkdir(exist_ok=True)
    cases={(c.layout,c.onset_us,c.arm):c for c in plan()}
    outputs=defaultdict(list)
    cpu_page_maps={}
    build_hash=digest(ROOT/"workload/mapped")[1]
    assert build_hash==digest(BATCH/"guest-mapped.elf")[1]
    add=lambda name,row:outputs[name].append(row)
    extend=lambda name,data:outputs[name].extend(data)
    for l in selected:
        uc=cases[l,0,"u"]; ac=cases[l,0,"a"]
        u,a=(official(c) for c in (uc,ac))
        base=csv_rows(u/"segments_100us.csv")
        ua,aa=(series(r) for r in (u,a))
        small,pages,cp=read_mapping(l,a,u,build_hash)
        add("layouts",small)
        extend("npu_pages",pages)
        if l[0] in cpu_page_maps:
            assert cpu_page_maps[l[0]]==cp
        else:
            cpu_page_maps[l[0]]=cp
        bank_rows=[dict(layout=k.pop("input"),**k) for k in map_a(l,aa[0][0],aa[0][-1],aa[3],
                         csv_rows(a/"dram_banks_100us.csv")) if k["src"] in ("c0","c2","n0","n1")]
        extend("bank_map",bank_rows)
        lend={src:[r for r in bank_rows if r["src"]==src] for src in ("c0","c2","n0","n1")}
        for i in range(2):
            owner=lend[f"n{i}"]
            assert len(owner)==1 and int(owner[0]["bank"])==small[f"bank{i}"] and int(owner[0]["rank"])==small[f"rank{i}"]
        cpu0=lend["c0"]
        assert {r["rank"] for r in cpu0}=={RANK}
        assert {r["bank"] for r in cpu0}==({FIRST_BANK} if l[0]=="H" else set(range(BANKS)))
        for r in requestors(l,aa[3]):
            add("sources",dict(layout=r.pop("input"),**r))
        refs={"u":(uc,u),"a":(ac,a)}
        native={}
        for c,r in refs.values():
            s,n=summarize(c,r,u,base)
            add("summary",s);add("conservation",conservation(n));native[c.name]=n
        normal={"u":ua,"a":aa}
        for t in T:
            by_arm=normal.copy()
            arms=refs.copy()
            for key in ROLES[1:]:
                c=cases[l,t,key]
                r=official(c)
                assert r and (r/"prefix_audit.csv").is_file()
                pr,=csv_rows(r/"prefix_audit.csv")
                assert pr["prefix_match"]=="1" and pr["diff_a"]=="0"
                add("prefix",{k:pr.get(k,"") for k in PREFIX})
                add("prefix_detail",pr)
                assert (r/"mapping.json").read_bytes()==(a/"mapping.json").read_bytes()
                s,n=summarize(c,r,u,base)
                add("summary",s);add("conservation",conservation(n));native[c.name]=n
                arms[key]=(c,r);by_arm[key]=series(r)
                for cost in cost_cases(c,{f"{c.input}-A":aa,c.name:by_arm[key]},
                                      {**native,f"{c.input}-A":native[ac.name]}):
                    add("costs",dict(layout=l,arm=key,**cost))
            for row,actual,nominal in gain_rows(l,t,by_arm):
                add("paired",row)
                add("effects",effects(row,actual,nominal))
            for key in ("u",*ROLES):
                c,r=arms[key]
                add("case_map",dict(layout=l,t=t,arm=key,case=c.name,run=r.relative_to(BATCH).as_posix(),attempt=r.name))
                s=by_arm[key]
                for scope,begin,end in (("pre100",t-100,t),("effective",t+G,t+HOLD),("pause",t,t+HOLD),
                                       ("recovery",t+HOLD,t+HOLD+100)):
                    raw=insts(s,begin,end)
                    add("windows_cpu",dict(layout=l,t=t,arm=key,scope=scope,begin_us=begin,end_us=end,
                                           **{f"cpu{i}_inst":v for i,v in enumerate(raw)}))
                if key=="u":
                    continue
                effect=dose(l,t,key,s)
                add("dose",{k:effect[k] for k in DOSE})
                add("dose_detail",effect)
                group,banks,sources,evictions=window(at(s,t+G),at(s,t+HOLD),s[3])
                ident=dict(input=l,t=t,arm=key)
                for target,data in (("service",group),("service_banks",banks),
                                    ("service_sources",sources),("service_evictions",evictions)):
                    extend(target,[dict(**ident,**v) for v in data])
                add("memory_checks",dict(**ident,pending_matches=1,bank_source_matches=1,conflict_evictions_match=1,
                    native_segments=native[c.name]["native_memory_segments"],sources=len(sources),banks=len(banks),
                    rd_bursts=sum(r["total"] for r in group if r["rw"]=="R"),
                    wr_bursts=sum(r["total"] for r in group if r["rw"]=="W")))
        print(f"{l}: real map, native 100us segments and both pulse onsets checked",flush=True)
    extend("cpu_pages",[r for c in ("S","H") for r in cpu_page_maps.get(c,[])])
    swaps=xrows(outputs["paired"])
    if swaps:
        outputs["swaps"]=swaps
    if not selection:
        expect=dict(layouts=12,npu_pages=408,cpu_pages=2048,summary=96,paired=96,dose=96,
            prefix=72,conservation=96,memory_checks=96,case_map=120,swaps=48,windows_cpu=480,costs=648)
        assert all(len(outputs[k])==n for k,n in expect.items()),[(k,len(outputs[k]),n) for k,n in expect.items()]
        assert len({r["other_sha256"] for r in outputs["layouts"]})==1
        assert len({r["case"] for r in outputs["summary"]})==96
        p,q=cpu_page_maps["S"],cpu_page_maps["H"]
        assert all((x["va"],x["rank"],x["row"],x["offset"])==(y["va"],y["rank"],y["row"],y["offset"])
                   for x,y in zip(p,q,strict=True))
    for k,rows in outputs.items():
        table(dest/(k+".csv"),rows)

if __name__=="__main__":
    main()
