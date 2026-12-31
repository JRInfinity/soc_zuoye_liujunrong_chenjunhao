"""Supplemental, post-protocol same-phase and exact-P checks. Never an online input."""
from native_support import table,csv_rows
from plan import *
import gzip
from fractions import Fraction as Q
from collections import Counter,defaultdict
from itertools import groupby
def io_rows():
    with gzip.open(BATCH/'windows.csv.gz','rt') as f:
        yield from csv.DictReader(f)
def val(x):
    return Q(x) if x!='NA' else None
def summarize():
    results=[];hists=[];checks=[];raw={}
    summary={z['case']:z for z in csv_rows(BATCH/'tables/summary.csv')}
    for name,group in groupby(io_rows(),key=lambda r:r['case']):
        rows=list(group);s=summary[name]
        if s['role']=='U':continue
        if s['role']=='F40':raw[s['input']]=[r.copy() for r in rows]
        if s['role']=='P40':
            hold=raw[s['input']]
            first=next((i for i,r in enumerate(rows,1) if r['gate']=='1'),401)
            delta=[]
            for j,(a,b) in enumerate(zip(rows,hold),1):
                if j>=first:break
                delta.extend((j,k) for k in a if k not in ['case','role'] and a[k]!=b[k])
            assert not delta,(s['input'],delta[:10])
            checks.append(dict(input=s['input'],before_first_gate=first-1,differences=len(delta),first_active_window=first if first<=400 else 'NA'))
        for z in rows:z['mask']=int(z['mask'],16)
        keys=['P','M0','S0','S','reads0']
        for z in rows:
            for k in keys:z[k]=val(z[k])
        past=rows[4:399]
        high=[z for z in past if z['P']!=None and z['P']>Q(17,20)]
        counts=Counter((x['p_cpu'],x['p_npu']) for x in high)
        hists.append(dict(case=name,decision_windows=395,no_sample=sum(x['P']==None for x in past),high=len(high),
                          exact_one=sum(x['P']==1 for x in high),cpu0_dominant=sum(n for (i,_),n in counts.items() if i=='0'),
                          npu0_dominant=sum(n for (_,i),n in counts.items() if i=='0'),S0_available=sum(x['S0']!=None for x in high),
                          distinct_M0=len(set(x['M0'] for x in high)),S0_high=sum(x['S0']!=None and x['S0']>Q(28,25) for x in high),
                          S_high=sum(x['S']!=None and x['S']>Q(28,25) for x in high)))
        if s['role']!='F40':continue
        for mask,target in [(1,'new0'),(15,'new')]:
            z=[x for x in high if not x['mask']&mask]
            for sig in ('M0','S0','S','reads0'):
                t=defaultdict(lambda:[[],[]])
                for x in z:
                    if x[sig]==None:continue
                    event=bool(rows[int(x['slice'])]['mask']&mask)
                    t[(x['P'],x['cpu0_state'],x['cpu1_state'],x['cpu3_state'])][int(event)].append(x[sig])
                pairs=twice=ties=0
                for neg,pos in t.values():
                    for x in neg:
                        for y in pos:
                            pairs+=1;twice+=int(x<y)*2+int(x==y);ties+=int(x==y)
                results.append(dict(case=name,target=target,signal=sig,valid=sum(len(a)+len(b) for a,b in t.values()),events=sum(len(b) for a,b in t.values()),
                           strata=len(t),informative=sum(bool(a and b) for a,b in t.values()),pos_neg_pairs=pairs,score_x2=twice,tied=ties,
                           conditional_auc=twice/(2*pairs) if pairs else 'NA'))
    assert len(checks)==len(raw)==10
    table(BATCH/'tables/same_phase.csv',results)
    table(BATCH/'tables/high_p.csv',hists)
    table(BATCH/'tables/prefix.csv',checks)
if __name__=='__main__':summarize()
