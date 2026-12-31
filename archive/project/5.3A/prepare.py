"""Frozen 5.3A sample. All calculations use extracted original bytes, no simulator required."""
from common import *
from itertools import groupby
from functools import lru_cache
import bisect, shlex, configparser, math
E=25000000000; DT=100000000
cal=records(K/'calibration.csv')
cal_n=[int(r['targets']) for r in cal];cal_w=[int(r['wait']) for r in cal]
def check_cal():
    folder=K/'runs/m-calibration/attempt-01'
    r=j(folder/'run.json')
    assert r['mode']=='cpu-only' and r['roi_slices']==100 and r['roi_start']==E and r['roi_end']==E+100*DT
    assert r['dynamic_phase_us']==5000 and r['npu_start_ticks']==[None,None]
    a=records(folder/'probe_l1d_coarse.csv')
    assert len(a)==400 and [int(r['cpu']) for r in cal]==list(range(4))
    assert norm(K/'calibration.csv')[2]=='0af7141d26efe8c5fe42697742c8e762c0a0d2646889419d2f9c027e64c0ab97'
    for i in range(4):
        data=[r for r in a if int(r['cpu'])==i]
        assert [int(x['slice']) for x in data]==list(range(1,101))
        assert all(x['native_miss_ticks']==x['target_ticks'] for x in data)
        assert sum(int(x['target_ticks']) for x in data)==cal_w[i] and sum(int(x['targets']) for x in data)==cal_n[i]
@lru_cache(maxsize=60)
def raw(case):
    t=lookup[case]
    d=segpath(t)
    data=[{k:int(x) for k,x in r.items()} for r in records(d)]
    assert len(data)==400
    return data
def score(n,w,i):
    return F(w*cal_n[i],n*cal_w[i]) if n else None
def num(x):return float(x) if x is not None else NA
def choose(scores,ns,cut=32,cores=range(4)):
    vv=[i for i in cores if ns[i]>=cut and scores[i] is not None]
    if not vv:return None,None
    best=max(vv,key=lambda i:(scores[i],-i))
    return scores[best],best
def label(r,u,i):
    k=f'cpu{i}_'
    a=r[k+'inst']*u[k+'cycles'];b=u[k+'inst']*r[k+'cycles']
    assert a>0 and b>0
    return float(F(a,b)),int(10*a<9*b),int(10*a==9*b)
def meta(t):
    return dict(case=t['case'],input=t['input'],hz=int(t['hz']),addr=t['addr'],layout=t['layout'],phase_us=int(t['phase_us']),period=int(t['initial_period']),cohort=('75main' if t['kind']=='main' else t['hz']+'supp'),base_case=t['base_case'])
lookup={t['case']:t for t in getrows()}
runs={s['case']:s for s in records(M/'attempts.csv') if s['selected']=='1'}
mani={s['case']:s for s in records(M/'manifest-extra.csv')}
maskref={s['case']:s['low_mask'] for s in records(M/'low_masks.csv')}
def clock(t):
    marks=records(M/t['run']/'switches.tsv','\t')
    states={};targets=[]
    for i in (1,3):
        ms=[s for s in marks if int(s['cpu'])==i]
        off=50 if i==1 or t['layout']=='S' else 300
        ts=[E]+[E+k*1000000 for k in range(off,40000,int(t['phase_us']))]
        assert [int(s['target_tick']) for s in ms]==ts
        observed=[int(s['actual_tick']) for s in ms]
        assert all(0<=a-b==int(s['error_ps'])<DT for a,b,s in zip(observed,ts,ms))
        assert [v['state'] for v in ms]==['stream' if z%2 else 'compute' for z in range(len(ms))]
        targets.append(ts); states[i]=observed[1:]
    return states,targets
def state(ts,L,R):
    a=bisect.bisect_right(ts,L)
    if a<bisect.bisect_left(ts,R):return 'mixed'
    return 'stream' if a%2 else 'compute'
def check_case(t):
    c=t['case']; m=mani[c]; base=lookup[t['base_case']]; basepath=M/base['run']; path=M/t['run']; s=meta(t)
    assert t['mode']=='cpu-only' or t['mode']=='fixed'+t['initial_period']
    assert all(base[k]==t[k] for k in ['input','layout','phase_us','addr','hz']) and t['base_run']==base['run']
    assert base['mode']=='cpu-only' and m['seed']=='e' and mani[base['case']]['seed']=='e'
    assert runs[c]['path']==t['run'] and runs[c]['exit']=='0' and j(path/'receipt.json')['exit']==0
    rr=j(path/'run.json');bb=j(basepath/'run.json')
    assert rr['binaries']==bb['binaries'] and (path/'mapping.json').read_bytes()==(basepath/'mapping.json').read_bytes()
    assert rr['roi_start']==E and rr['roi_end']==E+400*DT and rr['roi_slices']==400 and rr['clock_period_ticks']==1000
    assert rr['cpu_count']==4 and rr['dma_policy']=='rt' and rr['budget_period']==s['period'] and not rr['online_mode']
    assert not rr['feedback'] and not rr['replay_periods'] and rr['mapping_layout']==('off' if t['addr']=='O' else t['addr'])
    assert rr['dynamic_phase_us']==s['phase_us'] and rr['blind_first_cpu3_us']==(50 if s['layout']=='S' else 300)
    cfg=configparser.ConfigParser(interpolation=None,strict=False);cfg.read(path/'config.ini')
    for i in range(2):
        assert cfg[f'system.stream{i}']['fps']==t['hz'] and cfg[f'system.npu{i}']['compute_cycles']=='256'
    for i in range(4):
        assert cfg[f'system.cpu{i}']['type']=='BaseO3CPU' and cfg[f'system.cpu{i}.isa']['type']=='RiscvISA'
    assert clock(t)[1]==clock(base)[1]
    a,b=raw(c),raw(t['base_case']); labels=[]; counts=Counter()
    old=records(segpath(t).parent/'paired_100us.csv')
    totals={};full=[];worst=10
    for jx,(r,u,v) in enumerate(zip(a,b,old,strict=True),1):
        lo=0
        assert r['slice']==u['slice']==jx and r['begin_tick']==u['begin_tick']==E+(jx-1)*DT and r['end_tick']==u['end_tick']==E+jx*DT
        assert u['dma_budget.grants']==0 and u['dma_budget.slots']==0
        if t['mode']!='cpu-only':assert r['dma_budget.slots']>0
        for i in range(4):
            k=f'cpu{i}_'
            assert r[k+'native_miss_ticks']==r[k+'target_ticks']>=r[k+'cross_ticks']>=0
            assert r[k+'targets']>=r[k+'cross_targets']>=0
            assert r[k+'cycles']==u[k+'cycles']==100000
            ratio,low,equal=label(r,u,i)
            assert ratio==float(v[k+'ratio'])
            lo|=low<<i; counts[i]+=low; counts['equal']+=equal
            worst=min(worst,ratio)
        assert lo==int(v['mask'],16) and bool(lo)==bool(int(v['low']))
        labels.append(lo)
    for i in range(4):
        k=f'cpu{i}_'
        for src,prefix in ((a,''),(b,'base_')):
            for field in ('inst','cycles'):
                key=k+field
                assert sum(x[key] for x in src)==int(t[prefix+key])
        v=F(int(t[k+'inst'])*int(t['base_'+k+'cycles']),int(t['base_'+k+'inst'])*int(t[k+'cycles']))
        assert float(v)==float(t[k+'ratio']) and counts[i]==int(t['low'+str(i)])
        full.append(v)
    total=sum(bool(x) for x in labels)
    length=max([len(list(g)) for key,g in groupby(labels,bool) if key]+[0])
    assert worst==float(t['worst_100us']) and float(min(full))==float(t['min_ipc'])
    assert total==int(t['low_slices']) and sum(counts[i] for i in range(4))==int(t['low_core_slices']) and length==int(t['longest_low_slices'])
    assert ''.join(format(n,'x') for n in labels)==maskref[c]
    assert int(min(full)>=F(9,10))==int(t['cpu_pass'])
    if t['mode']!='cpu-only':assert int(min(full)>=F(9,10) and total<=40 and int(t['isp_loss'])==int(t['display_loss'])==0)==int(t['pass40'])
    return dict(**s,role=t['mode'],run=t['run'],base_run=t['base_run'],segments=len(a),low=total,low_core=sum(counts[i] for i in range(4)),equal=counts['equal'],longest=length,program_pair=1,mapping_pair=1,seed=m['seed'],clock_pair=1,mask_diff=0,aggregate_diff=0,stats_sha256=runs[c]['stats_sha256'])
def produce(t):
    case=t['case'];d=meta(t); a,b=raw(case),raw(t['base_case']);st,nom=clock(t);bst,_=clock(lookup[t['base_case']])
    rows=[]; streak=0
    for r,u in zip(a,b):
        ix=r['slice']; k=ix-1;L=r['begin_tick'];R0=r['end_tick'];mask=0;vv={};ns=[];ss=[];valid=0
        for i in range(4):
            p=f'cpu{i}_'; ratio,low,_=label(r,u,i);mask|=low<<i
            n,w=r[p+'targets'],r[p+'target_ticks']
            ns.append(n);ss.append(score(n,w,i))
            if n>=32:valid|=1<<i
            fields={'inst':'inst','cycles':'cycles','targets':'targets','wait':'target_ticks','cross':'cross_targets','cross_wait':'cross_ticks','miss':'native_misses'}
            for prefix,src in [('',r),('u_',u)]:
                vv.update({prefix+p+x:src[p+y] for x,y in fields.items()})
            vv[p+'ratio']=ratio;vv[p+'score']=num(ss[-1])
            vv[p+'phase']=state(st[i],L,R0) if i in st else 'pointer'
            vv['u_'+p+'phase']=state(bst[i],L,R0) if i in bst else 'pointer'
        sig,win=choose(ss,ns)
        streak=streak+1 if sig is not None and sig<F(105,100) else 0
        rows.append(dict(**d,idx=ix,begin_tick=L,end_tick=R0,mask=mask,y=int(bool(mask)),next_y=NA,next_mask=NA,onset=NA,
           score=num(sig),leader=NA if win is None else win,alarm=int(sig>F(112,100)) if sig is not None else NA,
           valid_mask=valid,score_num=sig.numerator if sig is not None else NA,score_den=sig.denominator if sig is not None else NA,low_streak=streak,
           phase1_target=state(nom[0][1:],L,R0),phase3_target=state(nom[1][1:],L,R0),**vv))
    for x,y in zip(rows,rows[1:]):
        x.update(next_y=y['y'],next_mask=y['mask'],onset=int(not x['y'] and y['y']))
    return rows
def build(dest):
    frozen();check_cal()
    assert len(lookup)==54
    selected=[t for t in lookup.values() if t['mode']!='cpu-only']
    assert len(selected)==42 and len(set(t['base_case'] for t in selected))==12
    assert Counter(meta(t)['cohort'] for t in selected)=={'75main':30,'75supp':6,'90supp':6}
    checked=[check_case(t) for t in lookup.values()]
    write(dest/'pairing.csv',checked)
    windows=[r for t in selected for r in produce(t)]
    assert len(windows)==16800 and sum(r['next_y']!=NA for r in windows)==16758
    write(dest/'windows.csv',windows)
    print('PASS original 5.2: 54 runs, 42 fixed, 12 U, 400 windows/run, 16800 mixed, 16758 adjacent, 67200 CPU windows')
    print('PASS: sum, clock, mapping, labels, ratios, exact 90% equality and low masks; calibration target sums agree')
    return windows
if __name__=='__main__':build(T)
