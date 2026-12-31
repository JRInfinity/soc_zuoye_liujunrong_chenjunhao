"""Real C3 executions compared on pre-registered dynamic inputs and a common 100 us IPC grid."""
from phase41 import *
from compare import *
from permutation import generate as permutations
from ledger import run_ledger

def check_coded(t,samples):
    n=40000//samples
    for f in ('period_code','cores','levels'):
        require(len(t[f])==n,t['case'],f)
    require(set(t['levels'])<=set('MHDUS') and set(t['cores'])<=set('0123-'))
    return t

def sensitivity(development,threshold):
    all_runs=indexed(development,'case')
    raw=load('42D/summary.csv')
    all_runs.update(indexed(raw,'case'))
    ctl=indexed(load('42D/sample_tracks.csv'),'case')
    masks=get_masks(load('42D/low_masks.csv'))
    require(len(ctl)==12)
    alpha=load('42D/governor_tracks.csv')
    masks.update(get_masks(load('41/low_masks.csv')))
    ctl.update(indexed(alpha+load('41/governor_tracks.csv'),'case'))
    summary=[]; transitions=[]; short=[]; detailed=[]
    for k,r in all_runs.items():
        w=int(r['phase_us'])
        s=int(r.get('sample_us') or 100)
        if w not in (500,100) or r['mode'] not in ('c2','c3p4','c3p8'):continue
        b=all_runs[r['base_case']]
        mask=masks[k]
        t=ctl[k]
        if s!=100:check_coded(t,s)
        stats=check_run(r,b,mask)
        per,feedback,events=replay(r,t,mask,threshold,sample_us=s)
        if s!=100:detailed.extend(events)
        for parts,rec in switch_stats(k,per,w,75,events,step=s):
            transitions.append(dict(sample_us=s,**rec))
            if rec['state']=='all':reaction=rec
        require(stats['case']==feedback['case']==reaction['case'] and stats['mode']==feedback['mode'])
        combined={**stats,**feedback,**{a:v for a,v in reaction.items() if a!='state'}}
        summary.append(dict(sample_us=s,**combined,
              decisions=len(per)-1,high_count_pct=100*feedback['high']/(len(per)-1),
              immediate_reverse_pct=100*feedback['rapid']/(len(per)-2),
              changes_ms=(feedback['up']+feedback['down'])/40,step_sum_ms=feedback['abs_change']/40))
    require(set(indexed(summary,'phase_us','sample_us','mode'))==
            set(it.product((500,100),(50,100,200),('c2','c3p4','c3p8'))),'sampling matrix')
    sorted_rows=sorted(summary,key=lambda x:(-x['phase_us'],x['mode'],x['sample_us']))
    emit('42D/反馈周期敏感性.csv',sorted_rows)
    emit('42D/变周期响应.csv',transitions)
    emit('42D/变周期动作.csv',detailed)
    print('Sampling runs',len(summary),'additional measured decisions',len(detailed))
    return sorted_rows

def check_fork(tracks,old,T):
    """First divergent decision must have exactly the same measured history as C2."""
    ref=indexed(old,'phase_us','mode')
    records=[]
    for t in tracks:
        mode=t['mode']
        c=ref[t['phase_us'],'c2']
        ap,aw,ac=track(c)
        bp,bw,bc=track(t)
        z=next((i for i,(a,b) in enumerate(zip(ap,bp)) if a!=b),None)
        eq_until=400 if z is None else z
        require(aw[:eq_until]==bw[:eq_until] and ac[:eq_until]==bc[:eq_until],t['case'],'divergence before control')
        step=4 if mode=='c3p4' else 8
        threshold=1.3 if mode=='c3ref' else T
        if z is not None:
            require(z>0 and aw[z-1] is not None and aw[z-1]>threshold and bp[z]==min(68,ap[z-1]+step),t['case'],z)
        rec=dict(case=t['case'],reference=c['case'],same_all=int(z is None),identical_samples=eq_until,
                 first_policy_change_us=z*100 if z else '',prev_period=ap[z-1] if z else '',
                 original=ap[z] if z else '',new=bp[z] if z else '',cpu=ac[z-1] if z else '',
                 signal=aw[z-1] if z else '',T=threshold)
        records.append(rec)
    emit('42D/首次偏离C2.csv',records)

def counterexample():
    points=load('42D/counterexample.csv')
    require(len(points)==400)
    name='p100-c2'
    mask=get_masks(load('41/low_masks.csv'))[name]
    ref=indexed(load('41/summary.csv'),'case')[name]
    per,w,core=track(indexed(load('41/governor_tracks.csv'),'case')[name])
    cal={int(r['cpu'][-1]):int(r['wait_ticks'])/int(r['misses']) for r in load('41/calibration.csv')}
    obs=[]
    T=float(load(OUT/'41/C3阈值.csv')[0]['threshold'])
    for j,r in enumerate(points):
        require(int(r['idx'])==j+1)
        inst=[int(r[f'i{i}']) for i in range(4)]
        base=[int(r[f'b{i}']) for i in range(4)]
        ratios,bits=check_ipc(inst,base)
        require(bits==mask[j],name,j,'low')
        c=int(r['k'])
        m=int(r['m'])
        v=int(r['w'])/m/cal[c]
        require(v==w[j] and str(c)==core[j],name,j,'exact wait',v,w[j])
        obs.append(dict(idx=j+1,start_us=j*100,state='compute' if j%2==0 else 'stream',p=per[j],
            **{f'ratio{i}':ratios[i] for i in range(4)},worst=min(ratios),mask=format(bits,'x'),
            low=int(bool(bits)),cpu=c,miss=m,wait_ratio=v,above_T=int(v>T),over=int(v>1.12),
            is_cpu_low=int(bool(bits&(1<<c))),tiles0=int(r['n0']),tiles1=int(r['n1']),
            tiles=int(r['n0'])+int(r['n1'])))
    for i in range(4):
        require(sum(int(r[f'i{i}']) for r in points)==int(ref[f'cpu{i}_inst']))
        require(sum(int(r[f'b{i}']) for r in points)==int(ref[f'base_cpu{i}_inst']))
    for i in range(2):require(sum(r[f'tiles{i}'] for r in obs)==int(ref[f'npu{i}_tiles']))
    eq(min(r['worst'] for r in obs),ref['worst_short'])
    emit('42D/反例还原400段.csv',obs)
    print('p100-c2 case: fully paired IPC, NPU tile sum and 400 exact dominant wait ratios checked.')
    return obs

def dev(T,source,out41):
    raw=load('42D/summary.csv')
    alpha=[r for r in raw if int(r['sample_us'])==100 and r['mode']!='cpu-only']
    masks=get_masks(load('42D/low_masks.csv'))
    tracks=load('42D/governor_tracks.csv')
    qualified=indexed(load('42D/guard_tracks.csv'),'case')
    require(set(qualified)=={t['case'] for t in tracks if t['mode']=='c3guard'})
    for t in tracks:
        if t['mode']=='c3guard':t['qualified']=qualified[t['case']]['qualified']
    require(set(indexed(alpha,'phase_us','mode'))==set(it.product(('100','500','5000'),('c3p4','c3p8','c3guard','c3ref'))))
    aliased=indexed(source,'case')
    out=process('42D',alpha,{r['case']:masks[r['case']] for r in alpha},indexed(tracks,'case'),T,design41,aliased)
    check_fork(tracks,load('41/governor_tracks.csv'),T)
    for r in raw:
        if r['mode']!='cpu-only':continue
        check_run(r,r,None)
        previous=aliased['p'+r['phase_us']+'-cpu-only']
        require(all(r[f'cpu{i}_inst']==previous[f'cpu{i}_inst'] for i in range(4)),'paired denominator',r['case'])
    records=out41+out
    emit('42D/同条件含固定对照.csv',records)
    compare('42D',records)
    sensitivity(source,T)
    counterexample()
    return records

def cycle_profile(rows,masks,tracks):
    # Event-time description over 40 repeats of the two-state program. These are
    # repeated views of the same run, not 160 independent random replicates.
    details=[]
    for r in rows:
        k=r['case']
        if r['mode']=='cpu-only':continue
        samples=tracks.get(k)
        if samples:
            per=[8+4*int(x,16) for x in samples['period_code']]
        else:per=[int(r['mode'][5:])]*400
        for i in range(400):
            bits=masks[k][i]
            details.append(dict(case=k,mode=r['mode'],layout=r['layout'],us=i%10*100,
                period=per[i],low=int(bits>0),**{f'low{c}':(bits>>c)&1 for c in range(4)},
                levels=samples['levels'][i] if samples else ''))
    results=[]
    for (layout,m,t),vs in sorted(group(details,'layout','mode','us').items()):
        require(len(vs)==160 and len(group(vs,'case'))==4)
        d=dict(layout=layout,mode=m,start_us=t,end_us=t+100,n=len(vs),
               mean_period=st.mean(v['period'] for v in vs),
               **{f:sum(v[f] for v in vs) for f in ('low','low0','low1','low2','low3')},
               high=sum(v['levels'] in ('U','S') for v in vs) if m in ADAPT else '',
               severe=sum(v['levels']=='S' for v in vs) if m in ADAPT else '')
        results.append(d)
    require(len(results)==180 and sum(v['low'] for v in results)==sum(int(r['low_slices']) for r in rows))
    emit('42V/一毫秒周期内的低段.csv',results)
    for (seed,hz),cases in group([q for q in rows if q['layout']=='S'],'seed','hz').items():
        names=[q['case'] for q in cases if q['mode'] in ('c2','c3p4','c3p8')]
        require(len(names)==3 and all(len({tracks[k][f] for k in names})==1 for f in ('period_code','cores','levels')))
        require(all(masks[k]==masks[names[0]] for k in names))
    return results

def validation(T):
    raw=load('42V/summary.csv')
    def design(r):
        k=r['seed'].lower()+'-'+r['layout'].upper()+'-'+r['hz']
        return k,int(r['hz']),50,50 if r['layout'].upper()=='S' else 300
    matrix=indexed(raw,'seed','layout','hz','mode')
    require(set(matrix)==set(it.product(('a','b'),('S','A'),('75','90'),HEAD+ADAPT)),'validation matrix')
    for seed,layout in it.product(('a','b'),('S','A')):
        c=[matrix[seed,layout,h,'cpu-only'] for h in ('75','90')]
        require(all(c[0][f'cpu{i}_inst']==c[1][f'cpu{i}_inst'] for i in range(4)),seed,layout,'negative control')
    masks=get_masks(load('42V/low_masks.csv'))
    tracks=indexed(load('42V/feedback_tracks.csv'),'case')
    for t in tracks.values():check_coded(t,100)
    mixed=process('42V',raw,masks,tracks,T,design)
    cycle_profile(raw,masks,tracks)
    compare('42V',mixed)
    return mixed

if __name__=='__main__':
    T,source,results=generate()
    dev(T,source,results)
    if (IN/'42V/summary.csv').exists():validation(T)
