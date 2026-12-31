"""Portable independent signal audit. Direct pairwise U-statistic, no calls to the analysis."""
from pathlib import Path
from collections import defaultdict,Counter
from fractions import Fraction as F
from itertools import groupby
import csv,gzip,sys
if not __debug__:raise RuntimeError('assertions required')
R=Path(__file__).resolve().parent
def read(path):
    with (gzip.open if path.suffix=='.gz' else open)(path,'rt',encoding='utf8') as fp: yield from csv.DictReader(fp)
def main():
    partial='--partial' in sys.argv
    D=R/'incremental'
    g=R/'prelim/windows.csv.gz' if partial else R/'windows.csv.gz'
    def dat(name):return list(read(D/(('partial_' if partial else '')+name+'.csv')))
    pairs={(x['case'],int(x['slice'])):x for x in dat('pairs')}
    consumed=set()
    groups=defaultdict(list)
    n=0;miss=0;un=0
    for name,rr in groupby(read(g),lambda z:z['case']):
        if not name.endswith('-F40'):continue
        w=list(rr);assert len(w)==400
        n+=1
        for r,b in zip(w[4:-1],w[5:]):
            k=int(r['slice']);key=(name,k)
            active=int(b['matched'])
            if not active:miss+=1;continue
            s=[(F(r['S'+str(i)]),-i) for i in range(4) if active&(1<<i) and r['S'+str(i)]!='NA']
            if not s:un+=1;continue
            q,neg=max(s);z=pairs[key];consumed.add(key)
            assert F(z['s'])==q and int(z['cpu'])==-neg
            assert z['state']==r['cpu0_state'] and z['program']==r['program']
            y=int(b['mask']!='0');bad=r['mask']!='0'
            assert int(z['previous'])==bad and int(z['y'])==y and int(z['new'])==(y and not bad)
            rc=int(r[f'reads{-neg}']);tc=int(r[f'targets{-neg}'])
            assert (int(z['reads']),int(z['targets']))==(rc,tc)
            group=(name,z['state'],int(b['dense'])!=0,int(b['quiet'])==active)
            for v in ['base','narrow']:
                for end in (['y'] if bad else ['y','new']):
                    groups[v,end,group if v=='base' else (*group,rc//32,tc//128)].append((q,y))
    assert n==10 and len(consumed)==len(pairs)==3950-miss-un
    checks=defaultdict(Counter)
    for (v,e,group),obs in groups.items():
        counts=Counter()
        for score,y in obs:
            pred=score>F(28,25)
            counts[(('TP' if y else 'FP') if pred else ('FN' if y else 'TN'))]+=1
        positive=[s for s,y in obs if y];negative=[s for s,y in obs if not y]
        counts.update(n=len(obs),positive=len(positive),negative=len(negative),
                      auc_num2=sum((x>y)+(x>=y) for x in positive for y in negative),
                      auc_den2=2*len(positive)*len(negative))
        for p in ('ALL',group[0].split('-')[0]):checks[v,e,p]+=counts
    totals=dat('summary')
    assert len(totals)==len(checks)
    for line in totals:
        k=(line['variant'],line['endpoint'],line['program']);c=checks[k]
        for metric in 'n positive negative TP FP FN TN auc_num2 auc_den2'.split():
            assert int(line[metric])==c[metric],(k,metric,line[metric],c[metric])
    print('PASS F40 pairs',3950,'scored',len(pairs),'no high overlap',miss,'no S',un,'stratified counts/AUC',len(checks))
if __name__=='__main__':main()
