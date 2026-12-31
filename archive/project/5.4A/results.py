"""Build the preregistered layout and directional comparisons. Uses observed scheduled vectors."""
from banks import *
import base_scores,by_source
from itertools import combinations
from math import ceil
from schedule import B1,B2,key
codes=('L','M','H')
def stat(v):
    z=sorted(F(x) for x in v if x!=NA)
    return [len(z)]+([float(z[ceil(len(z)*q/100)-1]) for q in [5,50,95]] if z else [NA]*3)
def quant(x):
    b={}
    for nm in ['A','A0','D0','A1','A2','A3','D1','D2','D3']:
        v=[r[nm+'_exact'] for r in x]
        a,r5,r50,r95=stat(v)
        b.update({nm+'_n':a,nm+'_missing':len(v)-a,nm+'_p05':r5,nm+'_p50':r50,nm+'_p95':r95})
    for nm,cs in [('leader','0123'),('choice','01a'),('A_band','LMH'),('A_frozen','LMH')]:
        for k in [*cs,NA]:b[nm+'_'+k]=sum(r[nm]==k for r in x)
    return b
def enrich(c,base):
    r,mask=base_scores.score(c,base)
    if c.mode=='cpu-only': r['cpu_pass']='' # U is a denominator, never a candidate
    s=output(c); u=output(base)
    m=official(c);b=official(base)
    cfg=load(m/'run.json');ref=load(b/'run.json')
    assert cfg['binaries']==ref['binaries'] and cfg['workbegin_ticks']==ref['workbegin_ticks']
    assert cfg['mapping_layout']==c.addr and cfg['dynamic_phase_us']==500
    assert cfg['budget_period']==c.period and cfg['dma_policy']=='rt'
    assert r['segments']==400 and not any(load(s/'audit.json')[f'borrowed{i}'] for i in range(2))
    sig=csv_rows(s/'overlap_100us.csv');a=csv_rows(s/'overlap_full.csv')[0]
    assert a['case']==c.name and len(sig)==400
    co=counts(c.addr);r.update(b0=co[0],b1=co[1],page_counts=pipe(co),npu_requests=r['npu0_requests']+r['npu1_requests'])
    r.update({('roi_'+k if k in ('choice','vote0','vote1','vote2','vote3') else k):v for k,v in a.items() if k not in ['c0','c1','c2','c3','n0','n1']})
    src=by_source.check(c)
    measures={}
    for i in range(4):
        v=next(x for x in src if x['source']==f'cpu{i}.data' and x['rw']=='R')
        assert v['scheduled']==int(r[f'c{i}_services']) and a['c'+str(i)]==v['actual']
        for p in ('','base_'):
            r[f'{p}cpu{i}_ipc']=r[f'{p}cpu{i}_inst']/r[f'{p}cpu{i}_cycles']
        r.update({f'cpu{i}_rd':v['scheduled'],f'cpu{i}_hits':v['hit'],f'cpu{i}_conflict':v['conflict'],f'cpu{i}_closed':v['closed'],
            f'cpu{i}_hits_per_k':1000*v['hit']/v['scheduled'],f'cpu{i}_conflict_per_k':1000*v['conflict']/v['scheduled']})
        if i==0:r['cpu0_outside']=v['outside']
    for j in [0,1]:
        v=[x for x in src if x['source']==f'npu{j}']
        assert sum(x['scheduled'] for x in v)==int(r[f'n{j}_services'])
        for d in 'RW':
            r[f'npu{j}_scheduled_{d}']=sum(x['scheduled'] for x in v if x['rw']==d)
    agg=quant(sig)
    paired=csv_rows(s/'paired_100us.csv')
    slices=[]
    for k,(v,dep) in enumerate(zip(sig,paired,strict=True),1):
        assert int(v['slice'])==int(dep['slice'])==k
        slices.append({**v,**dep})
    return r,mask,src,dict(case=c.name,**agg),slices

import bank_control
def reduce_signals(series):
    vectors=[]
    for r in series:
        vectors.append(list(transpose(r).values()))
    for k in range(5,400):
        sums=[[sum(x) for x in zip(*(v[i] for v in vectors[k-5:k]))] for i in range(6)]
        yield bank_control.decide(sums,'prr',0)
def group_scores(partial=False):
    todo=[c for c in mains() if ready(c) and ready(Case(c.addr,'cpu-only')) and ready(Case(c.addr,'fixed40'))]
    if not partial:assert len(todo)==45
    dest=BATCH/'progress-tables'/str(len(todo)) if partial else BATCH
    dest.mkdir(parents=True,exist_ok=True)
    summary=[];masks=[];sources=[];quants=[];joined=[];signals=[];refs={};regs=[];lag=[]
    for c in todo:
        d=output(c)
        r,mask,src,q,segments=enrich(c,Case(c.addr,'cpu-only'))
        if historical(c):regs.append(load(d/'regression.json'))
        r.update(origin='new',attempt=official(c).name,block_us=c.block if c.mode in ONLINE else 0)
        audit=load(d/'audit.json')
        r.update({k:audit[k] for k in 'gate_windows changes only0 only1 rr abstain missing decisions fallback windows_blocked actions edges'.split()})
        ex=csv_rows(d/'execution.csv')
        assert len(ex)==400
        while_first=[x for x in ex if x['first_block_tick']]
        r['first_block_tick']=while_first[0]['first_block_tick'] if while_first else ''
        r['action_code']=''.join({'rr':'r','off':'-','0':'0','1':'1'}[x['action']] for x in ex)
        r['gate_code']=''.join(x['enable'] for x in ex)
        assert r['gate_code'].count('1')==r['gate_windows']
        if c.mode in ACTIVE:
            assert r['decisions']==395 and r['gate_code'][:5]=='00000'
        for segment,control in zip(segments,ex):
            assert segment['blocked']==control['blocked']
            joined.append(dict(segment,**{'act_'+k:v for k,v in control.items() if k not in ('case','slice')}))
        if c.mode!='cpu-only':
            seq=list(reduce_signals(segments))
            if c.addr not in refs:
                assert c.mode=='fixed40'
                refs[c.addr]=seq
            ref=refs[c.addr]
            for i,z in enumerate(seq,5):
                actual=ex[i]
                if c.mode in ACTIVE:
                    assert all(str(z[k])==actual[k] for k in ['A','P','v0','v1','valid'])
                    assert i>5 or z==ref[0]
                signals.append(dict(case=c.name,t_us=i*100,n=pipe(z['n']),A=z['A'],P=z['P'],D=pipe(z['D']),
                         valid=z['valid'],votes0=z['v0'],votes1=z['v1'],vote=z['direction'],action=actual['action'],
                         controller=int(c.mode in ACTIVE),first_block_tick=actual['first_block_tick']))
            def change(key):return sum(z[key]!=u[key] for z,u in zip(seq,ref))
            def flips(key,threshold):
                return sum((F(a[key])>threshold)!=(F(b[key])>threshold) for a,b in zip(seq,ref) if NA not in (a[key],b[key]))
            def rangeval(key,func):return float(func(F(a[key]) for a in seq if a[key]!=NA))
            r['vote0']=sum(v['direction']=='0' for v in seq) if r['decisions'] else 0
            r['vote1']=sum(v['direction']=='1' for v in seq) if r['decisions'] else 0
            assert r['abstain']+r['vote0']+r['vote1']==r['decisions']
            lag.append(dict(case=c.name,fixed40=Case(c.addr,'fixed40').name,matched_t=395,
                            n_changed=change('n'),eligible_changed=change('valid'),mean_changed=change('A'),peak_changed=change('P'),
                            D_changed=change('D'),vote_changed=change('direction'),A25_flip=sum((F(a['A'])>=F(1,4))!=(F(b['A'])>=F(1,4)) for a,b in zip(seq,ref) if NA not in (a['A'],b['A'])),
                            P80_flip=flips('P',F(4,5)),P85_flip=flips('P',F(17,20)),P90_flip=flips('P',F(9,10)),
                            A_min=rangeval('A',min),A_max=rangeval('A',max),P_min=rangeval('P',min),P_max=rangeval('P',max)))
        else:r.update(vote0=0,vote1=0)
        r['P_full']=max((F(r[f'A{i}_exact'])+abs(F(r[f'D{i}_exact']))/2 for i in range(4) if r[f'A{i}_exact']!=NA),default=NA)
        summary.append(r);masks.append(mask);sources.extend(src);quants.append(q)
        print(c.name,r['tiles'],r['pass40'],r['low_slices'],r['gate_windows'],r['changes'])
    if not partial:assert len(regs)==16 and len(joined)==18000 and len(signals)==15800
    for fn,rows in dict(summary=summary,low_masks=masks,service=sources,distribution=quants,regression=regs,gate_influence=lag,rolling=signals,joined_100us=joined).items():table(dest/(fn+'.csv'),rows)
    print(now(),len(summary),'scored',dest)
if __name__=='__main__':group_scores('--partial' in sys.argv)
