"""Bit-exact RV64 permutation from inputs/pointer_chase.S, independent of gem5.
The shuffled order is a sequence of line indices, not a physical-address trace.
"""
from collections import Counter
from struct import pack
from auditlib import ROOT,write,read,sha

MASK=(1<<64)-1
COUNT=65_536
SEEDS=(0x69da093c113d3b7b,0x69da093c113d3b21,0x69da093c113d3ba5,0x69da093c113d3bef)


def shuffle(seed):
    assert 0<seed<=MASK
    u=seed
    p=list(range(COUNT))
    for i in range(COUNT-1,0,-1):
        u^=(u<<13)&MASK
        u^=u>>7
        u^=(u<<17)&MASK
        j=u%(i+1)
        p[i],p[j]=p[j],p[i]
    return p


def check():
    asm=(ROOT/'inputs/pointer_chase.S').read_text(encoding="utf-8")
    assert hex(SEEDS[0]) in asm and ".equ NODE_SHIFT, 6" in asm and ".equ NODE_COUNT, 65536" in asm
    out=[]
    prefixes=[]
    for k,s in enumerate(SEEDS):
        a=shuffle(s)
        assert len(a)==len(set(a))==COUNT and min(a)==0 and max(a)==COUNT-1
        assert all(x==1024 for x in Counter(q%64 for q in a).values())
        u32=pack("<"+"I"*COUNT,*a)
        prefixes.extend(dict(seed_index=k,order=i,node=node,offset_bytes=node*64) for i,node in enumerate(a[:256]))
        out.append(dict(seed_index=k,seed_hex=hex(s),nodes=COUNT,linesize=64,
                        prefix_sha256=sha(u32[:1024]),full_sha256=sha(u32),
                        first8="|".join(map(str,a[:8]))))
    assert len(set(x['prefix_sha256'] for x in out))==len(out)
    assert len(set(x['full_sha256'] for x in out))==len(out)
    write('s4a_expected_seeds.csv',out)
    write('s4a_expected_order.csv',prefixes)
    return out

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    for i in check():print(i['seed_hex'],i['first8'],i['full_sha256'])
