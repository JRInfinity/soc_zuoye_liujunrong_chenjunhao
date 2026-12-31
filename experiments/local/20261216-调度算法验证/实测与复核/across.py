"""Cross-batch fixed setting check. Keep new O, SD and HD distinct and compare only common conditions."""
from checks import *
from fractions import Fraction
FIXED=tuple('fixed'+str(p) for p in (24,28,32,36,40))
FB=('c2','c3p8')
LIMITS=(0,20,40,80,400)

def load_cases(stage,paths):
    source=indexed(load(stage+'/summary.csv'),'case')
    mask=indexed(load(stage+'/low_masks.csv'),'case')
    tables=indexed(load(OUT/stage/'逐例指标.csv'),'case')
    rows=[]
    for case,x in source.items():
        if x['mode'] not in (FIXED+FB if stage in ('42V','43C') else FIXED):continue
        if stage=='43C' and x['input'] in ('D5','D1'):continue
        if stage=='44C' and x['addr']!='O':continue
        b=source[x['base_case']]
        perf=tables[case]
        require(x['mode']==perf['mode'] and b['mode']=='cpu-only')
        require(int(x['phase_us'])==int(b['phase_us']))
        hz=int(x.get('hz',75))
        require(hz==int(perf['hz']))
        if stage=='41':
            seed,phase='orig','S'
            condition=x['phase_us']+'us'
        else:
            require(x['phase_us']=='500')
            seed=x['seed'];phase=x['layout']
            for field in ('seed','layout','hz'):require(x[field]==b[field],stage,case)
            condition=seed+phase+str(hz)
        orig=paths[stage,case]
        require(orig['actual_stage']==stage and not int(orig['reused']))
        require(orig['base_case']==x['base_case'] and orig['base_stats_sha256']==paths[stage,x['base_case']]['stats_sha256'])
        values=[]
        for j in range(4):
            require(int(x[f'cpu{j}_cycles'])==int(b[f'cpu{j}_cycles'])==40000000)
            ratio=Fraction(int(x[f'cpu{j}_inst']),int(b[f'cpu{j}_inst']))
            eq(ratio,perf['r'+str(j)])
            values.append(ratio)
        rmin=min(values)
        eq(rmin,perf['rmin'])
        ok=int(10*rmin>=9 and int(x['isp_loss'])==int(x['display_loss'])==0)
        require(ok==int(perf['primary']))
        m=[int(z,16) for z in mask[case]['low_mask']]
        require(len(m)==400)
        ms=mask_stats(m)
        for k,v in ms.items():require(int(perf[k])==v,k,v)
        n0,n1=[int(x[f'npu{j}_tiles']) for j in (0,1)]
        require(n0+n1==int(perf['tiles']))
        g=max(float(x[f'max_gap{j}_us']) for j in (0,1))
        eq(g,perf['gap'])
        rows.append(dict(stage=stage,seed=seed,phase=phase,phase_us=int(x['phase_us']),hz=hz,
            condition=condition,mode=x['mode'],case=case,base_case=x['base_case'],
            **{f'r{i}':float(z) for i,z in enumerate(values)},rmin=float(rmin),low=ms['low'],
            longest=ms['longest'],corelow=ms['corelow'],primary=ok,
            joint=int(ok and ms['low']<=40),n0=n0,n1=n1,tiles=n0+n1,gap=g,
            actual_folder=orig['actual_folder'],base_folder=orig['base_folder']))
    check_grid(stage,rows)
    return rows

def check_grid(stage,rows):
    if stage=='41':
        cells={'100us','500us','5000us'}
    else:
        seeds={'42V':'ab','43C':'cd','44C':'ef'}[stage]
        cells={s+ph+h for s,ph,h in it.product(seeds,'A' if stage=='44C' else 'AS',('75','90'))}
    modes=FIXED+FB if stage in ('42V','43C') else FIXED
    require(set(indexed(rows,'condition','mode'))==set(it.product(cells,modes)),stage)
    for c,v in group(rows,'condition').items():
        require(len({z['base_folder'] for z in v})==1,stage,c,'mismatched CPU-only baselines')

def totals(label,rows,choices):
    cohort=[x for x in rows if x['mode'] in choices]
    conditions=set(x['condition'] for x in cohort)
    require(set(indexed(cohort,'condition','mode'))==set(it.product(conditions,choices)))
    for mode in choices:
        series=[x for x in cohort if x['mode']==mode]
        primary=sum(x['primary'] for x in series)
        tiles=sum(x['tiles'] for x in series)
        for bound in LIMITS:
            valid=[x for x in series if x['primary'] and x['low']<=bound]
            covered=len(valid)==len(series)
            yield dict(group=label,mode=mode,budget=bound,inputs=len(series),primary=primary,covered=len(valid),all_ok=int(covered),
                 low=sum(x['low'] for x in series),low_fraction=sum(x['low'] for x in series)/(len(series)*400),
                 max_low=max(x['low'] for x in series),longest=max(x['longest'] for x in series),
                 min_retention=min(x['rmin'] for x in series),max_gap=max(x['gap'] for x in series),
                 npu0=sum(x['n0'] for x in series),npu1=sum(x['n1'] for x in series),
                 raw_tiles_all_inputs=tiles,compliant_tiles_all_inputs=tiles if covered else '',
                 failed_cases='|'.join(sorted(x['case'] for x in series if x not in valid)))

def verify_grid_tests(rows):
    # Negative test on a changed denominator within a single workload.
    original=rows[0]
    sample=[{**v,'base_folder':v['base_folder']+'-different'} if v is original else v for v in rows]
    try:check_grid('41',sample)
    except ValueError as exc:require('mismatched CPU-only' in str(exc))
    else:raise AssertionError('missed baseline mutation')
    for bad in (rows[:-1],rows+[rows[0]]):
        try:check_grid('41',bad)
        except ValueError:pass
        else:raise AssertionError('incomplete grid')

def trajectories(before):
    def series(srcs,suffix):
        return {(stage,r['case']):r for stage in srcs for r in load(stage+'/'+suffix+'.csv')}
    stages=('42V','43C')
    tracks=series(stages,'feedback_tracks')
    masks=series(stages,'low_masks')
    systems=series(stages,'summary')
    def differences(values):
        x,y=values
        require(len(x)==len(y)==400)
        return sum(a!=b for a,b in zip(x,y))
    # These are matched labels, not the unrounded wait ratios.
    pairs=[]
    for name,items in sorted(group(before,'condition').items()):
        bymode=indexed(items,'mode')
        c,d=[bymode[policy] for policy in FB]
        k=[(z['stage'],z['case']) for z in (c,d)]
        runs=[tracks[key] for key in k]
        diffs={col+'_changes':differences(r[col] for r in runs) for col in ('levels','period_code','cores')}
        md=differences(masks[key]['low_mask'] for key in k)
        fields=[f'cpu{j}_inst' for j in range(4)]+['npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us','isp_loss','display_loss']
        diff=sorted(col for col in fields if len({systems[key][col] for key in k})!=1)
        severe=[r['levels'].count('S') for r in runs]
        first=next((i+1 for i,(a,b) in enumerate(zip(runs[0]['period_code'],runs[1]['period_code'])) if a!=b),'')
        pairs.append(dict(input=name,phase=c['phase'],case_c2=c['case'],case_c3=d['case'],c2_severe=severe[0],
            c3_severe=severe[1],first_period_change=first,**diffs,low_mask_changes=md,
            summary_different='|'.join(diff),all_observed_equal=int(not any(diffs.values()) and not md and not diff)))
    require(len(pairs)==16)
    emit('跨批/同输入反馈信号与结果差异.csv',pairs)
    return pairs

def evaluate(full=False):
    paths=indexed(load(OUT/'各例原件与分母位置.csv'),'stage','case')
    data={k:load_cases(k,paths) for k in ('41','42V','43C')+(('44C',) if full else ())}
    verify_grid_tests(data['41'])
    rows=sum(data.values(),[])
    indexed(rows,'actual_folder')
    dev=data['41']
    before=data['42V']+data['43C']
    trajectories(before)
    reports=[('development',dev,FIXED),('a_b',data['42V'],FIXED+FB),
             ('c_d',data['43C'],FIXED+FB),('a_d',before,FIXED+FB)]
    for ph in 'SA':
        reports.append(('a_d_'+ph,[x for x in before if x['phase']==ph],FIXED+FB))
    if full:
        later=data['44C']
        reports.extend([('e_f_O',later,FIXED),('a_f_O_A',[x for x in before+later if x['phase']=='A'],FIXED),
                        ('a_f_O_all',before+later,FIXED)])
    combined=[z for args in reports for z in totals(*args)]
    choices=[]
    for (group_id,limit),values in group(combined,'group','budget').items():
        match=[z for z in values if z['all_ok'] and z['mode'] in FIXED]
        best=max((z['raw_tiles_all_inputs'] for z in match),default=None)
        selected=[z['mode'] for z in match if z['raw_tiles_all_inputs']==best]
        choices.append(dict(group=group_id,budget=limit,inputs=values[0]['inputs'],
            feasible='|'.join(z['mode'] for z in match),max_tiles=best if selected else '',best_fixed='|'.join(selected)))
    locked=next(z for z in choices if z['group']=='development' and z['budget']==40)
    require(locked['best_fixed']=='fixed28','frozen selection changed')
    contrasts=[]
    for sample,entries in sorted(group(before,'condition').items()):
        c=indexed(entries,'mode')
        x=c[locked['best_fixed']]
        for k in FB:
            y=c[k]
            require(x['base_folder']==y['base_folder'])
            contrasts.append(dict(stage=x['stage'],condition=sample,mode=k,baseline=x['case'],case=y['case'],
                common_primary=int(x['primary'] and y['primary']),common_joint=int(x['joint'] and y['joint']),
                fixed_ok=x['joint'],other_ok=y['joint'],delta_tiles=y['tiles']-x['tiles'],
                delta_n0=y['n0']-x['n0'],delta_n1=y['n1']-x['n1'],delta_low=y['low']-x['low'],
                delta_longest=y['longest']-x['longest'],delta_gap_us=y['gap']-x['gap'],
                delta_min_pp=100*(y['rmin']-x['rmin'])))
    require(len(contrasts)==32)
    emit('跨批/同配置复核原件.csv',rows)
    emit('跨批/覆盖和约束后可比完成量.csv',combined)
    emit('跨批/固定间隔的完整覆盖.csv',choices)
    emit('跨批/两种反馈相对固定28.csv',contrasts)
    print('Original layout comparison',len(rows),'independent run paths. Development candidate',locked['best_fixed'],'common pairs',len(contrasts))
    return rows,combined,choices,contrasts
