"""Second pass over scheduled reads for all pointer tests: do not assume admission = issued burst.
Compare distance in the frozen RV64 order to per-core forwarding, independently of chainC indexer.
"""
import csv,json,struct,gzip,sys
from collections import Counter
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import fwdC
R=Path(__file__).resolve().parent
def verify(spec):
    case=spec['case'];d=R/'runs'/case/'attempt-01'
    order=struct.unpack('<65536I',(R/'firmwareC'/('order_'+spec['seed']+'.u32le')).read_bytes())
    nxt=dict(zip(order,order[1:]+order[:1]))
    assert len(nxt)==65536
    pg={p//4096:k for k,p in enumerate(json.loads((d/'mapping.json').read_text())['cpu_pages'])}
    inputs=list(fwdC.counts(d)); bywin=Counter();gap=Counter();events=[]
    previous=None; uniq=set()
    with gzip.open(d/'cpu0_service.bin.gz','rb') as f:
        while buf:=f.read(65536*64):
            for t,_,_,_,pa,_,_,_ in struct.iter_unpack('<8Q',buf):
                if not 30000000000<t<=70000000000:continue
                k=(t-30000000001)//100000000+1;bywin[k]+=1
                if pa//4096 not in pg:continue
                current=pg[pa//4096]*64+pa%4096//64
                uniq.add(current)
                if previous!=None and nxt[previous]!=current:
                    pos=nxt[previous]; skipped=[]
                    while pos!=current:
                        assert len(skipped)<inputs[k-1]['forwarded'],(case,k,previous,current,inputs[k-1])
                        skipped.append(pos);pos=nxt[pos]
                    gap[k]+=len(skipped)
                    events.append(dict(case=case,k=k,tick=t,prev=previous,observed=current,expected_skips='|'.join(map(str,skipped)),**{a:b for a,b in inputs[k-1].items() if a!='k'}))
                previous=current
    assert len(uniq)==65536
    for q in inputs:
        assert bywin[q['k']]==q['scheduled'] and gap[q['k']]==q['forwarded'],(case,q)
    return dict(case=case,windows=400,nodes=len(uniq),ingress=sum(z['received'] for z in inputs),pending_delta=inputs[-1]['end']-inputs[0]['pre'],scheduled=sum(bywin.values()),source_forwarded=sum(z['forwarded'] for z in inputs),logical_order_skips=sum(gap.values()),unexplained=0),events
if __name__=='__main__':
    items=[z for z in csv.DictReader((R/'cases.csv').open()) if z['program'].startswith(('I','J'))]
    if '--partial' in sys.argv:items=[z for z in items if (R/'runs'/z['case']/'attempt-01/receipt.json').exists()]
    with ThreadPoolExecutor(max_workers=3) as pool:result=list(pool.map(verify,items))
    data=[r for r,x in result];gaps=[r for s,x in result for r in x]
    out=R/('prelim' if '--partial' in sys.argv else 'tables')
    for file,rows in [('forwarding.csv',data),('chain_gaps.csv',gaps)]:
        with (out/file).open('w',newline='') as f:
            w=csv.DictWriter(f,rows[0].keys(),lineterminator='\n');w.writeheader();w.writerows(rows)
    print('verified',len(data),'chase roles: scheduled vs source forwards',len(gaps),'non-adjacent pairs; zero unexplained.')
