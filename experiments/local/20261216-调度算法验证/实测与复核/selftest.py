"""Synthetic boundary tests. Kept separate from all measured case ledgers."""
from dynamics import *
import checks,compare,dynamics,response
from random import Random
def solve(hz,s,mode,rnd):
    p=24; per=[]; n=0; wait=[]; q=[]; core=[]
    for i in range(40000//s):
        v=rnd.choice([None,1,1.05,1.11,1.12,1.13,1.21,1.22,1.24,1.31])
        hit=(v and v>1.22 and rnd.randrange(2)) or 0
        per.append(p)
        q.append(str(hit))
        core.append('0' if v else '-')
        wait.append(str(v or ''))
        n=(n+1) if v and v>1.12 else 0
        if v and v>1.22 and (mode in ('c3p4','c3p8') or (mode=='c3guard' and hit)):
            p+=4 if mode.endswith('4') else 8
        elif n>=(1 if mode=='c1' else 2):p+=4
        elif v and v<1.05:p-=4
        p=min(cap(hz),max(8,p))
    c=flips(per)
    a=dict(case='synthetic',mode=mode,up=c['up'],down=c['down'],flips=c['reverse'],slots=sum(slots(per,step_ns=s*1000)))
    t=dict(case='synthetic',periods='|'.join(map(str,per)),max_wait='|'.join(wait),cores=''.join(core),qualified=''.join(q))
    periods,info,ev=replay(a,t,[0]*400,1.22,hz,s)
    require(per==periods)
    if mode in ADAPT:
        coded=dict(case=a['case'],cores=t['cores'],levels=''.join(r['level'] for r in ev),
                   period_code=''.join(format((v-8)//4,'x') for v in per))
        per2,info2,ev2=replay(a,coded,[0]*400,1.22,hz,s)
        require(per2==per and all(info2[k]==info[k] for k in info if k!='covered_130'))
        for x,y in zip(ev,ev2):
            require(y['ratio']=='' and all(y[k]==x[k] for k in x if k!='ratio'))
        bad=dict(coded,period_code=('1' if coded['period_code'][0]!='1' else '2')+coded['period_code'][1:])
        try:replay(a,bad,[0]*400,1.22,hz,s)
        except ValueError:pass
        else:raise ValueError('failed to reject a deliberately changed trace')
    if mode=='c3p8':
        x=24-(50000%24)
        f=0
        for j,p in enumerate(per):
            while x<=(j+1)*s*1000:
                x+=p
                f+=1
            require(x-(j+1)*s*1000==ev[j]['pending_ns'])
        require(a['slots']==f)
def run():
    checks.rule_tests()
    for module in (response,dynamics,compare):module.test()
    rnd=Random(1000)
    for hz,s,mode in it.product((75,90),(50,100,200),('c1','c2','c3p4','c3p8','c3guard')):
        solve(hz,s,mode,rnd)
    print('30 controller tests, 24 compact-encoding and tamper tests, and 6 explicit slot sequences passed.')
if __name__=='__main__':run()
