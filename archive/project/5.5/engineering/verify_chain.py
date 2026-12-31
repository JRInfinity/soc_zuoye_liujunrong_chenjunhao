#!/usr/bin/env python3
"""Independent parser for actual RV64 dual-ring exports; never runs gem5/qemu.

python3 engineering/verify_chain.py NEW_OUT/observed-dual.bin --selector 0 \
  --out engineering/probe-audit-0
Checks optional/auto-detected probe_exit.json when supplied by the SE harness.
"""
from pathlib import Path
import argparse
import csv
import hashlib
import json
import struct

SEED=0x69da093c113d3b59
DEADLINES=((35_000_000,55_000_000),(30_000_000,60_000_000),(40_000_000,50_000_000),(35_370_000,55_370_000))
def expected_chain():
    order=list(range(65536));state=SEED;mask=(1<<64)-1
    for j in range(65535,0,-1):
        state^=(state<<13)&mask;state^=state>>7;state^=(state<<17)&mask
        k=state%(j+1);order[j],order[k]=order[k],order[j]
    return struct.pack("<65536I",*order)
def sha(b):return hashlib.sha256(b).hexdigest()
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("dump",type=Path)
    p.add_argument("--selector",type=int,choices=range(4),required=True)
    p.add_argument("--out",type=Path,required=True);p.add_argument("--receipt",type=Path)
    a=p.parse_args();raw=a.dump.read_bytes()
    assert len(raw)==24+2*262144,("partial/extra export",len(raw))
    selector,first,second=struct.unpack("<3Q",raw[:24])
    assert selector==a.selector and (first,second)==DEADLINES[selector]
    receipt=a.receipt or (a.dump.parent/"probe_exit.json")
    execution=""
    if receipt.exists():
        r=json.loads(receipt.read_text());assert r["code"]==0 and r["selector"]==selector
        assert r["cause"]=="exiting with last active thread context"
        execution=1
    expect=expected_chain();rows=[]
    for chain in (0,1):
        data=raw[24+chain*262144:24+(chain+1)*262144]
        actual=struct.unpack("<65536I",data)
        assert data==expect and set(actual)==set(range(65536))
        rows.append(dict(selector=selector,chain=chain,va=hex(0x60000000+chain*4194304),
            nodes=65536,node_bytes=64,unique_nodes=len(set(actual)),first_index=actual[0],last_index=actual[-1],
            first_deadline_ns=first,second_deadline_ns=second,full_sha256=sha(data),first256_sha256=sha(data[:1024]),
            expected_sha256=sha(expect),match=1,execution_receipt_zero=execution,
            closure_check="executed before full cycle write in exporter"))
    a.out.mkdir(parents=True,exist_ok=True)
    with (a.out/"chain_audit.csv").open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,rows[0],lineterminator="\n");w.writeheader();w.writerows(rows)
    (a.out/"first256-chain0.u32le").write_bytes(raw[24:1048])
    result=dict(dump=str(a.dump),bytes=len(raw),sha256=sha(raw),selector=selector,chains=2,nodes_each=65536,
        expected_chain_sha256=sha(expect),execution_receipt_zero=execution,errors=0)
    (a.out/"audit.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
