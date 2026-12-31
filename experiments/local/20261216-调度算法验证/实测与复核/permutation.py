"""Rebuild the RV64 pointer-chase order from the frozen workload's xorshift64 / Fisher-Yates loop."""
from checks import *
from struct import pack
U64=(1<<64)-1
N=1<<16
def permute(seed):
    x=seed
    seq=list(range(N))
    for n in range(N,1,-1):
        x=x^((x*8192)&U64)
        x=x^(x//128)
        x=x^((x*131072)&U64)
        j=x%n
        seq[n-1],seq[j]=seq[j],seq[n-1]
    return seq
def calculate(label,seed):
    order=permute(seed)
    require(set(order)==set(range(N)))
    successor=[None]*N
    for i,n in enumerate(order):successor[order[i-1]]=n
    node=order[0]
    for i in range(N):
        require(node==order[i])
        node=successor[node]
    require(node==order[0])
    data=pack('<65536I',*order)
    return dict(seed=label,seed_hex=hex(seed),nodes=N,first8='|'.join(map(str,order[:8])),
                prefix_sha256=sha(data[:1024]),full_sha256=sha(data),next_sha256=sha(pack('<65536I',*successor)))

def generate():
    allseeds={'orig':0x7b,'old1':0x21,'old2':0xa5,'old3':0xef,'a':0x39,'b':0xd3,'c':0x45,'d':0xd9}
    rows=[calculate(k,0x69da093c113d3b00+v) for k,v in allseeds.items()]
    require(len(set(x['full_sha256'] for x in rows))==len(rows))
    emit('42V/指针访问顺序核验.csv',rows)
    return rows
def directed_order(previous):
    raw=[calculate(k,v) for k,v in [('e',0x69da093c113d3b59),('f',0x69da093c113d3bed)]]
    for key in ('seed','full_sha256','next_sha256','prefix_sha256'):
        require(len(set(r[key] for r in previous+raw))==len(previous)+len(raw),key)
    return raw

def verify_directed(previous):
    expected=indexed(directed_order(previous),'seed')
    probes=load('44C/seed_fingerprints.csv')
    covered=set()
    output=[]
    for z in probes:
        s=z['seed']
        p=z['probe_program']
        require(s in expected and p in ('O','S','H','SH'))
        v=expected[s]
        require(int(z['seed_hex'],16)==int(v['seed_hex'],16))
        require(v['full_sha256']==z['observed_chain_sha256'] and
                v['prefix_sha256']==z['observed_first256_sha256'])
        require([int(z[f]) for f in ('node_count','node_bytes','unique_nodes','ring_closure','match')]==[65536,64,65536,1,1])
        va=int(z['nodes_va'],0)
        if p=='O':require(va==0x11200)
        else:require(va%4096==0 and va!=0x11200)
        for label in p:covered.add((s,label))
        output.append(dict(**v,program=p,va=hex(va),order_va=z['order_va'],binary=z['main_sha256']))
    require(covered==set(it.product('ef','OSH')))
    emit('44C/新指针顺序与实测.csv',output)
    print('Verified 4.4C actual chain order and complete successor cycle',len(output))
    return output

def verify_probes(rows,source,expected_keys):
    expected=indexed(rows,'seed')
    observed=indexed(load(source),'seed')
    require(set(observed)==set(expected_keys),'seed coverage')
    for key,v in observed.items():
        ref=expected[key]
        require(int(v['seed_hex'],16)==int(ref['seed_hex'],16))
        require(v['expected_chain_sha256']==v['observed_chain_sha256']==ref['full_sha256'],key,'full order')
        require(v['expected_first256_sha256']==v['observed_first256_sha256']==ref['prefix_sha256'],key,'prefix')
        require([int(v[f]) for f in ('node_count','node_bytes','unique_nodes','ring_closure','match')]==[65536,64,65536,1,1])
        before=int(v['original_instruction'],16);after=int(v['new_instruction'],16)
        require(before!=after and (before&0xfffff)==(after&0xfffff) and after>>20==(int(v['seed_hex'],16)&0xfff))
        require(int(v['nodes_va'],16)==0x11200 and int(v['order_va'],16)==0x411200)
    require(len(set(v['main_sha256'] for v in observed.values()))==len(observed))
    print('Full RV64 node order and ring parity verified:',','.join(sorted(observed)))

if __name__=='__main__':
    for z in generate():print(z['seed'],z['first8'],z['full_sha256'])
