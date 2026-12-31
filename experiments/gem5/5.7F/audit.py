"""Read-only raw validation of native counter deltas, gates, progress and finite request traces.
Derived output lives under analysis/<case>/<attempt>. No native counters are edited.
"""
import argparse,csv,hashlib,json,sys,subprocess,traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from analysis_plan import *
from analysis_plan import official
from archive_io import now,write_json,digest
from native_support import (config,diff,open_raw,parse_stats,result_rows,table,verify_interval,unpack,DMA_REGION,device_state)
from audit_native import clocks,hardware,verify_dram_and_sources
from trace_parser import parse
import audit_native
from itertools import groupby

def load(p):return json.loads(p.read_text())
def output(c):
    return (reference(c) if c.kind=='reuse' else BATCH)/'analysis'/c.name/official(c).name
def gate_check(c,run,rows):
    with open_raw(run,'edges.jsonl') as f: edges=[json.loads(line) for line in f]
    with open_raw(run,'switch_control.jsonl') as f: switches=[json.loads(line) for line in f]
    from gate_audit import verify_choices
    active,periods,widths,report=verify_choices(c,run,rows,edges,output(c))
    micro=c.mode in ONLINE
    ts=list(range(0,c.window_us+1,100))
    if micro:ts=sorted(set(ts+list(range(0,c.window_us,20))+list(range(c.block,c.window_us,20))))
    if c.role in MORE:ts=sorted(set(ts+list(range(8,c.window_us,20))+list(range(12,c.window_us,20))))
    if c.role in DROLES:ts=sorted(set(ts+list(range(16,c.window_us,20))))
    assert ts==[e[0] for e in edges]
    commands=[]
    tally=Counter()
    bounds=[0,5000,10000,15000,20000,25000,40000]
    for i,(t,g,m,_,_,p) in enumerate(edges):
        assert g[0]==EPOCH+t*US and g[2]==0
        if t%100==0:
            assert g==rows[t//100]['gate'] and [m,0]==rows[t//100]['after'] and p==rows[t//100]['after_period']
        target=periods[min(t//100,len(periods)-1)]
        mask=0
        if micro and t<c.window_us and t%20<widths[t//100]:
            who=active[t//100]
            if who!='off':
                mask=1<<(t//20%2 if who=='rr' else int(who))
        if t==c.window_us: mask=g[1] # terminal post-event observation, no new command
        assert (m,p)==(mask,target)
        if i==0:
            assert g[5]==c.period and g[1]==0
            assert g[4]==(0 if c.mode=='cpu-only' else EPOCH+(c.period-50000%c.period)*1000),(c.name,g)
        if (m,p)!=(g[1],g[5]):
            post=g.copy()
            post[1]=m;post[5]=p
            commands.append([t,g,post])
        if i+1==len(edges):break
        nxt,b,after,*_=edges[i+1]
        assert b[1]==m and b[5]==p and (not g[4] or g[4]>g[0])
        n=(1+(b[0]-g[4])//(p*1000)) if g[4] and b[0]>=g[4] else 0
        assert b[4]==g[4]+n*p*1000
        d=[y-x for x,y in zip(g,b)]
        assert n==d[6]==d[7]+d[8]+d[9]==sum(d[10:14])+d[8] and min(d[6:])>=0
        assert d[7]==sum(d[18:22]) and d[9]==sum(d[14:16]) and d[16:18]==[0,0]
        assert d[12:14]==d[20:22]
        for j in range(2):
            assert d[10+j]==d[14+j]+d[18+j]
            if m&(1<<j):
                assert d[18+j]==0
                tally['mask%d_us'%j]+=nxt-t
            else:assert d[14+j]==0
        if n and b[4]-p*1000==b[0] and (after!=m or edges[i+1][-1]!=p):tally['same_tick']+=1
    assert commands==switches
    assert tally['mask0_us']+tally['mask1_us']==sum(widths)*5
    return dict(**report,edges=len(edges),actions=len(commands),same_tick=tally['same_tick'],mask0_us=tally['mask0_us'],mask1_us=tally['mask1_us'],
                initial_offset_ps=edges[0][1][4]-EPOCH if c.mode!='cpu-only' else '',max_opportunity_error=0)

def statecheck(c,raw):
    previous={}
    rows=[]
    for si,r in enumerate(raw):
        assert len(r['request_state'])==2
        for j,(x,s) in enumerate(zip(r['request_state'],r['npu'])):
            assert len(x)==50 and x[0]==r['tick'] and x[8:10]==s[:2] and x[12:15]==[s[3],s[4],s[2]]
            assert x[1]==x[2]+x[3]+x[9] and x[2]+x[3]==x[4]+x[5]+x[8] and x[6]-x[7]==x[9]
            assert x[8]<=8 and x[9]<2
            wi=x[21]
            partial=x[27]%4+x[33]%4
            ow=x[39]+x[45]
            pending=wi+4*(x[13]-x[14])+partial+ow
            assert x[1]==20*x[14]+pending,(c.name,si,j,x)
            assert x[5]==16*x[14]+x[40]+x[46]
            if j in previous:
                a,old,credit=previous[j]
                assert [u-v for u,v in zip(x[1:8],a[1:8])]==[u-v for u,v in zip(s[5:12],old[5:12])]
                rows.append(dict(slice=si,npu=j,issued=x[1]-a[1],tiles=x[14]-a[14],uncompleted_credit_delta=pending-credit,
                      weight=wi,partial_x=partial,fetch_ahead=x[13]-x[14],issued_y=ow,retained=x[9],inflight=x[8]))
            previous[j]=(x,s,pending)
    return rows

def audit(c):
    global EPOCH
    import service,gate_audit
    EPOCH=audit_native.EPOCH=gate_audit.EPOCH=service.EPOCH=c.epoch_ms*1000*US
    run=official(c)
    assert run
    dst=output(c)
    dst.mkdir(exist_ok=True,parents=True)
    if (dst/'audit.json').exists():return load(dst/'audit.json')
    meta=load(run/'run.json')
    cfg=hardware(c,run,meta)
    assert cfg['system.npu0']['request_trace_tiles']=='10'
    marks=clocks(c,run)
    m=load(run/'mapping.json')
    from address_layout import addresses,page_hash
    if c.version<=2:from single_address_layout import addresses
    p,q,cpu=addresses(c.layout,m['pool_base'])
    assert m['layout']==c.layout and m['cpu_pages']==cpu and m['npu_pages']==[p,q] and m['cpu_map_sha256']==page_hash(cpu)
    assert m['cached'] and m['cpu_va']==0x60000000 and len(set(p+q+cpu))==34+1024*(1+(c.version>=3))
    if c.group=='dual':
        u=addresses('B000_1024',m['pool_base'])[2]
        if c.kind=='main':
            from addrF import ROW_STRIDE
            u=[a+512*ROW_STRIDE for a in addresses('B1024_000' if c.cpu2_bank=='H0' else 'B000_1024',m['pool_base'])[2]]
            assert m['pool_pages']==40960 and max(u)+4096<=m['pool_base']+40960*4096
        assert m['cpu2_cached'] and m['cpu2_va']==m['cpu_va'] and u==m['cpu2_pages']
        assert m['cpu2_map_sha256']==page_hash(u) and len(set(cpu+p+q+u))==2082
    else:assert not m.get('cpu2_pages')
    if historical(c):
        prior=load(historical(c)/'mapping.json')
        assert m==dict(prior,layout=c.layout)
    with open_raw(run,'simulation.log') as f:log=f.read()
    schema=load(run/'probe_schema.json')
    regions=sorted((int(a),int(b),name,int(src)) for a,b,name,src in DMA_REGION.findall(log))
    assert len(regions)==4
    for i,(a,b,name,src) in enumerate(regions):
        assert a%4096==b%4096==0 and (not i or a>=regions[i-1][0]+regions[i-1][1])
        assert schema['requestors'][src]==name.removeprefix('system.')
    with open_raw(run,'probe.jsonl') as f:raw=[json.loads(line) for line in f]
    assert len(raw)==meta['probe_rows']==c.window_us//100+1 and not meta['feedback']
    assert [p['tick'] for p in raw]==list(range(EPOCH,meta['roi_end']+1,100*US))
    gate=gate_check(c,run,raw)
    table(dst/'credits.csv',statecheck(c,raw))
    points=[unpack(x,schema) for x in raw]
    for a,b in zip(points,points[1:]):verify_interval(a,b,False)
    workkeys={k:'system.cpu0.commit.committedInstType_0::'+k for k in ('MemRead','MemWrite','IntAlu','IntMult','total')}
    workkeys.update(loads='system.cpu0.commitStats0.numLoadInsts',stores='system.cpu0.commitStats0.numStoreInsts')
    workkeys.update({'cpu2_'+k:f.replace('cpu0','cpu2') for k,f in list(workkeys.items())})
    native=parse_stats(run,set(workkeys.values()))
    assert list(native)==list(range(100*US,(c.window_us+100)*US,100*US))
    segments=verify_dram_and_sources(c,points,native,dst)
    result=result_rows(c,run if c.group!='R' else BATCH/'ref'/c.name,points,native,meta,log)
    if c.group=='R':result['path']=os.path.relpath(run,BATCH)
    for i in range(4):
        for field in ('inst','cycles','native_misses','native_miss_ticks','targets','target_ticks','cross_ticks','cross_targets'):
            k=f'cpu{i}_{field}'
            assert result[k]==sum(row[k] for row in segments)
    if c.mode!='cpu-only':
        logp=next(run.glob('simulation.log*'))
        req,tiles,trace=parse(logp,10)
        write_json(dst/'trace.json',trace)
        assert trace['errors']==0 and len(req)==408 and len(tiles)==20,(c.name,trace['failures'][:3])
        assert all(r['final_state']=='response' and r['bytes']==64 for r in req)
        table(dst/'requests.csv',req);table(dst/'tiles.csv',tiles)
        result['trace_rejections']=sum(r['rejections'] for r in req)
    if historical(c):
        old=historical(c)
        with open_raw(old,'probe.jsonl') as f:
            prior=[json.loads(x) for x in f]
        assert len(prior)==len(raw)
        for i,(cur,was) in enumerate(zip(raw,prior)):
            bad=[k for k,v in was.items() if cur.get(k)!=v]
            assert not bad,(c.name,i,bad)
        assert (run/'switches.tsv').read_bytes()==(old/'switches.tsv').read_bytes()
        old_stats=parse_stats(old,set(workkeys.values()))
        assert set(old_stats)==set(native)
        for i,(tick,snap) in enumerate(native.items()):
            other=old_stats[tick]
            bad=[k for k in set(other)|set(snap) if other.get(k,0)!=snap.get(k,0)]
            assert not bad,(c.name,i,bad[:10])
        write_json(dst/'regression.json',dict(case=c.name,reference=str(old),snapshots=len(prior),native_segments=len(old_stats),
                  native_fields=sum(len(d) for d in native.values()),switches_equal=1,differences=0))
    for row,a,b in zip(segments,points,points[1:]):
        for i,(start,end) in enumerate(zip(device_state(a),device_state(b))):
            for j,k in enumerate(('new','accept','response','rejected','retry','inflight_delta','retained_delta')):
                row[f'device{i}_{k}']=end[j]-start[j]
        for k in ('gate_idle','natural_idle','blocked0','blocked1'):row[k]=b['gate'][k]-a['gate'][k]
    for j,r in enumerate(segments,1):
        snap=native[j*100*US];old=native.get((j-1)*100*US,{})
        for k,f in workkeys.items(): r['work_'+k]=snap.get(f,0)-old.get(f,0)
    table(dst/'segments_100us.csv',segments)
    result.update(gate,**dict(max_error_ps=max(t1-t0 for core in marks.values() for t0,t1,_ in core),
               switch_count=len(marks[1])+len(marks[3]),checked_at=now()))
    if c.mode in ('ps39','ps40'):
        # This is the only interface from the joint run to the PM generator.
        n=sum(int(r['pulse']) for r in csv.DictReader((dst/'execution.csv').open()))
        assert n==result['pulses'] and 0<=n<=40
        (dst/'pulse_count.txt').write_text(str(n)+'\n',encoding='ascii')
    from service import check
    check(c,run,dst,raw)
    write_json(dst/'audit.json',result)
    return result

def task(name):
    try:
        c=next(x for x in all_cases() if x.name==name)
        r=audit(c)
        print(now(),name,'PASS',r['intervals_checked'],flush=True)
        return True
    except Exception:
        traceback.print_exc()
        print(now(),name,'FAIL',flush=True)
        return False

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('cases',nargs='*')
    p.add_argument('--jobs',type=int,default=4)
    args=p.parse_args()
    names=args.cases or [c.name for c in all_cases() if official(c)]
    assert names
    with ProcessPoolExecutor(max_workers=args.jobs) as pool: success=list(pool.map(task,names))
    raise SystemExit(int(not all(success)))
