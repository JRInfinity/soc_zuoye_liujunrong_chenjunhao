"""Online logic: the only input to decide() is past scheduled-burst counts, mode and the old enable bit."""
from fractions import Fraction as Q
from collections import deque
ACTIVE=('arr','prr','pd','prr80','prr90')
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
def decide(v,mode,previous):
    assert mode in ACTIVE
    n=[sum(a) for a in v]
    aa=[];pp=[];dd=[];votes=[0,0];valid=0
    for i in range(4):
        if min(n[i],n[4],n[5])<32:
            aa.append(None);pp.append(None);dd.append(None);continue
        valid|=1<<i
        x,y=[Q(sum(a*b for a,b in zip(v[i],v[j])),n[i]*n[j]) for j in (4,5)]
        aa.append((x+y)/2);pp.append(max(x,y));dd.append(x-y)
        assert pp[i]==aa[i]+abs(dd[i])/2
        if x-y>Q(1,4): votes[0]|=1<<i
        if x-y< -Q(1,4): votes[1]|=1<<i
    A=max((x for x in aa if x is not None),default=None)
    P=max((x for x in pp if x is not None),default=None)
    enabled=bool(previous)
    if valid:
        threshold={'prr80':Q(4,5),'prr90':Q(9,10)}.get(mode,Q(17,20))
        enabled=A>=Q(1,4) if mode=='arr' else P>threshold
    direction='a' if bool(votes[0])==bool(votes[1]) else '0' if votes[0] else '1'
    action=('rr' if mode!='pd' or direction=='a' else direction) if enabled else 'off'
    show=lambda a:'NA' if a is None else str(a)
    return dict(n=n,A=show(A),P=show(P),Ai=list(map(show,aa)),Pi=list(map(show,pp)),D=list(map(show,dd)),
                valid=valid,v0=votes[0],v1=votes[1],direction=direction,old=int(previous),on=int(enabled),action=action)
def mask_at(action,t):
    if action=='off' or t%20>=4:return 0
    return 1<<((t//20)%2 if action=='rr' else int(action))

class Observer:
    def __init__(self,mode):
        self.mode=mode
        self.history=deque(maxlen=6)
        self.action='rr' if mode=='alt' else 'off'
    def sample(self,t,counters,sources,successor):
        if self.mode not in ACTIVE:return None
        self.history.append(vector(counters,sources))
        if not successor or len(self.history)<6:return None
        assert t>=500 and t%100==0
        v=delta(self.history[-1],self.history[0])
        r=decide(v,self.mode,self.action!='off')
        self.action=r['action']
        return dict(t=t,vectors=v,**r)
