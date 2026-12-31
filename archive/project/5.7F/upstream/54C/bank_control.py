"""Exact online signals, no reference to validation data, phases or addresses."""
from fractions import Fraction as Q
from collections import deque
from pathlib import Path
import csv
ACTIVE=tuple(m+str(p) for m in ('p','s','ps','pm') for p in (39,40))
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
    gate=(p>Q(17,20) if p!=None else previous) if kind in ('p','ps','pm') else False
    high=s!=None and s>Q(28,25)
    same=last>0 and (j-6)//10==(last-6)//10
    close=last>0 and j-last<5
    cap=count>=40
    reason=('missing' if s==None else 'normal' if not high else 'block' if same else 'spacing' if close else 'cap' if cap else 'pulse')
    if kind=='pm':reason='scheduled' if j in pm else 'other'
    elif kind not in ('s','ps'):reason='disabled'
    pulse=reason in ('scheduled','pulse')
    if pulse:assert not(same or close or cap)
    return dict(on=int(gate),high=int(high),same=int(same),close=int(close),cap=int(cap),pulse=int(pulse),reason=reason)
def mask_at(on,t):
    return 1<<((t//20)%2) if on and t%20<4 else 0
class Observer:
    def __init__(self,mode,base,plan):
        self.kind=mode[:-2] if mode else 'fixed'
        self.base=self.period=base
        self.cal=calibration()
        self.pm=tuple(map(int,plan.split(','))) if plan and plan!='none' else ()
        assert bool(plan)==(self.kind=='pm')
        self.on=self.last=self.count=0
        self.prev=None
        self.history=deque(maxlen=6)
    def sample(self,t,bank,sources,cpu,successor):
        self.history.append(vector(bank,sources))
        prev=self.prev
        self.prev=[q[2:4] for q in cpu]
        if not successor or len(self.history)<6:return
        k=t//100;j=k+1
        v=delta(self.history[-1],self.history[0])
        z=[[x-y for x,y in zip(a,b)] for a,b in zip(self.prev,prev)]
        p,s,flags=score(v,z,self.cal)
        act=transition(self.kind,j,p,s,self.on,self.last,self.count,self.pm)
        data=dict(k=k,j=j,t=t,vectors=v,observations=z,prev_gate=self.on,prev_period=self.period,last=self.last,used=self.count,**flags,**act)
        if act['pulse']:self.last=j;self.count+=1
        self.period=self.base+act['pulse']
        self.on=act['on']
        return dict(**data,period=self.period)
