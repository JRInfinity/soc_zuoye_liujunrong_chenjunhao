"""Paired, signed source effects. Never add ratios with different denominators."""
from fractions import Fraction
from statistics import mean,median
from checks import *
from probes import relative, floatrow

ARMS=('a','b0','b1','r0','r1','b01')
TOLS=(0,1,2)
POLICIES={'leave':('b0','b1'),'borrow':('r0','r1')}

def sign(g,pct=1):
    if g is None:return 'na'
    return '0' if 100*g>pct else '1' if 100*g<-pct else 'tie'

def signed(a,z0,z1,z01,u):
    require(min(a,z0,z1,z01,u)>=0)
    d={f'D{i}':relative(a,v) for i,v in zip(('0','1','01'),(z0,z1,z01))}
    d['L']=relative(a,u)
    if not u:return dict(**d,G0=None,G1=None,G01=None,X=None,interaction=None,neither=None)
    g0,g1,both=(Fraction(z-a,u) for z in (z0,z1,z01))
    require(g0-g1==Fraction(z0-z1,u) and both-g0-g1==Fraction(z01+a-z0-z1,u))
    return dict(**d,G0=g0,G1=g1,G01=both,X=g0-g1,interaction=both-g0-g1,neither=int(max(g0,g1)<=0))

def errors(prev,later,pct):
    observed=sign(prev['X'],pct)
    true=sign(later['X'],pct)
    if 'na' in (observed,true):
        decision='invalid'
    elif observed=='tie':decision='both_tied' if true=='tie' else 'abstain'
    elif true=='tie':decision='inconclusive'
    elif true==observed:decision='agree'
    else:decision='opposite'
    if decision=='invalid':
        gap=gain=loss=None
    else:
        oracle=max(later['G0'],later['G1'])
        gain=later['G'+observed] if observed!='tie' else 0
        gap=oracle-gain if observed!='tie' else None
        loss=max(0,oracle)-gain
        require(loss>=0 and (gap is None or gap>=0))
    return dict(band_pct=pct,early=observed,late=true,decision=decision,
                early_x=prev['X'],late_x=later['X'],gain_vs_normal=gain,regret_if_selected=gap,regret_with_abstain=loss)

def summaries(rows):
    for key,vals in group(rows,'input','policy','cpu','method','band_pct').items():
        freq=Counter(z['decision'] for z in vals)
        value=[z['regret_if_selected'] for z in vals if z['regret_if_selected'] is not None]
        loss=[z['regret_with_abstain'] for z in vals if z['regret_with_abstain'] is not None]
        yield dict(zip(('input','policy','cpu','method','band_pct'),key),n=len(vals),
            **{k:freq[k] for k in ('agree','opposite','inconclusive','both_tied','abstain','invalid')},
            chosen=len(value),avg_regret_if_selected_pp=float(100*mean(value)) if value else '',
            avg_regret_with_abstain_pp=float(100*mean(loss)) if loss else '')

def calculate(table,reference,g):
    effects=[];predict=[]
    ref=indexed(reference,'input','t','w','cpu')
    rows=[]
    for z in table:
        r={k:int(z[k]) for k in ('t','w','cpu','u')+ARMS}
        r['input']=z['input']
        pos=ref[r['input'],r['t'],r['w'],r['cpu']]
        require([int(pos[k]) for k in ('u1','a1','b1')]==[r[k] for k in ('u','a','b01')],'inconsistent transfer',r)
        rows.append(r)
    require(set(indexed(rows,'input','t','w','cpu'))==set(ref))
    for (inp,t,c),q in group(rows,'input','t','cpu').items():
        width=indexed(q,'w')
        require(set(width)=={20,50,100})
        for f in ('u',)+ARMS:
            require(width[20][f]<=width[50][f]<=width[100][f],inp,t,c,f)
        for label,(one,two) in POLICIES.items():
            def pick(data):return signed(*(data[k] for k in ('a',one,two,'b01','u')))
            short={w:pick(z) for w,z in width.items()}
            for w,d in short.items():
                effects.append(dict(input=inp,t=t,w=w,cpu=c,policy=label,**d,
                    **{'choice'+str(h):sign(d['X'],h) for h in TOLS}))
            for w in (20,50):
                late=pick({k:width[100][k]-width[w][k] for k in ('a',one,two,'b01','u')})
                for h in TOLS:
                    predict.append(dict(input=inp,t=t,next_t=t+g+w,cpu=c,policy=label,
                           method=f'prefix{w}',overlap_us=0,**errors(short[w],late,h)))
    for (inp,c,label),vals in group([q for q in effects if q['w']==100],'input','cpu','policy').items():
        vals.sort(key=lambda row:row['t'])
        for a,b in zip(vals,vals[1:]):
            overlap=max(0,100-(b['t']-a['t']))
            for h in TOLS:
                rec=dict(input=inp,t=a['t'],next_t=b['t'],cpu=c,policy=label,method='next',overlap_us=overlap,
                    **errors(a,b,h))
                predict.append(rec)
                if not overlap:predict.append({**rec,'method':'next_nonoverlap'})
    return effects,predict

def service_summary(rows):
    indexed(rows,'input','t','arm','src','rw')
    for keys,vals in group(rows,'input','arm','src','rw').items():
        require(keys[1] in ARMS and keys[3] in ('R','W'))
        fields=('total','hit','closed','conflict','wait_select_ps','wait_cmd_ps')
        for z in vals:
            t,h,o,c,s,m=(int(z[f]) for f in fields)
            require(t==h+o+c and min(h,o,c,s)>=0 and m>=s,z)
        raw={k:sum(int(z[k]) for z in vals) for k in fields}
        n=raw['total']
        yield dict(zip(('input','arm','src','rw'),keys),windows=len(vals),**raw,
                   conflicts_per_1k=1000*raw['conflict']/n if n else '',
                   hits_per_1k=1000*raw['hit']/n if n else '',
                   queue_ns=raw['wait_select_ps']/n/1000 if n else '',
                   command_ns=raw['wait_cmd_ps']/n/1000 if n else '')

def check_dose(rows):
    indexed(rows,'input','t','arm')
    for (s,t),vals in group(rows,'input','t').items():
        arms=indexed(vals,'arm')
        require(set(arms)==set(ARMS))
        a=arms['a']
        for arm,z in arms.items():
            n0,n1,v,block,replaced,idle,natural,n=(int(z[k]) for k in
                   ('n0','n1','video','blocked','replaced','forced_idle','natural_idle','slots'))
            require(min(n0,n1,v,block,replaced,idle,natural)>=0 and n0+n1+v+idle+natural==n,z)
            require(block==replaced+idle and n==int(a['slots']),arm,'counter totals')
            if arm in ('b0','r0','b01'):require(n0==0,z,'blocked n0')
            if arm in ('b1','r1','b01'):require(n1==0,z,'blocked n1')
            if not arm.startswith('r'):require(not replaced,z)
            d0=n0-int(a['n0']);d1=n1-int(a['n1'])
            yield dict(input=s,t=t,arm=arm,n0=n0,n1=n1,delta0=d0,delta1=d1,delta_total=d0+d1,
                partner_change=d1 if arm in ('r0','b0') else d0 if arm in ('r1','b1') else '',
                replaced=replaced,forced=idle,natural=natural,video=v,residual=int(z['residual']))

def generate(records,g):
    results,projection=calculate(load('44A/paired.csv'),records,g)
    dose=list(check_dose(load('44A/dose.csv')))
    require(len(dose)==144 and len(results)==576)
    emit('44A/单源和交互.csv',map(floatrow,results))
    emit('44A/下一时段方向.csv',map(floatrow,projection))
    emit('44A/方向判别汇总.csv',summaries(projection))
    emit('44A/同伴补位与发出差.csv',dose)
    emit('44A/分源排队和行状态.csv',service_summary(load('44A/service.csv')))
    print(len(results),'device effects with controls;',len(dose),'real delivery windows checked')
    return results,projection,dose

def test():
    a=signed(90,92,91,98,100)
    b=signed(90,89,95,95,100)
    require(a['interaction']==Fraction(5,100) and sign(a['X'])=='tie' and sign(b['X'])=='1')
    require(errors(a,b,0)['decision']=='opposite' and errors(a,b,1)['decision']=='abstain')
    require(errors(a,b,0)['regret_if_selected']==Fraction(6,100))
    require(errors(a,b,1)['regret_with_abstain']==Fraction(5,100))
    require(sign(None)=='na' and sign(Fraction(-1,100))=='tie')
    require(signed(5,0,0,0,0)['G0'] is None and signed(2,1,2,5,3)['neither'])
    print('Source sign, dead band, interaction, abstention and regret checks passed.')
if __name__=='__main__':test()
