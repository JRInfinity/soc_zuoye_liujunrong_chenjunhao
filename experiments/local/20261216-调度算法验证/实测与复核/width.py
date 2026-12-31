"""Functional coverage of 4.3D. Predeclared response to a gap in the primary 4.3C inputs."""
from checks import *
from c4 import recover,parse,hybrid_stop,verify_examples
from phase41 import get_masks
from dynamics import check_run
from compare import delta
from statistics import median_low

INPUT=('D5','D1','cA75','dS90')
EQUAL={'u20':20,'u100':100}
TEST=tuple(EQUAL)+('h96','h1024','he','hl')
REPLAY=tuple('r'+x for x in TEST)

def lock(stops):
    require(stops and all(int(z['w'])==hybrid_stop(z)==50 for z in stops))
    v=[max(1,median_low(int(z['count20']) for z in stops)),median_low(int(z['count50']) for z in stops)+1]
    return dict(h96=96,h1024=1024,he=v[0],hl=v[1])

def calibrate():
    src=indexed(load('43C/summary.csv'),'case')
    rows=load('43C/hybrid_stops.csv')
    indexed(rows,'case','t')
    train=[r for r in rows if src[r['case']]['input']=='D5' and int(r['cpu'])>=0]
    params=lock(train)
    require(len(train)==23 and len(rows)==380)
    report=[]
    for k,data in list(group(rows,'case').items())+[('all',rows)]:
        require(all(int(z['cpu'])>=0 and int(z['w'])==hybrid_stop(z)==50 for z in data))
        lower=1+max(int(z['count20']) for z in data)
        upper=min(int(z['count50']) for z in data)
        require(lower<=320<=upper)
        report.append(dict(case=k,target=320,events=len(data),width=50,k_min=lower,k_max=upper,n_integer=upper-lower+1,
               min20=min(int(z['count20']) for z in data),max20=lower-1,min50=upper,max50=max(int(z['count50']) for z in data)))
    emit('43C/同一停点的阈值区间.csv',report)
    emit('43C/分支核查开发值.csv',[dict(sample='D5',training_n=len(train),lower_median_order=(len(train)+1)//2,**params)])
    print('Hybrid measured count range for identical 50us stops',report[-1]['k_min'],report[-1]['k_max'],'test points:',params)
    return params

def identity(h0,h1,m0,m1):
    keys=[f'cpu{i}_inst' for i in range(4)]+[f'cpu{i}_cycles' for i in range(4)]+[
         'slots','grants','isp_loss','display_loss','isp_due','display_due','isp_delivered','display_delivered',
         'low_slices','low_core_slices','longest_low_slices','npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us']
    if h0['mode']=='cpu-only' and h1['mode']=='cpu-only':
        # No active NPU means no completion-gap definition.
        keys=[k for k in keys if not k.startswith('max_gap')]
    failed=[k for k in keys if float(h0[k])!=float(h1[k])]
    if m0!=m1:failed.append('low_mask')
    return failed

def corroborate():
    src=indexed(load('43C/summary.csv'),'input','mode')
    low=get_masks(load('43C/low_masks.csv'))
    c=indexed(load('43C/control.csv'),'input','mode')
    report=[]
    for inp in sorted({k[0] for k in src}):
        for x,y in [('demand','hybrid'),('rd','rh')]:
            a,b=(src[inp,t] for t in (x,y))
            f=identity(a,b,low[a['case']],low[b['case']])
            seq=[parse(c[inp,t]['schedule']) for t in (x,y)]
            require(not f and seq[0]==seq[1],inp,x,y,f)
            report.append(dict(condition=inp,ref=a['case'],test=b['case'],events=len(seq[0]),
                               different=0,paired_low_masks=400,tiles=int(a['npu0_tiles'])+int(a['npu1_tiles'])))
    emit('43C/按需与混合决策等价.csv',report)

def verify_stops(events,limits):
    lookup={(e['case'],e['t']):e for e in events if e['mode'] in limits}
    measured=load('43D/hybrid_stops.csv')
    result=[]
    for q in measured:
        e=lookup.pop((q['case'],int(q['t'])))
        target=limits[e['mode']]
        w=hybrid_stop(q,target)
        require(w==int(q['w'])==e['w'])
        if int(q['cpu'])<0:kind='no_eligible'
        elif w==100:kind='timeout_met' if int(q['count100'])>=target else 'timeout_short'
        else:kind='reached'
        result.append(dict(case=e['case'],condition=e['input'],mode=e['mode'],t=e['t'],threshold=target,
               count_cpu=int(q['cpu']),w=w,reason=kind,p=e['p'],residual=e['residual']))
    require(not lookup,'missing adaptive stops')
    emit('43D/逐事件目标计数和到期.csv',result)
    return result

def evaluate(g):
    limits=calibrate()
    src=load('43D/summary.csv')
    index=indexed(src,'input','mode')
    require(set(index)==set(it.product(INPUT,('cpu-only',)+TEST+REPLAY)))
    measured=indexed(load('43D/control.csv'),'input','mode')
    require(set(measured)==set(it.product(INPUT,TEST+REPLAY)))
    low=get_masks(load('43D/low_masks.csv'))
    prior=indexed(load('43C/summary.csv'),'input','mode')
    old_masks=get_masks(load('43C/low_masks.csv'))
    prior_events=indexed(load('43C/control.csv'),'input','mode')
    used={k:v for k,v in indexed(load(OUT/'43C/逐例指标.csv'),'condition','mode').items() if k[0] in INPUT}
    results=[];actions=[];details=[]
    for inp in INPUT:
        base=index[inp,'cpu-only']
        old=prior[inp,'cpu-only']
        require(all(base[f'cpu{i}_inst']==old[f'cpu{i}_inst'] for i in range(4)))
        hz=int(old['hz'])
        check_run(base,base,None,hz)
        for mode in TEST+REPLAY:
            name=mode[1:] if mode in REPLAY else mode
            r=index[inp,mode]
            require(int(r['hz'])==hz and r['phase_us']==old['phase_us'])
            record=measured[inp,mode]
            require(record['case']==r['case'] and int(record['g'])==g)
            # All u20/u100 cases use the full 110 us fit rule, matching hybrid.
            # Recover the actual width from every event, not the nominal parameter.
            mimic=dict(record,mode='hybrid' if mode in TEST else 'rh',w=50)
            peer=None if mode in TEST else dict(measured[inp,name],mode='hybrid',w=50)
            stream,stats=recover(mimic,peer)
            for v in stream:
                v['mode']=mode
                if name in EQUAL:require(v['w']==EQUAL[name])
            stats['mode']=mode
            counted=check_run(r,base,low[r['case']],hz)
            require(stats['slots']==counted['slots'] and stats['blocked']<=counted['idle'])
            widths=[q['w'] for q in stream]
            require(sum(stats[f'w{w}'] for w in (20,50,100))==len(widths))
            changes=sum(a!=b for a,b in zip(widths,widths[1:]))
            details.append(dict(**stats,distinct_widths=len(set(widths)),width_changes=changes,threshold=limits.get(name,'')))
            results.append(dict(condition=inp,**counted))
            actions.extend(stream)
    n=verify_examples(actions,'43D',TEST)
    stops=verify_stops(actions,limits)
    emit('43D/逐例指标.csv',results)
    emit('43D/触发和控制.csv',actions)
    emit('43D/分支覆盖统计.csv',details)
    delta_report=[];equal_report=[]
    db=indexed(results,'condition','mode')
    for inp,mode in it.product(INPUT,TEST):
        x,y=(db[inp,z] for z in (mode,'r'+mode))
        costs=delta(x,y)
        ref=used[inp,'fixed24']
        note=dict(condition=inp,mode=mode,online=x['case'],replay=y['case'],
                  replay_primary=y['primary'],replay_target=y['target'],primary=x['primary'],target=x['target'])
        for f in ('tiles','low','gap','rmin'):
            factor=100 if f=='rmin' else 1
            old=float(ref[f])
            cost=factor*(y[f]-old)
            action=factor*(x[f]-y[f])
            eq(cost+action,factor*(x[f]-old))
            note.update({f+'_probe':cost,f+'_action':action,f+'_net':cost+action,
                f+'_vs320':factor*(x[f]-float(used[inp,'hybrid'][f])),f+'_vs28':factor*(x[f]-float(used[inp,'fixed28'][f]))})
        delta_report.append(note)
        if mode in EQUAL:continue
        cur=parse(measured[inp,mode]['schedule'])
        widths={e.w for e in cur}
        if len(widths)!=1:continue
        width=next(iter(widths))
        ref_mode={20:'u20',50:'hybrid',100:'u100'}[width]
        if width==50:raw,track,mask=prior,prior_events,old_masks
        else:raw,track,mask=index,measured,low
        h0=index[inp,mode];h1=raw[inp,ref_mode]
        f=identity(h0,h1,low[h0['case']],mask[h1['case']])
        require(not f and cur==parse(track[inp,ref_mode]['schedule']),inp,mode,ref_mode,f)
        equal_report.append(dict(condition=inp,mode=mode,case=h0['case'],reference=h1['case'],width=width,same=1))
    if equal_report:emit('43D/单一停止点与等宽对照.csv',equal_report)
    emit('43D/开销及相对原阈值的差.csv',delta_report)
    print('Coverage',Counter(q['w'] for q in stops),'same width pairs',len(equal_report),'verified examples',n)
    return results,details,actions,stops

def test():
    s=[dict(cpu=0,w='50',count20=str(i),count50=str(i+222)) for i in (115,146,110,136,126,120)]
    require(lock(s)==dict(h96=96,h1024=1024,he=120,hl=343))
    r=dict(cpu='0',count20='120',count50='320',count100='410')
    require([hybrid_stop(r,z) for z in (120,121,320,321,410,411)]==[20,50,50,100,100,100])
    print('Verified train-only median rank and alternative count thresholds.')
if __name__=='__main__':test()
