"""Verify actual guest traversal, physical DDR decodes and every written ring slot."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import re
import struct
from pathlib import Path

from address_layout import PAGE, VA, addresses, decode
from native_support import open_raw, table
from runner_support import BATCH, arguments, official
from schedule import extra

DDR_ENTRY=re.compile(r"^\s*(\d+): .*?Address: (0x[0-9a-fA-F]+) Rank (\d+) Bank (\d+) Row (\d+)")
DDR_BURST=re.compile(r"^\s*(\d+): .*?Timing access to addr (0x[0-9a-fA-F]+), rank/bank/row (\d+) (\d+) (\d+)")

def reference_chain():
    order=list(range(65536))
    state=0x69da093c113d3b7b
    mask=(1<<64)-1
    for j in range(len(order)-1,0,-1):
        state^=(state<<13)&mask
        state^=state>>7
        state^=(state<<17)&mask
        k=state%(j+1)
        order[j],order[k]=order[k],order[j]
    return struct.pack("<65536I",*order)

def reference_matrix(source):
    x=struct.unpack("<768b",Path(source).read_bytes())
    weight=x[:256]
    return [struct.pack("<256i",*(sum(x[256*(tile+1)+16*i+k]*weight[16*k+j] for k in range(16))
                       for i in range(16) for j in range(16))) for tile in (0,1)]

def published(case):
    run=official(case)
    assert run and run.is_dir(),case.name
    receipt=json.loads((run/"receipt.json").read_text())
    assert receipt["exit"]==0 and receipt["archive"]=="verified"
    assert receipt["argv"]==arguments(case,Path(receipt["cwd"]))
    info=json.loads((run/"run.json").read_text())
    assert info["mapping_layout"]==case.layout and info["mapping_probe"]==case.probe
    assert info["roi_start"]==25_000_000_000 and info["roi_end"]==info["roi_start"]+case.window_us*1_000_000
    assert info["cause"]=="simulate() limit reached" and len(info["workbegin_ticks"])==4
    mapping=json.loads((run/"mapping.json").read_text())
    if case.layout not in ("off","contiguous"):
        a,b,cpu=addresses(case.layout,mapping["pool_base"])
        assert mapping["npu_pages"]==[a,b] and mapping["cpu_pages"]==cpu
        assert mapping["cpu_va"]==VA and mapping["cached"]
    return run,receipt,info,mapping

def inspect(case):
    run,receipt,info,mapping=published(case)
    if case.probe=="chain":
        got=(run/"cpu0-ring.bin").read_bytes()
        want=reference_chain()
        assert got==want,(case.name,len(got),sha256(got).hexdigest())
        return [dict(case=case.name,layout=case.layout,probe="actual_chain",npu="",coverage=65536,
             raw_sha256=sha256(got).hexdigest(),first_256_sha256=sha256(got[:1024]).hexdigest(),
             decoded_pages="",cmd_entries="",workbegin=info["workbegin"],result="PASS")]
    results=[]
    pages=[set(r) for r in mapping["npu_pages"]]
    cpu_pages=set(mapping["cpu_pages"])
    old_pages={p+i*PAGE for p in mapping["original"] for i in range(17)}
    seen=Counter()
    decoded=[]
    cpu_scheduled=Counter()
    with open_raw(run,"dram.log") as f:
        for line in f:
            m=DDR_BURST.match(line)
            stage="scheduled" if m else "ingress"
            m=m or DDR_ENTRY.match(line)
            if not m:
                continue
            tick,addr,rk,bk,rw=m.groups()
            addr=int(addr,16)
            row,rank,bank,off=decode(addr)
            assert (int(rk),int(bk),int(rw))==(rank,bank,row),(case.name,line,rank,bank,row)
            page=addr//PAGE*PAGE
            assert page not in old_pages,(case.name,line)
            if stage=="scheduled" and page in cpu_pages:
                cpu_scheduled[rank,bank]+=1
            for npu,p in enumerate(pages):
                if page in p:
                    seen[stage,npu,page]+=1
                    decoded.append(dict(case=case.name,npu=npu,stage=stage,tick=tick,pa=addr,page=page,
                                        rank=rank,bank=bank,row=row,offset=off))
    assert decoded,case.name
    for i in (0,1):
        flag="--input" if i==0 else "--input-second"
        expected=reference_matrix(receipt["argv"][receipt["argv"].index(flag)+1])
        raw=(run/f"ring{i}.bin").read_bytes()
        assert len(raw)==64*1026,(case.name,i,len(raw))
        slots=set()
        for pos in range(0,len(raw),1026):
            slot,tile=raw[pos:pos+2]
            assert slot not in slots and slot<64 and tile==slot%2
            assert raw[pos+2:pos+1026]==expected[tile],(case.name,i,slot)
            slots.add(slot)
        observed={p for (stage,n,p) in seen if n==i and stage=="scheduled"}
        assert observed==pages[i],(case.name,i, sorted(pages[i]-observed))
        results.append(dict(case=case.name,layout=case.layout,probe="full_output_ring",npu=i,coverage=64,
            raw_sha256=sha256(raw).hexdigest(),first_256_sha256="",decoded_pages=len(observed),
            cmd_entries=sum(seen["scheduled",i,p] for p in observed),workbegin=info["workbegin"],result="PASS"))
    table(run/"dram_decoded_npu.csv",decoded)
    expected_banks={0} if case.layout[0]=="H" else set(range(8))
    assert set(cpu_scheduled)=={(0,b) for b in expected_banks},(case.name,cpu_scheduled)
    table(run/"dram_decoded_cpu0.csv",[
        dict(case=case.name,rank=k[0],bank=k[1],scheduled=v) for k,v in sorted(cpu_scheduled.items())])
    return results

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--case",action="append",default=[])
    args=p.parse_args()
    cases=[c for c in extra() if c.probe and (not args.case or c.name in args.case)]
    assert cases
    rows=[]
    for c in cases:
        rows.extend(inspect(c))
        print(c.name,"PASS",flush=True)
    table(BATCH/("pilot_probes.csv" if args.case else "functional.csv"),rows)

if __name__=="__main__":
    main()
