"""Control vs pause. All deltas are kept signed. One no-probe twin per input, one pulse per treatment."""
from checks import *
from fractions import Fraction
from statistics import mean, median

def relative(before,after,span_before=1,span_after=1):
    require(min(before,after)>=0 and min(span_before,span_after)>0)
    if after==0:return None
    return 1-Fraction(before*span_after,after*span_before)

def threshold(x,pct):
    return None if x is None else bool(100*x>=pct)

def estimate(a0,a1,b0,b1,u0,u1):
    require(a0==b0,'different pre-treatment instructions',a0,b0)
    E=relative(b0,b1)
    D=relative(a1,b1)
    S=relative(a0,a1)
    L=relative(a1,u1)
    if None not in (E,D,S):require(E-D==S*(1-D),'sham identity')
    return dict(E=E,D=D,S=S,L=L,post_residual=relative(b1,u1),before_loss=relative(a0,u0),
                bias=None if E is None or D is None else E-D)

def confusion(E,D,pct):
    pred,actual=threshold(E,pct),threshold(D,pct)
    if pred is None or actual is None:return 'NA'
    return ('T' if pred==actual else 'F')+('P' if pred else 'N')

def floatrow(item):
    return {a:float(v) if isinstance(v,Fraction) else '' if v is None else v for a,v in item.items()}

def metric(values,pct):
    stat=Counter(confusion(z['E'],z['D'],pct) for z in values)
    require(sum(stat.values())==len(values))
    valid=[r for r in values if None not in (r['E'],r['D'])]
    ae=sorted(abs(r['E']-r['D']) for r in valid)
    tp,fp,tn,fn,na=(stat[k] for k in ('TP','FP','TN','FN','NA'))
    def scale(x):return float(100*x)
    return dict(cut_pct=pct,n=len(values),n_used=len(valid),missing=na,TP=tp,FP=fp,TN=tn,FN=fn,
                precision=tp/(tp+fp) if tp+fp else '',recall=tp/(tp+fn) if tp+fn else '',
                specificity=tn/(tn+fp) if tn+fp else '',
                mean_error_pp=scale(mean(r['E']-r['D'] for r in valid)) if ae else '',
                mae_pp=scale(mean(ae)) if ae else '',med_abs_pp=scale(median(ae)) if ae else '',
                p90_abs_pp=scale(ae[(9*len(ae)+9)//10-1]) if ae else '',
                max_abs_pp=scale(max(ae)) if ae else '')

def boundaries(inp,t,w,g):
    first=(5000,5000) if inp=='D' else (50,300)
    dwell=5000 if inp=='D' else 500
    states=[]
    tag=lambda pairs:''.join('C' if k%2 else 'M' for k in pairs)
    for f in first:
        # A transition exactly at t-w begins a new reference window.
        # A transition at t+g+w is outside the scored interval.
        state=lambda x:(x-f)//dwell
        states.append(tuple(map(state,(t-w,t-1,t,t+g,t+g+w-1))))
    pre=tag([s[0] for s in states])
    post=tag([s[-1] for s in states])
    return dict(pre=pre,post=post,nominal_cross=int(any(s[0]!=s[-1] for s in states)),
                pre_cross=int(any(s[0]!=s[1] for s in states)),post_cross=int(any(s[3]!=s[4] for s in states)))

def score(rows,g):
    records=[]
    for z in rows:
        s=z['input']
        t,w,c=(int(z[k]) for k in ('t','w','cpu'))
        require(s in ('D','V') and w in (20,50,100) and c in range(4))
        require(w<=t<t+g+w<=10000)
        raw={k:int(z[k]) for k in ('a0','a1','b0','b1','u0','u1')}
        q=estimate(**raw)
        records.append(dict(case=z['case'],input=s,t=t,w=w,cpu=c,**boundaries(s,t,w,g),**raw,**q,
                            decision5=confusion(q['E'],q['D'],5),decision10=confusion(q['E'],q['D'],10)))
    indexed(records,'input','t','w','cpu')
    for (s,t),group_rows in group(records,'input','t').items():
        require(len({r['case'] for r in group_rows})==1)
        require(len(group_rows)==12,s,t)
        for c,core in group(group_rows,'cpu').items():
            for k in ('a0','a1','b0','b1','u0','u1'):
                counts=[z[k] for z in sorted(core,key=lambda x:x['w'])]
                require(counts==sorted(counts),s,t,c,k,'nested increments')
    return records

def by_pulse(records):
    for (case,w),vals in group(records,'case','w').items():
        vals=sorted(vals,key=lambda x:x['cpu'])
        require([v['cpu'] for v in vals]==list(range(4)))
        def argmax(field):
            ok=[z for z in vals if z[field] is not None]
            if not ok:return None,None
            r=max(ok,key=lambda x:(x[field],-x['cpu']))
            return r['cpu'],r[field]
        c,E=argmax('E')
        truth,D=argmax('D')
        peak,L=argmax('L')
        _,S=argmax('S')
        d={k:vals[0][k] for k in ('case','input','t','w','pre','post','nominal_cross')}
        at_est=vals[c]['D'] if c is not None else None
        yield dict(**d,E=E,D=D,S=S,L=L,chosen=c,oracle=truth,loss_leader=peak,actual_D_of_chosen=at_est,
                regret=D-at_est if at_est is not None and D is not None else None,
                decision5=confusion(E,D,5),decision10=confusion(E,D,10))

def summarize(records):
    for (s,w),items in group(records,'input','w').items():
        for scope,rs in [('all',items),('steady',[r for r in items if not r['nominal_cross']]),
                         ('cross',[r for r in items if r['nominal_cross']])]:
            if not rs:continue
            strata=[('max4',rs)] if 'cpu' not in rs[0] else [('per_core',rs)]+[(str(i),u) for i,u in group(rs,'cpu').items()]
            for label,subset in strata:
                for p in (5,10):
                    yield dict(input=s,w=w,subset=scope,target=label,**metric(subset,p))

def choose_width(records):
    """Apply the error cutoffs only to the pre-registered pointer cores, never to V."""
    cand=[]
    release=None
    for w in (20,50,100):
        sub=[r for r in records if r['input']=='D' and r['t']%1000==500 and r['w']==w and r['cpu'] in (0,2)]
        require(set(indexed(sub,'t','cpu'))==set(it.product(range(500,10000,1000),(0,2))),'wrong training subset')
        require(not any(r['nominal_cross'] for r in sub),'guard does not fit nominal dev intervals')
        m=metric(sub,5)
        ae=sorted(abs(x['E']-x['D']) for x in sub if x['E'] is not None and x['D'] is not None)
        ok=len(ae)==20 and sum(ae)*100<=2*20 and 100*ae[17]<=5
        if ok and release is None:release=w
        cand.append(dict(w=w,**m,qualified=int(ok),selected=int(release==w)))
    for r in cand:r['stress_only']=int(release is None and r['w']==100)
    return release or 100,release is not None,cand

def generate(g):
    rows=load('43B/observations.csv')
    records=score(rows,g)
    require(len(rows)==2*12*3*4,len(rows),'wrong number of measurements')
    pulses=list(by_pulse(records))
    tvals={'D':set(range(500,10000,1000))|{4950,5000},
           'V':{200,400,600,900,1250,1500,2750,3450,4200,5600,7100,8350}}
    for s,ts in tvals.items():
        require(set(r['t'] for r in pulses if r['input']==s)==ts,s,'timing coverage')
    width,approved,cand=choose_width(records)
    emit('43B/有效测量窗选取.csv',cand)
    print('Development pulse width',width,'us; error criteria met:',approved)
    emit('43B/逐核反事实.csv',map(floatrow,records))
    emit('43B/逐脉冲最差核.csv',map(floatrow,pulses))
    emit('43B/检测与误差.csv',it.chain(summarize(records),summarize(pulses)))
    print(len(records),'paired core-prefix observations;',len(set(k['case'] for k in records)),'single-pulse interventions')
    return records,pulses

def test():
    r=estimate(92,90,92,100,110,115)
    require(r['D']==Fraction(1,10) and r['E']==Fraction(2,25))
    require(confusion(r['E'],r['D'],5)=='TP' and confusion(r['E'],r['D'],10)=='FN')
    require(confusion(Fraction(1,20),Fraction(1,25),5)=='FP')
    require(confusion(0,-1,5)=='TN' and confusion(None,0,10)=='NA')
    require(relative(10,20,20,40)==0 and relative(10,0) is None)
    require(boundaries('D',5000,20,2)['nominal_cross']==1)
    require(boundaries('D',4898,100,2)['nominal_cross']==0)
    require(boundaries('D',4900,100,2)['nominal_cross']==1)
    require(boundaries('V',200,50,2)['nominal_cross']==0)
    require(boundaries('V',200,100,2)['nominal_cross']==1)
    sample=[dict(input='D',t=t,w=w,cpu=c,nominal_cross=0,E=Fraction(0),D=Fraction(1,50 if w>20 else 49))
            for w,t,c in it.product((20,50,100),range(500,10000,1000),(0,2))]
    require(choose_width(sample)[:2]==(50,True),'exact equality')
    for r in sample:
        if r['t']<=3500:r['D']=Fraction(6,100)
        else:r['D']=0
    require(choose_width(sample)[:2]==(100,False),'fallback to stress')
    for r in sample:r['D']=None
    require(choose_width(sample)[:2]==(100,False),'missing')
    for r in sample:r['D']=Fraction(5,100) if r['t']<3500 else 0
    require(choose_width(sample)[:2]==(20,True),'p90 tie')
    print('Counterfactual identity, thresholds, negative impacts, invalid denominator and phase tests passed.')
if __name__=='__main__':test()
