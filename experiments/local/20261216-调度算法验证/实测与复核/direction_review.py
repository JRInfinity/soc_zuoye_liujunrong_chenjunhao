"""Long-run directional references do not label individual milliseconds. See record 19."""
from checks import *
from directed import INPUTS,DYNAMIC,TAGGED,SEEDS,RATES,COST_ONLY,FIXED
from sources import TOLS
from fractions import Fraction
from statistics import mean

def agreement(events,preferred):
    require(preferred in ('0','1','tie'))
    choices=Counter(v['choice'] for v in events)
    insist=choices['0']+choices['1']
    require(insist+choices['a']==len(events))
    distinct=preferred!='tie'
    return dict(n=len(events),direction=preferred,choose0=choices['0'],choose1=choices['1'],
             abstain=choices['a'],expressed=insist,clear=int(distinct),
             aligned=choices[preferred] if distinct else '',
             opposed=choices[str(1-int(preferred))] if distinct else '',
             share_aligned=choices[preferred]/insist if distinct and insist else '')

def attribution(runs,effects,data):
    pref=indexed(effects,'condition','cpu')
    decisions=[]
    sequence=[]
    for sample in runs:
        method=sample['mode']
        if method not in DYNAMIC:continue
        cid=sample['case'];inp=sample['condition']
        events=data[cid]
        require(len(events)==(39 if method=='bank' else 40))
        for i,tol in it.product(range(4),TOLS):
            e=pref[inp,i]
            v=agreement(events,e[f'choice{tol}'])
            decisions.append(dict(condition=inp,series=sample['series'],mode=method,cpu=i,band_pp=tol,
                           X_pp=float(100*e['x']),**v,address_P=sample['P'],address_Q=sample['Q'],
                           start_without_history=int(method=='bank')))
        if method=='active':
            for first,subset in group(events,'first').items():
                require(len(subset)==20 and all(v['k']%2==first for v in subset))
                votes=Counter(r['choice'] for r in subset)
                sequence.append(dict(condition=inp,series=sample['series'],first=first,events=len(subset),
                          choose0=votes['0'],choose1=votes['1'],abstain=votes['a'],
                          chose_first=votes[str(first)],chose_second=votes[str(1-first)],
                          residual0=sum(r['res0'] for r in subset),residual1=sum(r['res1'] for r in subset),
                          residual_any=sum(bool(r['res0'] or r['res1']) for r in subset),
                          clip='|'.join(str(r['k']) for r in sorted(subset,key=lambda r:r['k']))))
    require(len(sequence)==40 and len(decisions)==480)
    summary=[]
    for (series,method,i,tol),rows in group(decisions,'series','mode','cpu','band_pp').items():
        clear=[r for r in rows if r['clear']]
        a,b,c=[sum(z[key] for z in clear) for key in ('aligned','opposed','abstain')]
        require(a+b+c==sum(r['n'] for r in clear))
        n=sum(r['n'] for r in rows)
        summary.append(dict(series=series,mode=method,cpu=i,band_pp=tol,inputs=len(rows),
                  clear_inputs=len(clear),all_events=n,all_abstentions=sum(z['abstain'] for z in rows),
                  clear_events=a+b+c,clear_abstentions=c,aligned=a,opposed=b,other_events=n-a-b-c,
                  share_aligned=a/(a+b) if a+b else '',share_expressed=(a+b)/(a+b+c) if a+b+c else ''))
    emit('44C/投票与逐核长期方向.csv',decisions)
    emit('44C/分地址类别的方向对照.csv',summary)
    emit('44C/按探测顺序和周期奇偶分组.csv',sequence)
    return decisions,summary,sequence

def signatures(runs):
    from phase41 import get_masks
    observed=get_masks(load('44C/low_masks.csv'))
    summary=indexed(load('44C/summary.csv'),'case')
    agreements=[]
    for (condition,period,h),rows in group(runs,'condition','period','exposure_sha256').items():
        if len(rows)==1:continue
        for x,y in it.combinations(sorted(rows,key=lambda z:z['mode']),2):
            k,l=x['case'],y['case']
            fields=['tiles0','tiles1','n0','n1','low','slots','grants','isp_loss','display_loss',
                    'gap0','gap1','mask0_us','mask1_us','mask0_slots','mask1_slots','video','blocked','natural']
            errors=[field for field in fields if x[field]!=y[field]]
            for i,t in it.product(range(4),('inst','cycles')):
                name=f'cpu{i}_{t}'
                if summary[k][name]!=summary[l][name]:errors.append(name)
            if observed[k]!=observed[l]:errors.append('low_mask')
            require(not errors,k,l,errors)
            agreements.append(dict(condition=condition,period=period,a=k,b=l,exposure_sha256=h,
                                   matched_fields=len(fields)+9,differences=len(errors)))
    if agreements:emit('44C/同间隔同开关长窗复核.csv',agreements)
    return agreements

def allocation(runs):
    groups=[]
    indexed(runs,'condition','mode')
    for (series,mode),rows in group(runs,'series','mode').items():
        n=len(rows)
        require(n==(4 if series=='O' else 8))
        t0,t1=[sum(z[f'tiles{i}'] for z in rows) for i in (0,1)]
        b=sum(z['primary'] for z in rows)
        q=sum(z['target'] for z in rows)
        require(q<=b<=n)
        groups.append(dict(series=series,mode=mode,control_only=int(mode in COST_ONLY),n=n,
              pass_main=b,pass_short=q,min_cpu=min(z['rmin'] for z in rows),
              low=sum(z['low'] for z in rows),low_max=max(z['low'] for z in rows),
              longest=max(z['longest'] for z in rows),both_tiles=t0+t1,tiles0=t0,tiles1=t1,
              rate_if_all_eligible_per_ms=(t0+t1)/(40*n) if q==n and mode not in COST_ONLY else '',
              weakest_single_device=min(min(z['tiles0'],z['tiles1']) for z in rows),
              lowest_within_share=min(min(z['tiles0'],z['tiles1'])/z['tiles'] for z in rows),
              worst_gap=max(z['gap'] for z in rows),authorizations=sum(z['npu_grants'] for z in rows),
              video_losses=sum(z['isp_loss']+z['display_loss'] for z in rows)))
    require(len(groups)==39)
    emit('44C/三种地址下的分配和验收.csv',groups)
    return groups

def paired(runs):
    db=indexed(runs,'condition','mode')
    out=[]
    pairs=tuple((m,q) for m in DYNAMIC for q in ('alt','both','one0','one1','fixed28'))+(
             ('active','neutral'),('neutral','alt'),('active','bank'),('one0','one1'),('alt','both'))
    for series in ('O','SD','HD'):
        ids=[i for i in INPUTS if db[i,'fixed28']['series']==series]
        for m,q in pairs:
            items=[(db[i,m],db[i,q]) for i in ids]
            def diff(f):return [a[f]-b[f] for a,b in items]
            def num(f):return sum(f(a,b) for a,b in items)
            eligible=num(lambda x,y:x['target'] and y['target'])
            baseline=sum(z['tiles'] for _,z in items)
            tiles=sum(diff('tiles'))
            out.append(dict(series=series,mode=m,ref=q,n=len(items),joint_primary=num(lambda x,y:x['primary'] and y['primary']),
                       jointly_eligible=eligible,
                       equal_exposure=num(lambda x,y:x['device_us']==y['device_us']),
                       near_grants=num(lambda x,y:100*abs(x['npu_grants']-y['npu_grants'])<=y['npu_grants']),
                       raw_delta_tiles=tiles,
                       eligible_percent=100*tiles/baseline if eligible==len(ids) and not set((m,q))&set(COST_ONLY) else '',
                       delta_grants=sum(diff('npu_grants')),delta_cpu0_pp_mean=100*mean(diff('r0')),
                       delta_cpu2_pp_mean=100*mean(diff('r2')),delta_worst_pp_mean=100*mean(diff('rmin')),
                       low_change=sum(diff('low')),longer_gap=num(lambda x,y:x['gap']>y['gap']),
                       more_tiles=num(lambda x,y:x['tiles']>y['tiles']),fewer_low=num(lambda x,y:x['low']<y['low'])))
    emit('44C/分组配对和实际流量.csv',out)
    return out

def evaluate(runs,effects,swaps,data):
    d,v,s=attribution(runs,effects,data)
    eqs=signatures(runs)
    a=allocation(runs)
    p=paired(runs)
    print('Direction controls: rows',len(d),'order groups',len(s),'identical gate comparisons',len(eqs),'pairs',len(p))
    return d,v,s,eqs,a,p

def test():
    events=[dict(choice=x) for x in '1a00']
    table=[agreement(events,k) for k in ('0','1','tie')]
    require([z['aligned'] for z in table]==[2,1,''] and [z['opposed'] for z in table]==[1,2,''])
    other=agreement([dict(choice='a')],'0')
    require(other['aligned']==0 and other['share_aligned']=='' and other['abstain']==1)
    require(all(x['expressed']==3 and x['abstain']==1 for x in table))
    print('No denominator substitution in directional consistency.')
if __name__=='__main__':test()
