#!/usr/bin/env python3
"""Offline matched-cohort S analysis; run at project root: python3 -B incremental/increment.py [--partial]."""
import argparse,csv,gzip,hashlib
from collections import Counter,defaultdict
from fractions import Fraction
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
OUT=Path(__file__).resolve().parent
TH=Fraction(28,25)
def frac(v): return None if v in ('','NA','na',None) else Fraction(v)
def rate(a,b): return str(Fraction(a,b)) if b else 'NA'
def activity(m,q,d):
    if not m:return 'no_match'
    if d:return 'dense'
    if q==m:return 'low'
    return 'normal'
def extract(rows,partial=False):
    cases=defaultdict(dict)
    for r in rows:
        if r['role']!='F40':continue
        idx=int(r['slice']); c=r['case']
        if idx in cases[c]:raise ValueError('duplicate '+c+' '+str(idx))
        cases[c][idx]=r
    if not partial and len(cases)!=10:raise ValueError('Expected ten new F40 cases; got '+str(len(cases)))
    audit=Counter(); records=[]
    for case,seq in sorted(cases.items()):
        if sorted(seq)!=list(range(1,401)):raise ValueError('Missing windows for '+case)
        for k in range(5,400):
            a,b=seq[k],seq[k+1]; audit['eligible_pairs']+=1
            m,q,d=(int(b[n]) for n in ('matched','quiet','dense'))
            if (q|d)&~m or q&d: raise ValueError('invalid activity masks '+case+' '+str(k))
            # The current window's five-window overlap equals the next window's executed decision mask.
            expected=0
            for i in range(4):
                v=[frac(a['R%d%d'%(i,j)]) for j in (0,1)]
                if all(x is not None for x in v) and max(v)>Fraction(17,20):expected|=1<<i
            if m!=expected:raise ValueError('decision alignment mismatch '+case+' '+str(k))
            if not m:audit['no_high_overlap']+=1;continue
            candidates=[(frac(a['S%d'%i]),i) for i in range(4) if m>>i&1 and int(a['targets%d'%i])>=32 and frac(a['S%d'%i]) is not None]
            if not candidates:audit['no_s_sample']+=1;continue
            s,cpu=max(candidates,key=lambda pair:(pair[0],-pair[1])); r=int(a['reads%d'%cpu]); h=int(a['targets%d'%cpu]);
            prev=int(a['mask'],16)!=0; yn=int(b['mask'],16)!=0
            records.append(dict(case=case,program=a['program'],state=a['cpu0_state'],activity=activity(m,q,d),slice=k,cpu=cpu,matched=m,quiet=q,dense=d,s=s,reads=r,targets=h,y=int(yn),new=int(not prev and yn),previous=int(prev)))
            audit['scored_pairs']+=1
    return records,audit

def auc(vals):
    # Exact rank AUC, half credit for ties; do not compare across fixed strata.
    pos=sum(y for s,y in vals); neg=len(vals)-pos
    if not pos or not neg:return 0,0
    by=defaultdict(lambda:[0,0])
    for s,y in vals:by[s][y]+=1
    lesser=credit2=0
    for s,(n,p) in sorted(by.items()):
        credit2+=2*p*lesser+p*n;lesser+=n
    return credit2,2*pos*neg

def aggregate(records,endpoint,variant):
    groups=defaultdict(list)
    for r in records:
        if endpoint=='new' and r['previous']:continue
        key=(r['case'],r['program'],r['state'],r['activity'])
        if variant=='narrow':key+=(r['reads']//32,r['targets']//128)
        groups[key].append(r)
    out=[]
    for key,rr in sorted(groups.items()):
        v=[(r['s'],r[endpoint]) for r in rr]; c=Counter(('T' if s>TH else 'F')+('P' if y else 'N') for s,y in v)
        n,d=auc(v);out.append(dict(case=key[0],program=key[1],state=key[2],activity=key[3],reads_bin=key[4] if variant=='narrow' else '',targets_bin=key[5] if variant=='narrow' else '',endpoint=endpoint,n=len(v),positive=sum(y for s,y in v),negative=len(v)-sum(y for s,y in v),TP=c['TP'],FP=c['TN'],FN=c['FP'],TN=c['FN'],auc=rate(n,d),auc_num2=n,auc_den2=d))
    return out
# Keys above encode prediction first and outcome second: TP=pred high/outcome positive,
# TN=pred high/outcome negative, FP=pred low/outcome positive, FN=pred low/outcome negative.
def summarize(groups,endpoint,variant):
    buckets=defaultdict(list)
    for r in groups:
        for p in ('ALL',r['program']):buckets[p].append(r)
    result=[]
    for p,rs in sorted(buckets.items()):
        n=sum(r['auc_num2'] for r in rs);d=sum(r['auc_den2'] for r in rs)
        row=dict(variant=variant,endpoint=endpoint,program=p,groups=len(rs),groups_auc=sum(r['auc_den2']>0 for r in rs),n=sum(r['n'] for r in rs),positive=sum(r['positive'] for r in rs),negative=sum(r['negative'] for r in rs),TP=sum(r['TP'] for r in rs),FP=sum(r['FP'] for r in rs),FN=sum(r['FN'] for r in rs),TN=sum(r['TN'] for r in rs),auc_pair_weighted=rate(n,d),auc_num2=n,auc_den2=d)
        result.append(row)
    return result

def write(path,rows,columns):
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=columns,lineterminator='\n');w.writeheader();w.writerows(rows)

def selftest():
    assert auc([(Fraction(1),0),(Fraction(2),1)])==(2,2)
    assert auc([(Fraction(1),0),(Fraction(1),1)])==(1,2)
    assert auc([(Fraction(2),0),(Fraction(1),1)])==(0,2)
    rows=[dict(case='a',program='P',state='steady',activity='low',reads=33,targets=128,s=Fraction(2),y=1,new=1,previous=0),dict(case='a',program='P',state='steady',activity='low',reads=34,targets=128,s=Fraction(1),y=0,new=0,previous=0)]
    g=aggregate(rows,'y','base');assert g[0]['TP']==1 and g[0]['TN']==1 and g[0]['auc']=='1'
    assert len(aggregate(rows,'new','narrow'))==1
    print('Synthetic AUC, ties, confusion, and bin tests PASS')

def main():
    p=argparse.ArgumentParser();p.add_argument('--partial',action='store_true');p.add_argument('--self-test',action='store_true');args=p.parse_args()
    if args.self_test:selftest();return
    source=ROOT/('prelim/windows.csv.gz' if args.partial else 'windows.csv.gz')
    with gzip.open(source,'rt',encoding='utf-8-sig',newline='') as f: records,audit=extract(csv.DictReader(f),args.partial)
    tag='partial_' if args.partial else ''
    details=[]; sums=[]
    for variant in ('base','narrow'):
        for end in ('y','new'):
            data=aggregate(records,end,variant)
            details.extend(dict(variant=variant,**x) for x in data);sums.extend(summarize(data,end,variant))
    cols=['variant','endpoint','case','program','state','activity','reads_bin','targets_bin','n','positive','negative','TP','FP','FN','TN','auc','auc_num2','auc_den2']
    write(OUT/(tag+'groups.csv'),details,cols)
    write(OUT/(tag+'summary.csv'),sums,['variant','endpoint','program','groups','groups_auc','n','positive','negative','TP','FP','FN','TN','auc_pair_weighted','auc_num2','auc_den2'])
    write(OUT/(tag+'coverage.csv'),[dict(metric=k,value=v) for k,v in sorted(audit.items())],['metric','value'])
    fields=['case','program','slice','state','activity','cpu','matched','quiet','dense','s','reads','targets','previous','y','new']
    write(OUT/(tag+'pairs.csv'),records,fields)
    print('source',source,'sha256',hashlib.sha256(source.read_bytes()).hexdigest(),'cases',len({x['case'] for x in records}),'coverage',dict(audit))
if __name__=='__main__':main()
