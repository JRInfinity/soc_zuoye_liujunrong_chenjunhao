"""Reconstruct window-at-end signals using integer measurements (no future-IPC model input)."""
from base_scores import *
from native_support import open_raw
from gate_audit import select
import gzip, statistics,io
NA='NA'
def frac(a,b):return F(a,b) if b else NA
def diff6(curr,prev):
    v=[[v-u for u,v in zip(a,b)] for a,b in zip(prev,curr)]
    assert min(map(min,v))>=0
    return v
def getp(v):
    n=list(map(sum,v));allq={}
    if min(n[4:])>=32:
        for i in range(4):
            if n[i]<32:continue
            for j in [4,5]:
                allq[i,j-4]=F(sum(x*y for x,y in zip(v[i],v[j])),n[i]*n[j])
    best=max(allq,key=allq.get,default=None)
    return dict(P=allq.get(best,NA),p_cpu=best[0] if best else NA,p_npu=best[1] if best else NA,
       p_mask=sum(1<<i for i in range(4) if (i,0) in allq),
       **{f'R{i}{j}':allq.get((i,j),NA) for i in range(4) for j in range(2)},
       **{f'past5_{i}':n[i] for i in range(6)})
def clocks57(run,program):
    expected=[q for q in csv_rows(BATCH/'firmwareC/markers_expected.csv') if q['name']==program]
    times={i:[] for i in (0,1,3)}
    for path in ('switches.tsv','cpu0_phase.tsv'):
        if path.startswith('cpu0') and not expected:
            assert not (run/path).exists()
            continue
        with (run/path).open() as f:
            for row in csv.DictReader(f,delimiter='\t'):
                cpu=int(row.get('cpu',0));k=int(row.get('index',row.get('phase_index')))
                t,a=int(row['target_tick']),int(row['actual_tick'])
                assert len(times[cpu])==k and 0<=a-t<50*US
                if cpu==0:
                    assert t==int(expected[k]['target_ns'])*1000 and row['state']==expected[k]['state']
                else:assert row['state']==['compute','stream'][k%2]
                times[cpu].append((a,row['state'],a-t))
    assert len(times[0])==len(expected)
    assert len(times[1])==len(times[3])==81
    return times
def phase(t,lo,hi):
    if not t:return 'steady'
    if any(lo<a<=hi for a,_,_ in (t if t[0][1]=="stream" else t[1:])):return 'mixed'
    return next((s for a,s,_ in reversed(t) if a<=lo),"compute")
def extract(c,base,score,flags,cal):
    prog,bank=c.program,c.bank;dest=output(c);run=official(c)
    service=csv_rows(dest/'service.csv')
    clocks=clocks57(run,prog)
    clocks[2]=[]
    if c.cpu2_program.startswith('T'):
        exp=[q for q in csv_rows(BATCH/'firmwareF/markers_expected.csv') if q['name']==c.cpu2_program]
        for idx,(a,q) in enumerate(zip(csv.DictReader((run/'cpu2_phase.tsv').open(),delimiter='\t'),exp,strict=True)):
            u,v=int(a['target_tick']),int(a['actual_tick'])
            assert int(a['idx'])==idx and int(q['index'])==idx
            assert int(q['target_ns'])*1000==u and a['state']==q['state'] and 0<=v-u<50*US
            clocks[2].append((v,a['state'],v-u))
    else:assert not (run/'cpu2_phase.tsv').exists()
    ex=csv_rows(dest/'execution.csv')
    names=load(run/'probe_schema.json')['requestors']
    with open_raw(run,'probe.jsonl') as f:v=[select(json.loads(line),names) for line in f]
    zero=[[0]*16 for _ in range(6)]
    out=[]
    for k,(r,b,e) in enumerate(zip(read(c),read(base),ex,strict=True),1):
        d=diff6(v[k],v[k-1]);n=list(map(sum,d))
        p=getp(diff6(v[k],v[k-5]) if k>=5 else zero)
        if 5<=k<400:
            assert (str(p['P']) if p['P']!=NA else '')==ex[k]['P']
        assert int(service[k-1]['total'])==n[0]
        z=dict(case=c.name,program=prog,layout=bank,role=c.role,slice=k,base_case=base.name,
            **p,gate=int(e['gate']),width=int(e['width']),matched=int(e['matched']),quiet=int(e['quiet']),dense=int(e['dense']),first_block_tick=e['first_block_tick'],first_block_npu=e['first_block_npu'],mask=flags['low_mask'][k-1],blocked=r['gate_idle'],slots=int(e['slots']),
            grants=int(e['grants']),tiles0=r['npu0.completedTiles'],tiles1=r['npu1.completedTiles'],
            isp_loss=r['stream0.overflowLines'],display_loss=r['stream1.underflowLines'],
            npu0=int(e['npu0']),npu1=int(e['npu1']),isp=int(e['isp']),display=int(e['display']),
            **{f'cpu{i}_state':phase(m,r['begin_tick'],r['end_tick']) for i,m in clocks.items()},
            **{f'bank{i}':'|'.join(map(str,row)) for i,row in enumerate(d)})
        # Dedicated action fields exist only in the activity controllers.
        if c.role in ('U','F40','P40'):z.update(matched=0,quiet=0,dense=0)
        valid={}
        for i,(ct,cw) in enumerate(cal):
            key=f'cpu{i}_'
            count=r[key+'targets'];ticks=r[key+'target_ticks']
            if count>=32:valid[i]=F(ticks*ct,count*cw)
            z.update({f'reads{i}':n[i],f'M{i}':frac(n[i]*1000,r[key+'inst']),f'targets{i}':count,
                f'S{i}':valid.get(i,NA),'base_'+key+'inst':b[key+'inst'],'base_'+key+'cycles':b[key+'cycles']})
        z['S']=max(valid.values(),default=NA)
        z['s_cpu']=max(valid,key=valid.get,default=NA)
        z['s_mask']=sum(1<<i for i in valid)
        if 5<=k<400:assert (str(z['S']) if valid else '')==ex[k]['S']
        assert r['work_MemRead']==r['work_loads'] and r['work_MemWrite']==r['work_stores'],(c.name,k,r)
        for i,prefix,pr in ((0,'work_',prog),(2,'work_cpu2_',c.cpu2_program)):
            if pr=='pointer-O':continue
            L,T=r[prefix+'loads'],r[prefix+'stores']
            assert r[prefix+'MemRead']==L and r[prefix+'MemWrite']==T
            if pr.startswith(('I','J','K','L')):
                nc=int(pr[1:])//4
                assert abs(r[f'cpu{i}_inst']-(3+nc*4)*L)<=2+nc*4 and L>0
                assert abs(r[prefix+'IntMult']-nc*L)<=nc
            if pr.startswith('T'):
                assert not T
                if z['cpu2_state']=='compute':assert r[prefix+'IntMult']>0 and L<=1
                if z['cpu2_state']=='chase':assert L>0 and abs(r[prefix+'IntMult']-9*L)<=15
            if pr.startswith('V'):
                assert abs(L-T)<=1 and T>0
        out.append(z|r)
    return out,clocks
