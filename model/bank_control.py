"""Exact online signals, no reference to validation data, phases or addresses."""
from fractions import Fraction as Q
from collections import deque
from pathlib import Path
import csv
ACTIVE=('rr40','once40','replay40','p40','ps40')
def calibration():
    with (Path(__file__).resolve().parent/'upstream/calibration.csv').open() as f:
        return [(int(r['targets']),int(r['wait'])) for r in csv.DictReader(f)]

NAMES=('cpu0.data','cpu1.data','cpu2.data','cpu3.data','npu0','npu1')
def vector(raw,sources):
    v=[[0]*16 for _ in range(6)]
    for row in raw:
        name=sources[row[0]]
        if name not in NAMES:continue
        i=NAMES.index(name)
        if i<4 and row[1]!=0:continue
        v[i][8*row[2]+row[3]]+=int(row[4])
    return v
def delta(new,old):
    v=[[x-y for x,y in zip(a,b)] for a,b in zip(new,old)]
    assert len(v)==6 and all(len(a)==16 and min(a)>=0 for a in v)
    return v

def score(v,z,cal):
    n=list(map(sum,v))
    rs=[];ss=[]
    for i in range(4):
        if min(n[i],*n[4:])>=32:
            rs.append([Q(sum(a*b for a,b in zip(v[i],v[l])),n[i]*n[l]) for l in (4,5)])
        else:rs.append([])
        ct,cw=cal[i]
        hits,wait=z[i]
        assert hits>=0 and wait>=0
        ss.append(Q(wait*ct,hits*cw) if hits>=32 else None)
    p=max((a for r in rs for a in r),default=None)
    s=max((a for a in ss if a is not None),default=None)
    return p,s,dict(n=n,p_valid=sum(1<<i for i,r in enumerate(rs) if r),s_valid=sum(1<<i for i,a in enumerate(ss) if a!=None),
        R=[[str(a) for a in r] for r in rs],Si=[str(a) if a!=None else '' for a in ss],
        P=str(p) if p!=None else '',S=str(s) if s!=None else '',leader=ss.index(s) if s!=None else -1)

def transition(kind,j,p,s,previous,last,count,pm):
    gate=(p>Q(17,20) if p!=None else previous) if (kind in ('p','ps') or (kind=='once' and j==6)) else previous
    if kind=='replay':gate=j in pm
    high=s!=None and s>Q(28,25)
    same=last>0 and (j-6)//10==(last-6)//10
    close=last>0 and j-last<5
    cap=count>=40
    reason=('missing' if s==None else 'normal' if not high else 'block' if same else 'spacing' if close else 'cap' if cap else 'pulse')
    if kind!='ps':reason='disabled'
    pulse=reason in ('scheduled','pulse')
    if pulse:assert not(same or close or cap)
    return dict(on=int(gate),high=int(high),same=int(same),close=int(close),cap=int(cap),pulse=int(pulse),reason=reason)
