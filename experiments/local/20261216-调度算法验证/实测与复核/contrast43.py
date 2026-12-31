"""Preregistered comparisons for C4. Paired input is the unit. Summary intervals are ranges."""
from checks import *
from c4 import HELD,DEV
from closed import COST

def generate(runs, profiles, events):
    sim=indexed(runs,'condition','mode')
    act=indexed(profiles,'input','mode')
    seq=group(events,'input','mode')
    labels=[('fixed28','fixed24'),('p500','fixed28'),('p1000','fixed28'),('p2000','fixed28'),
            ('demand','fixed28'),('hybrid','fixed28'),('demand','p1000'),('hybrid','demand'),
            ('demand','alert'),('alert','fixed32'),*[(m,r) for m,r in COST.items()]]
    contrasts=[]
    summary=[]
    regime=[]
    for cohort,items in [('dev',DEV),('held',HELD)]:
        for other,base in labels:
            for i in items:
                a=sim[i,other];b=sim[i,base]
                diff=a['tiles']-b['tiles']
                v=dict(stage=cohort,condition=i,mode=other,ref=base,primary_both=min(a['primary'],b['primary']),
                         feasible_both=min(a['target'],b['target']),target=a['target'],ref_target=b['target'],
                         tiles=a['tiles'],ref_tiles=b['tiles'],delta=diff,pct=100*diff/b['tiles'],
                         delta0=a['tiles0']-b['tiles0'],delta1=a['tiles1']-b['tiles1'],
                         low=a['low'],ref_low=b['low'],delta_low=a['low']-b['low'],
                         delta_longest=a['longest']-b['longest'],delta_min_pp=100*(a['rmin']-b['rmin']),
                         gap=a['gap'],ref_gap=b['gap'],delta_gap_us=a['gap']-b['gap'])
                require(v['delta']==v['delta0']+v['delta1'])
                contrasts.append(v)
            sample=contrasts[-len(items):]
            def total(f):return sum(row[f] for row in sample)
            def num(f):return sum(f(row) for row in sample)
            summary.append(dict(stage=cohort,mode=other,ref=base,n=len(sample),
                 eligible=total('feasible_both'),tiles=total('tiles'),ref_tiles=total('ref_tiles'),
                 delta=total('delta'),pct=100*total('delta')/total('ref_tiles'),
                 low=total('low'),ref_low=total('ref_low'),delta_low=total('delta_low'),
                 more_tiles=num(lambda r:r['delta']>0),fewer_low=num(lambda r:r['delta_low']<0),
                 larger_gap=num(lambda r:r['delta_gap_us']>0),equal_tiles=num(lambda r:r['delta']==0),
                 smallest=min(r['delta'] for r in sample),largest=max(r['delta'] for r in sample),
                 dominated=num(lambda r:r['feasible_both'] and r['delta']<0 and r['delta_low']>0 and r['delta_gap_us']>0)))
        for mode in list(COST)+['alert']:
            ys=[act[i,mode] for i in items]
            starts=[seq.get((i,mode),[]) for i in items]
            es=list(it.chain.from_iterable(starts))
            counts=[len(v) for v in starts]
            spacings=[b['t']-a['t'] for ss in starts for a,b in zip(ss,ss[1:])]
            total_us=40000*len(items)
            masked=sum(v['masked_us'] for v in ys)
            slow=sum(v['slow_us'] for v in ys)
            require(masked+slow<=total_us)
            row=dict(stage=cohort,mode=mode,n=len(items),total_us=total_us,starts=len(es),
                     starts_min=min(counts),starts_max=max(counts),successive=len(spacings),
                     consecutive_1000=sum(d==1000 for d in spacings),masked_us=masked,slow_us=slow,
                     normal_us=total_us-slow-masked,masked_pct=masked/total_us*100,
                     on32_pct=slow/total_us*100,tail_count=sum(e['residual'] for e in es))
            for period in (24,32):
                ss=[e for e in es if e['pre_p']==period]
                choose=sum(e['p']==32 for e in ss)
                row.update({'from'+str(period):len(ss),'choose32_from'+str(period):choose,
                            'rate_from'+str(period):choose/len(ss) if ss else ''})
            regime.append(row)
    emit('43C/同输入逐项配对.csv',contrasts)
    emit('43C/同输入配对汇总.csv',summary)
    emit('43C/冷却时距与起始档位.csv',regime)
    print('C4 primary and descriptive comparisons:',len(contrasts),'paired role rows')
    return summary,regime
