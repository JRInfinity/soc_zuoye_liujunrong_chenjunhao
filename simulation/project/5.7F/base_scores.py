"""Exact integer scoring from the independent 100 us segment export."""
import csv,sys,json,os
from pathlib import Path
from itertools import groupby
from fractions import Fraction as F
from collections import defaultdict
from analysis_plan import *
from analysis_plan import official
from native_support import csv_rows,table
from audit import load,output

def read(c):
    rows=[{k:int(v) for k,v in r.items()} for r in csv_rows(output(c)/'segments_100us.csv')]
    assert [r['slice'] for r in rows]==list(range(1,401))
    return rows

def score(c,base):
    EPOCH=c.epoch_ms*1000*US
    a=load(output(c)/'audit.json')
    b=load(output(base)/'audit.json')
    x,y=read(c),read(base)
    assert base.input==c.input and b['mode']=='cpu-only' and b['grants']==0
    assert (official(c)/'mapping.json').read_bytes()==(official(base)/'mapping.json').read_bytes()
    flags=[];ints=[];full=[];masks=[];detail=[];maxima=[]
    total={};vmin=[]
    for i in range(4):
        k=f'cpu{i}_inst';cy=f'cpu{i}_cycles'
        total[k]=a[k]
        total[cy]=a[cy]
        total['base_'+k]=b[k]
        total['base_'+cy]=b[cy]
        assert a[cy]==b[cy]==40000000 and a[k]>0 and b[k]>0
        full.append(F(a[k]*b[cy],b[k]*a[cy]))
    for j,(cur,ref) in enumerate(zip(x,y,strict=True)):
        assert (cur['begin_tick'],cur['end_tick'])==(ref['begin_tick'],ref['end_tick'])==(EPOCH+j*100*US,EPOCH+(j+1)*100*US)
        flag=0
        ratios=[]
        for i in range(4):
            k=f'cpu{i}_inst';cy=f'cpu{i}_cycles'
            r=F(cur[k]*ref[cy],ref[k]*cur[cy])
            if 10*r.numerator<9*r.denominator:flag|=1<<i
            ratios.append(r)
        masks.append(flag)
        vmin.append(min(ratios))
        detail.append(dict(case=c.name,slice=j+1,begin_us=j*100,end_us=(j+1)*100,
              **{f'cpu{i}_ratio':float(r) for i,r in enumerate(ratios)},mask=format(flag,'x'),low=int(bool(flag)),
              npu0=cur['npu0.completedTiles'],npu1=cur['npu1.completedTiles'],slots=cur['dma_budget.slots'],
              grants=cur['dma_budget.grants'],blocked=cur['gate_idle'],isp_loss=cur['stream0.overflowLines'],
              display_loss=cur['stream1.underflowLines']))
    table(output(c)/'paired_100us.csv',detail)
    low=sum(bool(z) for z in masks)
    streak=max((len(list(g)) for value,g in groupby(masks,bool) if value),default=0)
    cpu_ok=min(full)>=F(9,10)
    media_ok=not (a['isp_loss'] or a['display_loss'])
    combined=cpu_ok and media_ok
    n0,n1=a['npu0_tiles'],a['npu1_tiles']
    n=n0+n1
    is_base=c.mode=='cpu-only'
    assert is_base==(n==0)
    if not is_base:
        assert a['isp_due']==a['display_due']==c.hz*1080*40//1000
        assert a['display_delivered']+a['display_loss']==a['display_due']
        assert a['grants']==sum(a[s+'_requests'] for s in ['isp','display','npu0','npu1'])
    out=dict(case=c.name,input=c.input,kind=c.kind,mode=c.mode,hz=c.hz,addr=c.layout,layout=c.layout,phase_us=500,
          initial_period=c.period,block_us={'P40':4,'P8':8,'P12':12,'U':0,'F40':0}.get(c.role,'vary'),
          run=a['path'],base_case=base.name,base_run=b['path'],segments=len(x),**total,
          **{f'cpu{i}_ratio':float(r) for i,r in enumerate(full)},min_ipc=float(min(full)),min_core=full.index(min(full)),
          worst_100us=float(min(vmin)),low_slices=low,low_core_slices=sum(z.bit_count() for z in masks),longest_low_slices=streak,
          **{f'low{i}':sum((z>>i)&1 for z in masks) for i in range(4)},npu0_tiles=n0,npu1_tiles=n1,
          tiles=n,tiles_per_s=n*25,npu0_share=n0/n if n else '',npu1_share=n1/n if n else '',
          max_gap0_us=a['npu0_max_gap_ps']/US if n else '',max_gap1_us=a['npu1_max_gap_ps']/US if n else '',
          **{k:a[k] for k in ('isp_loss','display_loss','isp_due','display_due','isp_delivered','display_delivered','slots','grants',
             'natural_idle','gate_idle','blocked0','blocked1','mask0_us','mask1_us','npu0_requests','npu1_requests',
             'isp_requests','display_requests','npu0_unfinished_delta','npu1_unfinished_delta','max_error_ps','same_tick')},
          cpu_pass=int(cpu_ok),media_pass=int(media_ok) if n else '',pass_unlimited=int(combined) if n else '',
          **{'pass'+str(v):int(combined and low<=v) if n else '' for v in (20,40,80)},
          reason='baseline' if is_base else '+'.join(s for s,ok in [('cpu',cpu_ok),('video',media_ok),('low',low<=40)] if not ok) or 'pass')
    return out,dict(case=c.name,base_case=base.name,low_mask=''.join(format(m,'x') for m in masks))

def collect(strict=True):
    cases={c.name:c for c in all_cases() if c.kind!='smoke'}
    good=lambda c:official(c) and (output(c)/'audit.json').exists()
    rows=[];masks=[]
    for c in cases.values():
        base=cases[c.base_case]
        if not (good(c) and good(base)):
            if strict: raise ValueError('missing '+c.name)
            continue
        row,mask=score(c,base)
        rows.append(row);masks.append(mask)
    assert rows
    prefix='' if strict else 'partial-'
    table(BATCH/(prefix+'summary.csv'),rows)
    table(BATCH/(prefix+'low_masks.csv'),masks)
    groups=defaultdict(list)
    for row in rows:
        if row['mode']!='cpu-only':groups[row['kind'],row['input']].append(row)
    fields=('cpu_pass','media_pass','pass_unlimited','pass80','pass40','pass20')
    coverage=[]
    for (k,inp),pts in groups.items():
        admitted=[x for x in pts if x['pass40']]
        coverage.append(dict(kind=k,input=inp,mixed=len(pts),**{v:sum(x[v] for x in pts) for v in fields},
          accepted='|'.join(str(x['mode'])+('w8' if x['block_us']==8 else '') for x in admitted),
          most_tiles=max((x['tiles'] for x in admitted),default='')))
    table(BATCH/(prefix+'coverage.csv'),coverage)
    print('rows',len(rows),'including baselines, controls and extras')
    for row in rows:
        print(row['case'],row['low_slices'],row['tiles'],round(row['min_ipc'],4),row['isp_loss'],row['display_loss'],row['reason'])
    return rows

if __name__=='__main__':collect('--partial' not in sys.argv)
