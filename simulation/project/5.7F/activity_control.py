"""SOC57B. No program, layout, schedule, oracle or future sample input."""
from bank_control import Q,score,transition,vector,delta,calibration,deque

def choose(mode,p,rs,recent,previous):
    matched=quiet=dense=0
    for i,(r,h,inst) in enumerate(recent):
        assert min(r,h,inst)>=0
        if not rs[i] or max(map(Q,rs[i]))<=Q(17,20): continue
        bit=1<<i
        matched|=bit
        if inst==0: continue
        if (r==0 and h==0) or (32<=r<800 and 32<=h<1024 and 1000*r<=24*inst):
            quiet|=bit
        if r>=1024 or (r>=256 and h>=1536): dense|=bit
    assert not (quiet&dense)
    if p is None: width=previous
    elif p<=Q(17,20): width=0
    elif mode=='p840': width=8
    elif mode=='p1240': width=12
    elif dense and mode in ('boost40','joint40'): width=12
    elif matched and matched==quiet and mode in ('relax40','joint40'): width=0
    else: width=4
    return dict(width=width,prev_width=previous,matched=matched,quiet=quiet,dense=dense,recent=recent)

class Observer:
    def __init__(self,mode,base,plan):
        assert mode in ('p840','p1240','relax40','boost40','joint40') and base==40 and not plan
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
