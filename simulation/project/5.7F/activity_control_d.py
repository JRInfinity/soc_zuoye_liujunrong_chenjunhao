"""SOC57D development. No program, layout, schedule, oracle or future sample input."""
from bank_control import Q,score,transition,vector,delta,calibration,deque

def choose(mode,p,rs,recent,previous):
    assert mode in ("zero12","zero20","p1640","p2040") and len(recent)==len(rs)==4
    matched=quiet=dense=0
    for i,(r,h,inst) in enumerate(recent):
        assert all(type(x) is int and x>=0 for x in (r,h,inst)), "incomplete or invalid snapshot"
        if not rs[i] or max(map(Q,rs[i]))<=Q(17,20): continue
        bit=1<<i
        matched|=bit
        if inst==0: continue
        if r==0 and h==0:
            quiet|=bit
        if r>=1024 or (r>=256 and h>=1536): dense|=bit
    assert not (quiet&dense)
    if p is None: width=previous
    elif p<=Q(17,20): width=0
    elif mode=='p1640': width=16
    elif mode=='p2040': width=20
    elif dense: width=20 if mode=='zero20' else 12
    elif matched and matched==quiet: width=0
    else: width=4
    return dict(width=width,prev_width=previous,matched=matched,quiet=quiet,dense=dense,recent=recent)

class Observer:
    def __init__(self,mode,base,plan):
        assert mode in ("zero12","zero20","p1640","p2040") and base==40 and not plan
        self.mode=mode
        self.period=base
        self.cal=calibration()
        self.on=self.width=0
        self.prev=None
        self.history=deque(maxlen=6)

    def sample(self,t,bank,sources,cpu,successor):
        self.history.append(vector(bank,sources))
        prev=self.prev
        self.prev=[q[:4] for q in cpu]
        if not successor or len(self.history)<6:return
        k=t//100
        assert 5<=k<400 and t==k*100
        v=delta(self.history[-1],self.history[0])
        d=delta(self.history[-1],self.history[-2])
        z=[[a[2]-b[2],a[3]-b[3]] for a,b in zip(self.prev,prev)]
        p,s,flags=score(v,z,self.cal)
        recent=[[sum(d[i]),z[i][0],cpu[i][0]-prev[i][0]] for i in range(4)]
        action=choose(self.mode,p,flags['R'],recent,self.width)
        log=transition('p',k+1,p,s,self.on,0,0,())
        log['on']=int(action['width']>0)
        data=dict(k=k,j=k+1,t=t,vectors=v,observations=z,prev_gate=self.on,prev_period=40,last=0,used=0,period=40,**flags,**log,**action)
        self.width=action['width']
        self.on=log['on']
        return data
