#!/usr/bin/env python3
"""Validate an actual RV64 exporter result against independent xorshift shuffle."""
from pathlib import Path
import argparse,csv,hashlib,json,struct
from build_firmware import SEEDS,expected,sha

def validate(out,seed,kind,selector=0):
    raw=(out/'observed-chain.bin').read_bytes()
    receipt=json.loads((out/'probe_exit.json').read_text())
    assert receipt['code']==0 and receipt['cause']=='exiting with last active thread context'
    assert receipt['kind']==kind and receipt['selector']==selector
    rows=[];expect=expected(SEEDS[seed]);offset=0
    if kind=='dual':
        assert len(raw)==24+2*262144
        got_sel,first,second=struct.unpack('<3Q',raw[:24])
        deadlines=((40000000,60000000),(35000000,65000000),(45000000,55000000),(40370000,60370000))
        assert got_sel==selector and (first,second)==deadlines[selector]
        offset=24;count=2
    else:assert len(raw)==262144;count=1
    for chain in range(count):
        data=raw[offset+chain*262144:offset+(chain+1)*262144]
        ints=struct.unpack('<65536I',data)
        assert data==expect and len(set(ints))==65536 and min(ints)==0 and max(ints)==65535
        rows.append(dict(seed=seed,probe_program=kind,chain=chain,main_sha256=sha(Path(__file__).parent/'bin'/(seed+'-'+kind)),
            node_count=65536,node_bytes=64,unique_nodes=65536,ring_closure=1,seed_hex=hex(SEEDS[seed]),
            observed_chain_sha256=sha(data),observed_first256_sha256=sha(data[:1024]),expected_chain_sha256=sha(expect),
            match=1,probe_binary_sha256=receipt['binary_sha256'],observed_bytes=len(raw),observed_sha256=sha(raw),
            exit_code=receipt['code'],exit_tick=receipt['tick']))
    with (out/'chain_audit.csv').open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,rows[0],lineterminator='\n');w.writeheader();w.writerows(rows)
    (out/'audit.json').write_text(json.dumps(dict(errors=0,seed=seed,kind=kind,rows=rows),indent=2)+'\n')
    return rows
def main():
    p=argparse.ArgumentParser();p.add_argument('out',type=Path);p.add_argument('--seed',choices=SEEDS,required=True)
    p.add_argument('--kind',choices=['O','SH','dual'],required=True);p.add_argument('--selector',type=int,default=0)
    a=p.parse_args();print(json.dumps(validate(a.out,a.seed,a.kind,a.selector),indent=2))
if __name__=='__main__':main()
