"""Predefined feasibility screens and within-condition comparisons; never pool disjoint successes."""
from checks import *
from dynamics import FIXED
from statistics import mean,median

LEVELS=(5,10,20,100)
def fits(r,x):
    return r['primary']==1 and 100*r['low']<=x*r['n']

def score(r):
    # Break coincident completion counts by the shorter gap, then fewer low
    # segments. Preserve every name with the same maximal tile count as well.
    return (-r['tiles'],r['gap'],r['low'],-r['rmin'],r['mode'])

def delta(p,q):
    require(p['condition']==q['condition'] and p['case']!=q['case'])
    return dict(condition=p['condition'],mode=p['mode'],ref=q['mode'],case=p['case'],reference=q['case'],
        diff_tiles=p['tiles']-q['tiles'],raw_pct=100*(p['tiles']-q['tiles'])/q['tiles'],
        diff_tiles0=p['tiles0']-q['tiles0'],diff_tiles1=p['tiles1']-q['tiles1'],
        diff_gap_us=p['gap']-q['gap'],diff_slowest_pp=100*(p['rmin']-q['rmin']),
        diff_low=p['low']-q['low'],diff_core_low=p['corelow']-q['corelow'],
        diff_longest=p['longest']-q['longest'],diff_slots=p['slots']-q['slots'],
        **{f'diff_cpu{i}_pp':100*(p[f'r{i}']-q[f'r{i}']) for i in range(4)},
        **{'both_'+str(x):int(fits(p,x) and fits(q,x)) for x in LEVELS})

def frontier(conditions,directional=False):
    for k,rows in conditions.items():
        for x in LEVELS:
            good=[r for r in rows if fits(r,x)]
            d=dict(condition=k,budget_pct=x)
            fixed=[r for r in good if r['mode'] in FIXED]
            other=[r for r in good if r['mode'] not in FIXED]
            if directional:
                # A prearranged choice of one or both NPU sources is not an online feedback controller.
                preset=[r for r in other if r['mode'] in ('one0','one1','alt','both')]
                online=[r for r in other if r['mode'] in ('bank','active')]
                require(len(preset)+len(online)==len(other))
                categories=[('fixed',fixed),('open_loop',preset),('feedback',online),('all',good)]
            else:categories=[('fixed',fixed),('feedback',other),('all',good)]
            for label,candidates in categories:
                ordered=sorted(candidates,key=score)
                first=ordered[0] if ordered else {}
                d[label+'_n']=len(ordered)
                d[label+'_winner']='|'.join(r['mode'] for r in ordered if r['tiles']==first['tiles'])
                for field in ('tiles','gap','low','rmin'):
                    d[label+'_'+field]=first.get(field,'')
            d['feedback_minus_fixed']=d['feedback_tiles']-d['fixed_tiles'] if d['feedback_n'] and d['fixed_n'] else ''
            yield d

def robustness(series,n):
    for k,rows in series.items():
        require(len(rows)==n,'unbalanced',k,n,len(rows))
        for x in LEVELS:
            ok=[r for r in rows if fits(r,x)]
            yield dict(mode=k,budget_pct=x,n=n,valid=len(ok),rejected=n-len(ok),
                failed_conditions='|'.join(r['condition'] for r in rows if not fits(r,x)),
                mean_tiles_all=mean(r['tiles'] for r in rows),min_tiles_all=min(r['tiles'] for r in rows),
                guaranteed_min_tiles_if_all=min(r['tiles'] for r in ok) if len(ok)==n else '',
                mean_tiles_if_all=mean(r['tiles'] for r in ok) if len(ok)==n else '',
                gap_max=max(r['gap'] for r in rows),min_retention=min(r['rmin'] for r in rows),
                low_max=max(r['low'] for r in rows),low_total=sum(r['low'] for r in rows),
                longest_max=max(r['longest'] for r in rows))

def paired(rows):
    result=[]
    for k,items in group(rows,'condition').items():
        d=indexed(items,'mode')
        for key in d:
            for ref in d:
                if key!=ref:result.append(delta(d[key],d[ref]))
    return result

def paired_summary(pairs):
    for (a,b),values in group(pairs,'mode','ref').items():
        d=dict(mode=a,reference=b,n=len(values))
        for f,sgn in (('tiles',1),('gap_us',-1),('slowest_pp',1),('low',-1),('longest',-1)):
            sample=[v['diff_'+f] for v in values]
            d.update({f+'_better':sum(x*sgn>0 for x in sample),f+'_same':sample.count(0),
                      f+'_worse':sum(x*sgn<0 for x in sample),f+'_median':median(sample)})
        for x in LEVELS:
            valid=[v for v in values if v['both_'+str(x)]]
            d['n_pair_'+str(x)]=len(valid)
            d['more_tiles_'+str(x)]=sum(v['diff_tiles']>0 for v in valid) if valid else ''
            d['median_pct_'+str(x)]=median(v['raw_pct'] for v in valid) if valid else ''
        yield d

def compare(prefix,rows,directional=False):
    conditions=group(rows,'condition')
    modes=group(rows,'mode')
    require(all(set(indexed(items,'mode'))==set(modes) for items in conditions.values()))
    pairs=paired(rows)
    emit(prefix+'/同条件成对差值.csv',pairs)
    emit(prefix+'/成对方向汇总.csv',paired_summary(pairs))
    emit(prefix+'/合规上界.csv',frontier(conditions,directional))
    emit(prefix+'/跨条件固定选择.csv',robustness(modes,len(conditions)))

def test():
    req=dict(primary=1,n=400,low=40,tiles=15,rmin=.96,gap=10,condition='a')
    a=dict(req,mode='fixed24')
    b=dict(req,mode='c2',tiles=17,low=41)
    c=dict(req,mode='fixed40',primary=0,tiles=999)
    require(fits(a,10) and not fits(b,10) and not fits(c,100))
    t=list(frontier(dict(a=[a,b,c])))
    require(t[0]['all_tiles']=='' and t[1]['all_tiles']==15 and t[2]['feedback_minus_fixed']==2)
    require(t[3]['all_winner']=='c2')
    s=list(frontier(dict(a=[a,dict(a,mode='one0',tiles=20),dict(a,mode='bank',tiles=18)]),True))[1]
    require(s['feedback_minus_fixed']==3 and s['open_loop_winner']=='one0' and s['feedback_winner']=='bank')
    print('No-feasible, exact boundary, full-window failure and paired subset tests passed.')
if __name__=='__main__':test()
