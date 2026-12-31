"""Independent implementation of preregistration 16. All integer snapshots and timing are supplied by gem5."""
from checks import *
from fractions import Fraction
from statistics import mean
from dynamics import FIXED,check_run
from phase41 import get_masks
from layouts import contrast
from sources import TOLS,sign
from probes import floatrow
from compare import delta,compare
from c4 import estimate

PLACEMENTS=('O','SDn','SDs','HDn','HDs')
SEEDS=('e','f')
RATES=(75,90)
INPUTS={s+str(h)+a:(s,h,a) for s,h,a in it.product(SEEDS,RATES,PLACEMENTS)}
TAGGED=('one0','one1','alt','both','bank','active','neutral','probe')
MODES=('cpu-only',)+FIXED+TAGGED
DYNAMIC=('bank','active')
COST_ONLY=('neutral','probe')

def raw_fields(v,n):
    a=[int(t) for t in v.split('|')]
    require(len(a)==n and min(a)>=0)
    return a

def decide(v):
    require(len(v)==4 and all(x in ('0','1','a','?') for x in v))
    yes={x for x in v if x in ('0','1')}
    if len(yes)==1:return next(iter(yes)),'unique'
    return 'a','conflict' if yes else ('insufficient' if set(v)=={'?'} else 'weak')

def pick_bank(c,n0,n1):
    require(len(c)==len(n0)==len(n1)==16 and min(c+n0+n1)>=0)
    m,u,v=map(sum,(c,n0,n1))
    if min(m,u,v)<32:return '?',None
    rank=sum(i*(j*v-k*u) for i,j,k in zip(c,n0,n1))
    diff=Fraction(rank,m*u*v)
    require(-1<=diff<=1)
    return ('0' if 4*diff>1 else '1' if 4*diff< -1 else 'a'),diff

def pick_active(s):
    require(len(s)==8 and min(s)>=0)
    e0,e1=estimate(*s[:4]),estimate(*s[4:])
    if e0 is None or e1 is None:return '?',e0,e1
    d=e0-e1
    if 20*e0>=1 and 100*d>1:return '0',e0,e1
    if 20*e1>=1 and 100*d< -1:return '1',e0,e1
    return 'a',e0,e1

def choices(method,all_cases):
    rows=load(f'44C/{method}_votes.csv')
    expected={r['case']:r['input'] for r in all_cases if r['mode']==method}
    start=1 if method=='bank' else 0
    require(set(indexed(rows,'case','k'))==set(it.product(expected,map(str,range(start,40)))))
    for r in rows:
        k=int(r['k'])
        input_id=expected[r['case']]
        data={}
        v=[]
        if method=='bank':
            n0,n1=(raw_fields(r['n'+str(i)],16) for i in (0,1))
            data.update(n0=sum(n0),n1=sum(n1))
            for i in range(4):
                c=raw_fields(r[f'c{i}'],16)
                letter,val=pick_bank(c,n0,n1)
                v.append(letter)
                data[f'reads{i}']=sum(c)
                data[f'h{i}']=val
        else:
            data.update(first=k%2,res0=int(r['res0']),res1=int(r['res1']))
            require(data['res0'] in (0,1) and data['res1'] in (0,1))
            for i in range(4):
                letter,x,y=pick_active(raw_fields(r[f'c{i}'],8))
                v.append(letter)
                data[f'e0cpu{i}']=x
                data[f'e1cpu{i}']=y
        verdict,reason=decide(v)
        require(verdict==r['choice'],r['case'],k,verdict,r['choice'])
        owner=input_id[-1]
        alignment='none' if owner not in ('n','s') else 'skip' if verdict=='a' else (
            'P' if int(verdict)==int(owner=='s') else 'Q')
        yield floatrow(dict(condition=input_id,case=r['case'],mode=method,k=k,
            vote=''.join(v),choice=verdict,reason=reason,alignment=alignment,**data))

def gated(mode,k,choice='a'):
    """Intervals (us,us], relative to the beginning of epoch k. A two-bit mask never blocks videos."""
    require(mode in TAGGED and 0<=k<40 and choice in ('a','0','1'))
    if mode in ('active','neutral','probe'):
        yield 60,120,1<<(k%2)
        yield 180,240,1<<(1-k%2)
        if mode=='probe':return
        start=12
    else:start=0
    fixed={'one0':'0','one1':'1'}.get(mode,'a')
    if mode in DYNAMIC:fixed=choice
    for j in range(start,50):
        if mode=='both':yield 20*j,20*j+5,3
        else:yield 20*j,20*j+10,1<<(j%2 if fixed=='a' else int(fixed))

def slot_count(t,p=24):
    # Absolute 1 GHz issue ticks, 50 us warmup. Upper endpoint included.
    return (50000+t*1000)//p-50000//p

def profile(mode,by_epoch):
    p=int(mode[5:]) if mode in FIXED else 24
    require(mode in FIXED+TAGGED)
    require(set(by_epoch)==(set(range(1,40)) if mode=='bank' else set(range(40)) if mode=='active' else set()))
    intervals=[];end=0
    dur=[0,0];masked=[0,0]
    any_mask=0
    if mode in TAGGED:
        for k in range(40):
            time=[0,0]
            for begin,stop,m in gated(mode,k,by_epoch.get(k,'a')):
                require(0<=begin<stop<=1000)
                a=1000*k+begin;b=1000*k+stop
                require(end<=a and m in (1,2,3))
                n=slot_count(b)-slot_count(a)
                any_mask+=n
                end=b
                intervals.append((a,b,m))
                for i in (0,1):
                    if m&(1<<i):
                        time[i]+=stop-begin
                        masked[i]+=n
            require(sum(time)==(120 if mode=='probe' else 500))
            for i in range(2):dur[i]+=time[i]
    encoded=''.join(f'{a},{b},{m}\n' for a,b,m in intervals).encode()
    return dict(slots=slot_count(40000,p),mask0_us=dur[0],mask1_us=dur[1],
       mask0_slots=masked[0],mask1_slots=masked[1],at_least_one=any_mask,
       device_us=sum(dur),period=p,mask_intervals=len(intervals),exposure_sha256=sha(encoded))

def check_dose(r,stamp,stats):
    require(r['case']==stats['case'] and r['mode']==stats['mode'])
    require(int(r['slots'])==stats['slots']==stamp['slots'])
    for f in ('mask0_us','mask1_us','mask0_slots','mask1_slots'):
        require(int(r[f])==stamp[f],r['case'],f,r[f],stamp[f])
    n0,n1,v,b,n=(int(r[k]) for k in ('n0','n1','video','blocked','natural'))
    require(min(n0,n1,v,b,n)>=0 and n0+n1+v==stats['grants'] and b+n==stats['idle'])
    require(b<=stamp['at_least_one'])
    for i,a in enumerate([n0,n1]):require(a<=stats['slots']-stamp[f'mask{i}_slots'])
    return dict(**stamp,n0=n0,n1=n1,npu_grants=n0+n1,video=v,blocked=b,natural=n,grant_share0=n0/(n0+n1))

def address_contrasts(entries):
    fixed=indexed(entries,'input','mode')
    effects=[]
    for inp,(s,h,a) in INPUTS.items():
        x,y,u=(fixed[inp,tag] for tag in ('one0','one1','cpu-only'))
        for c in range(4):
            field=f'cpu{c}_inst'
            z=Fraction(int(x[field])-int(y[field]),int(u[field]))
            effects.append(dict(condition=inp,seed=s,hz=h,addr=a,cpu=c,x=z,
                        **{f'choice{tol}':sign(z,tol) for tol in TOLS}))
    indexed_effect=indexed(effects,'condition','cpu')
    swaps=[]
    for (s,h,layout,c) in it.product(SEEDS,RATES,('SD','HD'),range(4)):
        anchors=[s+str(h)+layout+j for j in 'ns']
        x,y=(indexed_effect[inp,c]['x'] for inp in anchors)
        swaps.append(dict(seed=s,hz=h,layout=layout,cpu=c,n=anchors[0],s=anchors[1],
              Xn=x,Xs=y,page=(x-y)/2,number=(x+y)/2,**{f'class{p}':contrast(x,y,p) for p in TOLS}))
    return effects,swaps

def comparisons(runs):
    rows=[];costs=[]
    db=indexed(runs,'condition','mode')
    for inp in INPUTS:
        for mode,ref in it.product(TAGGED,('alt','both','fixed24','fixed28','one0','one1','neutral')):
            if mode==ref:continue
            a,b=db[inp,mode],db[inp,ref]
            diff=a['npu_grants']-b['npu_grants']
            rows.append(dict(**delta(a,b),delta_grants=diff,delta_n0=a['n0']-b['n0'],delta_n1=a['n1']-b['n1'],
                         grant_diff_pct=100*diff/b['npu_grants'],
                         close_grants=int(100*abs(diff)<=b['npu_grants']),same_time=int(a['device_us']==b['device_us'])))
        seq=[db[inp,tag] for tag in ('fixed24','probe','neutral','active')]
        extra=db[inp,'alt']
        for field,scale in [('tiles',1),('tiles0',1),('tiles1',1),('gap',1),('npu_grants',1),
                            ('rmin',100),('low',1),('longest',1)]+[(f'r{i}',100) for i in range(4)]:
            d1,d2,d3=(scale*(b[field]-a[field]) for a,b in zip(seq,seq[1:]))
            net=scale*(seq[-1][field]-seq[0][field])
            eq(net,d1+d2+d3)
            costs.append(dict(condition=inp,metric=field,scale=scale,probe_minus_fixed24=d1,neutral_minus_probe=d2,
                         active_minus_neutral=d3,total_vs_fixed24=net,neutral_minus_alt=scale*(seq[2][field]-extra[field])))
    emit('44C/同输入发出量和限制时间比较.csv',rows)
    emit('44C/先探测再轮换再选择.csv',costs)
    return rows,costs

def evaluate():
    src=load('44C/summary.csv')
    require(set(indexed(src,'input','mode'))==set(it.product(INPUTS,MODES)))
    cases=indexed(src,'case')
    low=get_masks(load('44C/low_masks.csv'))
    dose=indexed(load('44C/dose.csv'),'case')
    require(set(dose)=={r['case'] for r in src if r['mode']!='cpu-only'})
    data={}
    for mode in DYNAMIC:
        evidence=list(choices(mode,src))
        emit(f'44C/{mode}逐周期判定.csv',evidence)
        data.update(group(evidence,'case'))
    runs=[];baseline=defaultdict(set)
    for k,r in cases.items():
        inp=r['input']
        s,h,a=INPUTS[inp]
        require(r['seed']==s and int(r['hz'])==h and r['addr']==a and r['layout']=='A' and int(r['phase_us'])==500)
        b=cases[r['base_case']]
        require(b['input']==inp,k)
        stats=check_run(r,b,low.get(k),h)
        if not stats:
            baseline[s,a[0]].add(tuple(int(b[f'cpu{i}_inst']) for i in range(4)))
            continue
        votes={z['k']:z['choice'] for z in data.get(k,[])}
        choices0=Counter(votes.values())
        which=Counter(z['alignment'] for z in data.get(k,[]))
        reasons=Counter(z['reason'] for z in data.get(k,[]))
        sched=profile(r['mode'],votes)
        details=check_dose(dose[k],sched,stats)
        runs.append(dict(condition=inp,seed=s,addr=a,series=a if a=='O' else a[:2],**stats,
                    **{f:v for f,v in details.items() if f not in stats},k0=choices0['0'],k1=choices0['1'],ka=choices0['a'],
                    conflict=reasons['conflict'],insufficient=reasons['insufficient'],weak=reasons['weak'],P=which['P'],Q=which['Q']))
    require(len(baseline)==6 and all(len(v)==1 for v in baseline.values()))
    emit('44C/逐例指标.csv',runs)
    effects,swaps=address_contrasts(src)
    emit('44C/每核单台方向.csv',map(floatrow,effects))
    emit('44C/长窗地址与编号分解.csv',map(floatrow,swaps))
    comparisons(runs)
    for series in ('O','SD','HD'):
        rows=[r for r in runs if r['series']==series and r['mode'] not in COST_ONLY]
        compare('44C/'+series,rows,directional=True)
    print('Directed gating profiles',len(runs),'decisions',sum(len(v) for v in data.values()),'address swaps',len(swaps))
    return runs,effects,swaps,data

def test():
    require(len(INPUTS)*len(MODES)==280)
    require(decide('0?00')==('0','unique') and decide('??1?')==('1','unique'))
    require(decide('01aa')==('a','conflict') and decide('????')==('a','insufficient') and decide('a?a?')==('a','weak'))
    z=[0]*14;x=[32,0]+z;y=[0,32]+z
    require(pick_bank(x,x,y)==('0',1) and pick_bank(x,y,x)==('1',-1))
    require(pick_bank([20,12]+z,x,y)==('a',Fraction(1,4)))
    require(pick_bank([12,20]+z,x,y)==('a',Fraction(-1,4)))
    require(pick_bank([0,31]+z,x,y)==('?',None) and pick_bank(x,y,y)==('a',0))
    require(pick_active([95,100,32,32,96,100,32,32])[0]=='a')
    require(pick_active([95,100,32,32,97,100,32,32])[0]=='0')
    require(pick_active([97,100,32,32,95,100,32,32])[0]=='1')
    require(pick_active([97,100,32,31,95,100,32,32])[0]=='?')
    for p in [24,28,32,36,40]:
        for t in (1,3,100,199,400):
            require(sum(slots([p]*t))==slot_count(t*100,p))
    synthetic={}
    for mode in FIXED+TAGGED:
        plan=({i:'a' for i in range(1,40)} if mode=='bank' else {i:'a' for i in range(40)} if mode=='active' else {})
        result=profile(mode,plan)
        require(result['device_us']==(0 if mode in FIXED else 4800 if mode=='probe' else 20000))
        if mode in ('alt','both','neutral','probe','active','bank'):require(result['mask0_us']==result['mask1_us'])
        if mode=='one0':require(result['mask0_us']==20000)
        if mode=='one1':require(result['mask1_us']==20000)
        synthetic[mode]=result
    require(synthetic['bank']==synthetic['alt'] and synthetic['active']==synthetic['neutral'])
    require(synthetic['both']['at_least_one']<synthetic['alt']['at_least_one'])
    p=profile('active',{i:'0' for i in range(40)})
    require((p['mask0_us'],p['mask1_us'])==(17600,2400))
    print('Directed votes, exact thresholds, timing and abstention tests passed.')
if __name__=='__main__':test()
