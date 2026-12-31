"""Check physical line sequences against the expected seeded permutation. No simulator calls."""
from plan import *
from run import official
from native_support import table,open_raw
import struct,hashlib,sys
from concurrent.futures import ProcessPoolExecutor
def shuffle(s):
    x=list(range(65536))
    for i in range(65535,0,-1):
        s^=s<<13&0xffffffffffffffff
        s^=s>>7
        s^=s<<17&0xffffffffffffffff
        k=s%(i+1)
        x[k],x[i]=x[i],x[k]
    return x
nodes=shuffle(SEEDS['e'])
rank={n:i for i,n in enumerate(nodes)}
expected=hashlib.sha256(struct.pack('<65536I',*nodes)).hexdigest()
assert expected=='51b4017fd60bd48eff2a97bf3b6d01b27d9dc47bbe377a47532729fd2296afd8'
epoch=30_000_000_000
def check(c):
    d=official(c)
    page={base>>12:i for i,base in enumerate(json.loads((d/'mapping.json').read_text())['cpu_pages'])}
    seq=[];pref=[];other=0
    with open_raw(d,'cpu0_service.bin','rb') as f:
        while buf:=f.read(64*65536):
            for tick,_,_,_,addr,ra,ba,ro in struct.iter_unpack('<8Q',buf):
                j=page.get(addr>>12,None)
                if j==None:other+=tick>epoch;continue
                assert (ra,ba)==(0,int(c.input[-1]))
                idx=64*j+(addr%4096)//64
                if tick<=epoch:pref.append(idx)
                else:seq.append(idx)
    # Longest in-order subsequence of consecutive observed lines before ROI.
    prev=None;n=0;best=0;end=0
    for i,x in enumerate(pref):
        t=rank[x]
        n=n+1 if prev==t else 1
        if n>best:best=n;end=i
        prev=(t+1)%65536
    r=rank[seq[0]]
    mismatch=sum(x!=nodes[(i+r)%65536] for i,x in enumerate(seq))
    sequential=sum(y==(x+1)%65536 for x,y in zip(seq,seq[1:]))
    h=hashlib.sha256()
    for i in range(0,len(seq),65536):
        part=seq[i:i+65536]
        h.update(struct.pack('<%dI'%len(part),*part))
    chase=c.input.split('-')[0] in ('CHASE','LIGHT','HEAVY')
    if chase:assert mismatch==0 and len(seq)>=65536 and len(set(seq))==65536
    return dict(case=c.name,pre_nodes=len(pref),pre_longest_exact_chain=best,pre_last_index=end,
       roi_mapped=len(seq),roi_other=other,unique_lines=len(set(seq)),plus_one_neighbors=sequential,
       first_index=seq[0],seed_offset=r if chase else '',mismatch_seed=mismatch if chase else '',
       observed_order_sha256=h.hexdigest(),one_ring_sha256=expected if chase else '')
if __name__=='__main__':
    partial='--partial' in sys.argv
    dst=BATCH/('prelim' if partial else 'tables')
    with ProcessPoolExecutor(max_workers=3) as pool:
        data=list(pool.map(check,[c for c in mains() if official(c)]))
    assert partial or len(data)==80
    table(dst/'chain_order.csv',data)
    print('PASS physical bursts',len(data),'in pointer programs',sum(x['roi_mapped'] for x in data if x['mismatch_seed']==0))
