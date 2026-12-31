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
    r.update({k:v for k,v in a.items() if k not in ['c0','c1','c2','c3','n0','n1']})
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
def write_compat(rows,prefix=''):
    fields='case addr b0 b1 mode base_case A0 A D0 leader choice cpu0_ipc base_cpu0_ipc cpu0_ratio cpu1_ratio cpu2_ratio cpu3_ratio low_slices npu0_requests npu1_requests npu0_tiles npu1_tiles isp_loss display_loss pass20 pass40 pass80 pass_unlimited'.split()
    table(BATCH/(prefix+'compact.csv'),[{k:(v[k] if v[k]!='' else NA) for k in fields} for v in rows])
def boundary(rows,data):
    sub={r['case']:r for r in rows if r['mode'].startswith('fixed')}
    # Keep all arms and the B1 fixed-only subset apart. U has no q_j.
    cells=defaultdict(Counter);event=[]
    for x in rows:
        if x['mode']=='cpu-only':continue
        c=x['case'];groups=['all_mixed','B1_fixed' if c in sub and x['addr'] in [key(*p) for p in B1] else 'other_mixed']
        if c in sub:groups.extend(['all_fixed',x['mode']])
        else:groups+=['gated']
        for scope,series in [('full',[x]),('window',data[c])]:
            for r in series:
                outcome=1-int(r['pass40']) if scope=='full' else int(r['low'])
                for metric in ['A','A0']:
                    v=r[metric+'_exact'];val=F(v) if v!=NA else None
                    old=r[metric+'_band'];frozen=r[metric+'_frozen']
                    assert band(val)==old and band(val,False)==frozen
                    if val in (F(9,100),F(1,4)):
                        event.append(dict(case=c,scope=scope,idx=r.get('slice','full'),metric=metric,value=v,
                                          candidate=old,frozen=frozen,diff=int(old!=frozen),outcome=outcome))
                    for group in groups:
                        z=cells[scope,group,metric]
                        z['N']+=1;z['missing']+=int(val is None)
                        if val is not None:
                            z['eq09']+=val==F(9,100);z['eq25']+=val==F(1,4)
                            z['change']+=old!=frozen
                            for typ,cat in [('original',old),('frozen',frozen)]:
                                z[typ+'_'+cat]+=1;z[typ+'_'+cat+'_bad']+=outcome
                            for code,pred in [('ge09',val>=F(9,100)),('gt09',val>F(9,100)),('ge25',val>=F(1,4)),('gt25',val>F(1,4))]:
                                k=('t' if pred==bool(outcome) else 'f')+('p' if pred else 'n')
                                # True negative if predicted good & observed good; false negative if predicted good & observed bad.
                                z[code+'_'+k]+=1
    ordered=['N','missing','eq09','eq25','change']+[a+'_'+b+x for a in ('original','frozen') for b in codes for x in ('','_bad')]+[k+'_'+t for k in ('ge09','gt09','ge25','gt25') for t in ('tp','fp','fn','tn')]
    zrows=[dict(scope=s,group=g,metric=m,**{k:z[k] for k in ordered}) for (s,g,m),z in cells.items()]
    for x in zrows:
        assert x['eq25']==x['change']
        for a in ('original','frozen'):assert sum(x[a+'_'+b] for b in codes)==x['N']-x['missing']
        for a in ('ge09','gt09','ge25','gt25'):assert sum(x[a+'_'+b] for b in ('tp','fp','fn','tn'))==x['N']-x['missing']
    table(BATCH/'boundary.csv',zrows)
    table(BATCH/'boundary_equal.csv',event,fields='case scope idx metric value candidate frozen diff outcome'.split())
    table(BATCH/'boundary_brief.csv',[{k:r[k] for k in ['scope','group','metric','N','missing','eq09','eq25','change','original_L','original_M','original_H','original_L_bad','original_M_bad','original_H_bad']} for r in zrows if r['group'] in ('all_mixed','B1_fixed')])
def compare(rows):
    index={(r['addr'],r['mode']):r for r in rows};variants=['one0','one1','alt']
    floors=[];votes=[];pairs=[];change=[]
    def sign(a,b):return '0' if a>b else '1' if b>a else 'tie'
    for a,b in B1:
        addr=key(a,b)
        ref=index[addr,'cpu-only']
        ps=[28,36,40,42];regs=[index[addr,'fixed'+str(k)] for k in ps]
        flags=[r['pass40'] for r in regs];options=[p for p,flag in zip(ps,flags) if flag]
        floors.append(dict(addr=addr,b0=a,b1=b,base_cpu0_ipc=ref['cpu0_ipc'],A0=pipe(r['A0'] for r in regs),A=pipe(r['A'] for r in regs),
          leader=pipe(r['leader'] for r in regs),low=pipe(r['low_slices'] for r in regs),pass40=pipe(flags),
          min_tested_pass=min(options) if options else NA,nonmonotone_pass=int(flags!=sorted(flags)),
          nonmonotone_low=int(any(x['low_slices']<y['low_slices'] for x,y in zip(regs,regs[1:])))))
    for a,b in B2:
        addr=key(a,b)
        u=index[addr,'cpu-only'];full=index[addr,'fixed40']
        pred=full['choice']
        x,y,z=[index[addr,k] for k in variants]
        measured=sign(x['cpu0_inst'],y['cpu0_inst']);slow=sign(y['low_slices'],x['low_slices'])
        flow=abs(x['npu_requests']-y['npu_requests'])
        mn=min(x['npu_requests'],y['npu_requests'])
        votes.append(dict(addr=addr,b0=a,b1=b,case=full['case'],A0=full['A0'],A=full['A'],D0=full['D0'],votes=pipe(full['vote'+str(i)] for i in range(4)),
               choice=pred,ipc_winner=measured,low_winner=slow,ipc_agree=int(pred==measured) if pred in ['0','1'] else NA,
               low_agree=int(pred==slow) if pred in ['0','1'] else NA,cpu0_b0_minus_b1_pp=100*(x['cpu0_inst']-y['cpu0_inst'])/u['cpu0_inst'],
               low=pipe(r['low_slices'] for r in (full,x,y,z)),passed=pipe(r['pass40'] for r in (full,x,y,z)),
               tiles=pipe(r['tiles'] for r in (full,x,y,z)),npu_requests=pipe(r['npu_requests'] for r in (full,x,y,z)),
               single_delta_pct=100*flow/mn,flow_confounded=int(100*flow>mn)))
        for r in [x,y,z]:
            change.append(dict(case=r['case'],reference=full['case'],role=r['mode'],choice_from_fixed40=pred,
              **{f'cpu{i}_retention_delta_pp':100*(r[f'cpu{i}_inst']-full[f'cpu{i}_inst'])/u[f'cpu{i}_inst'] for i in range(4)},
              low_delta=r['low_slices']-full['low_slices'],tiles_delta=r['tiles']-full['tiles'],
              delta_npu_requests=r['npu_requests']-full['npu_requests'],both_pass=int(full['pass40'] and r['pass40'])))
        for i,j in combinations([x,y,z],2):
            mn=min(i['npu_requests'],j['npu_requests']);gap=abs(i['npu_requests']-j['npu_requests'])
            pairs.append(dict(addr=addr,left=i['mode'],right=j['mode'],n_left=i['npu_requests'],n_right=j['npu_requests'],
                   flow_delta_pct=100*gap/mn,over1=int(100*gap>mn),total_delta=i['tiles']-j['tiles'],
                   both_pass=int(i['pass40'] and j['pass40']),low_delta=i['low_slices']-j['low_slices']))
    table(BATCH/'floors.csv',floors);table(BATCH/'directions.csv',votes);table(BATCH/'gated_pairs.csv',pairs)
    table(BATCH/'gate_effects.csv',change)
    coverage=[]
    for part,layouts,modes in [('B1',B1,['fixed28','fixed36','fixed40','fixed42']),('B2',B2,['fixed40','one0','one1','alt'])]:
        groups=[[index[key(*ab),mode] for ab in layouts] for mode in modes]
        shared=[i for i in range(5) if all(g[i]['pass40'] for g in groups)]
        for group in groups:
            coverage.append(dict(part=part,role=group[0]['mode'],cases=len(group),**{k:sum(r[k] for r in group) for k in ['cpu_pass','media_pass','pass20','pass40','pass80','pass_unlimited']},
                all_roles_common=len(shared),shared_layouts=pipe(group[i]['addr'] for i in shared),tiles_on_shared=sum(group[i]['tiles'] for i in shared) if shared else NA))
    table(BATCH/'coverage.csv',coverage)
def main(strict):
    from run import official
    rows=[];masks=[];src=[];q=[];allw={};allcases={c.name:c for c in mains()};prefix='' if strict else 'partial-'
    for c in mains():
        base=allcases[c.base_case]
        if not (ready(c) and ready(base)):
            if strict:raise ValueError('missing '+c.name)
            continue
        v,m,s,agg,w=enrich(c,base)
        rows.append(v);masks.append(m);src.extend(s);q.append(agg);allw[c.name]=w
    assert rows
    for filename,data in [('summary',rows),('low_masks',masks),('service',src),('window_distributions',q)]:
        table(BATCH/(prefix+filename+'.csv'),data)
    write_compat(rows,prefix)
    if strict:
        assert len(rows)==48 and len([r for r in rows if r['mode']!='cpu-only'])==39 and len(src)>100
        boundary(rows,allw);compare(rows)
        table(BATCH/'windows.csv',[r for group in allw.values() for r in group])
    print(now(),'summary',len(rows),'runs; fixed+gated passes',sum(int(r['pass40'] or 0) for r in rows))
if __name__=='__main__':main('--partial' not in sys.argv)
