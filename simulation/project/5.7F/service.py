"""Read each scheduled cpu0.data burst from the passive build. All times integer ps."""
import struct,json,csv,gzip
from pathlib import Path
from collections import Counter
from analysis_plan import *
from native_support import table
def check(c,path,dst,snaps):
    chain=list(csv.DictReader((path/'chain.tsv').open(),delimiter='\t'))
    times=[int(r['actual_tick']) for r in chain]
    expect=[EPOCH+t*US for t in (target_times(c.layout) if c.version>=3 else ()) if t<c.window_us]
    assert len(times)==len(expect)
    for i,(t,a,r) in enumerate(zip(expect,times,chain)):
        assert int(r['code'])==7001+i and int(r['target_tick'])==t and a>=t and a-t==int(r['error_ps'])
    if c.kind=='reference30':return
    meta=json.loads((path/'mapping.json').read_text())
    pg={p>>12:i for i,p in enumerate(meta['cpu_pages'])}
    assert len(pg)==(2048 if c.version>=3 else 1024)
    assert json.loads((path/'probe_schema.json').read_text())['requestors'][6]=='cpu0.data'
    end=snaps[-1]['tick']
    source=path/'cpu0_service.bin.gz';op=gzip.open
    if not source.exists():source=source.with_suffix('');op=open
    with op(source,'rb') as f:data=f.read()
    assert len(data)%64==0
    alive=[]
    hist=[Counter() for _ in range(c.window_us//100)]
    evidence=[dict(case=c.name,event=i+1,t0_ps=a,target_ps=expect[i],delay_ps=a-expect[i],
                   first_select='',first_entry='',first_command='',first_ready='',first_pa='',first_idx='',bank='',row='',
                   previous_select='',last_old_ready='',queued_before=0,service_tail=0,last_old_after='',old_selected_after=0) for i,a in enumerate(times)]
    counts=Counter();lat=0;init=Counter()
    phases=[Counter() for _ in range(len(times)+1)]
    for tick,entry,cmd,enddata,addr,rank,bank,row in struct.iter_unpack('<8Q',data):
        assert entry<=tick<=cmd<=enddata and tick>=lat
        lat=tick
        assert addr//131072==row and (addr>>16)&1==rank and addr//8192%8==bank
        j=pg.get(addr>>12,-1);which=j//1024
        if tick<=EPOCH:
            init[which]+=1
            continue
        assert tick<=end
        k=(tick-EPOCH-1)//(100*US)
        hist[k][rank*8+bank]+=1
        hist[k][('chain',which)]+=1
        if which<0:continue
        ix=(j%1024)*64+(addr%4096)//64
        assert rank==0 and bank==((meta["cpu_pages"][j]//8192)%8)
        stage=sum(tick>a for a in times)
        phases[stage][which]+=1
        for i,t0 in enumerate(times):
            if abs(tick-t0)<=3*US:
                alive.append(dict(event=i+1,select_ps=tick,entry_ps=entry,command_ps=cmd,ready_ps=enddata,pa=addr,chain=which,index=ix,rank=rank,bank=bank,row=row))
            out=evidence[i]
            if c.version==3:
                assert which==0
                if tick<=t0:out['previous_select']=tick
                elif not out['first_select']:out.update(first_select=tick,first_entry=entry,first_command=cmd,first_ready=enddata,first_pa=addr,first_idx=ix,bank=bank,row=row)
                continue
            if which==i%2:
                if tick<=t0:
                    out['previous_select']=tick
                    out['last_old_ready']=max(enddata,out['last_old_ready'] or 0)
                    if enddata>t0:out['service_tail']+=1
                elif tick<=(times[i+1] if i+1<len(times) else end):
                    out['old_selected_after']+=1;out['last_old_after']=tick
                    if entry<=t0:out['queued_before']+=1
            elif tick>t0 and not out['first_select']:
                out.update(first_select=tick,first_entry=entry,first_command=cmd,first_ready=enddata,first_pa=addr,first_idx=ix,bank=bank,row=row)
    for i,ph in enumerate(phases):assert ph[i%2 if c.version==4 else 0]>0,(i,ph)
    assert all(x['first_select'] for x in evidence)
    def vec(o):return {r*8+b:n for src,w,r,b,n,*_ in o['banks'] if src==6 and not w}
    exported=[]
    for k,ct in enumerate(hist):
        a=vec(snaps[k]);b=vec(snaps[k+1])
        assert [ct[i] for i in range(16)]==[b.get(i,0)-a.get(i,0) for i in range(16)],(k,ct,a,b)
        exported.append(dict(case=c.name,j=k+1,chain0=ct['chain',0],chain1=ct['chain',1],other=ct['chain',-1],b0=ct[0],b1=ct[1],total=sum(ct[i] for i in range(16))))
    table(dst/'service.csv',exported);table(dst/'chain_checks.csv',evidence, list(evidence[0]) if evidence else ['case','event'])
    if alive:table(dst/'around_switch.csv',alive)
    (dst/'service_receipt.json').write_text(json.dumps(dict(raw_records=len(data)//64,init=init,chain_by_phase=phases,matched_windows=len(hist),first=times),indent=1))
