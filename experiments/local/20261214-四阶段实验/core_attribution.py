"""Reconcile per-CPU instantaneous performance, L1D pressure and throttle events.

An event means at least one CPU retired less than 90% of its own matching
100-us baseline IPC. A core-event is one particular CPU in one such interval.
All overlap measures here are descriptive and refer to the *same* interval.
"""

from itertools import groupby,product
from auditlib import read,write,keyed,eq
from dram_check import observations
from feedback_check import unpack
from stage1_check import R,G,PHASES
from stage3_check import C1,C2
from tradeoffs import PROFILE,MODES
from precision import changes96,prior_mask,statistics


def episodes(flags):
    lengths=[len(list(run)) for on,run in groupby(flags) if on]
    return len(lengths),max(lengths,default=0),sum(lengths)


def count():
    recorded=keyed('dram_masks.csv',('stage','case'))
    actual,lookup=observations()
    assert set(recorded)==set(actual)
    baselines={r['case'] for r in read('dram_results.csv') if r['stage']=='base'}
    assert baselines and {x['baseline_case'] for x in recorded.values()}<=baselines
    detail=keyed('dram_core_100us.csv',('case','slice'))
    ties=changes96()
    tapes={s:keyed(s1+'_tracks.csv') for s,s1 in [('3','s3'),('4A','s4a')]}
    steps=keyed('s2_steps.csv',('case','slice'))
    calibrated=keyed('s3_outcomes.csv')
    selection=keyed('s3b_sample.csv',('control',))['self']
    ref=keyed('s3b_results.csv')[selection['case']]
    assert recorded['4A',ref['source_case']]['low_mask'].lower()==selection['low_mask'].lower()
    for ph,policy in product(PHASES,(R,G)):
        refs=lookup['2',ph,'original',policy],lookup['1',ph,policy,policy],lookup['mode',75,ph,0,C1,policy]
        assert len({recorded[key]['low_mask'].lower() for key in refs})==1
    result=[]
    matches=[]
    totals=[]
    for (stage,case),src in sorted(recorded.items()):
        r=actual[stage,case]
        swapped=r.get('layout')=='swapped'
        stream=(0,2) if swapped else (1,3)
        values=[int(x,16) for x in src['low_mask']]
        assert len(values)==340
        w={i:[int(bool(v&(1<<i))) for v in values] for i in range(4)}
        core=[episodes(w[i]) for i in range(4)]
        counts=[v[-1] for v in core]
        n,streak,any_low=episodes([v!=0 for v in values])
        multi=sum(v.bit_count()>1 for v in values)
        assert sum(counts)==sum(v.bit_count() for v in values)
        assert counts==[int(src['low'+str(i)]) for i in range(4)]
        assert any_low==int(src['low_slices'])
        assert sum(counts)==int(src['low_core_slices'])
        old=prior_mask(values,ties.get((stage,case),{}))
        older_segments,older_core,older_counts=statistics(old)
        assert older_segments==int(r['low_slices']) and older_core==int(r['low_core_slices']),(stage,case)
        assert any_low+multi<=sum(counts)<=any_low+3*multi
        if stage=='3':assert older_counts==[int(calibrated[case][f'low_core{i}_slices']) for i in range(4)]
        if stage=='2' and not swapped:
            for j,z in enumerate(values,1):
                row=detail[case,str(j)]
                assert z==sum((1<<i) for i in range(4) if float(row['ipc_ratio'+str(i)])<.9)
        if r.get('worst_slice') and any_low:
            assert w[int(r['worst_slice_core'])][int(r['worst_slice'])-1]==1
        group=('unseen' if int(r.get('seed_index',0)) else 'regression' if int(r.get('fps',75))>100
               else 'development' if stage in ('3','4A','4S') else 'swapped' if swapped else 'reference' if stage=='2' else 'replay')
        mode=r.get('mode',C1 if stage=='2' else 'replay')
        labels=dict(stage=stage,case=case,group=group,mode=mode,fps=int(r.get('fps',75)),
                    seed=int(r.get('seed_index',0)),phase=r['phase'],policy=r['policy'])
        stream_low=sum(counts[i] for i in stream)
        ipc=[float(r[f'cpu{i}_ratio']) for i in range(4)]
        min_core=ipc.index(min(ipc))
        eq(min(ipc),r['min_ipc'])
        result.append(dict(**labels,baseline=src['baseline_case'],segments=340,low_slices=any_low,low_core_slices=sum(counts),
                           simultaneous_low=multi,low_runs=n,max_streak=streak,max_one_core_streak=max(z[1] for z in core),
                           stream_low=stream_low,chase_low=sum(counts)-stream_low,min_ipc_core=min_core,
                           min_ipc_is_stream=int(min_core in stream),
                           worst_slice_core=r.get('worst_slice_core',''),
                           **{f'cpu{i}_low':counts[i] for i in range(4)},
                           **{f'cpu{i}_max_streak':core[i][1] for i in range(4)}))
        if mode not in (C1,C2):continue
        if stage=='2':
            seq=[steps[case,str(i)] for i in range(1,341)]
            flags=''.join(v['flag'] for v in seq)
            cores=''.join(v['cpu'] for v in seq)
            p=[int(v['period']) for v in seq]
        else:p,flags,cores=unpack(tapes[stage][case])
        u={j for j in range(340) if flags[j]=='U'}
        up={j for j in range(339) if p[j+1]>p[j]}
        assert up<=u and len(up)==int(r['applied_up'])
        low={j for j,v in enumerate(values) if v}
        dominant={j for j in range(340) if w[int(cores[j])][j]}
        assert dominant<=low
        both=len(u&low)
        cells=dict(high_and_low=both,high_only=len(u-low),low_only=len(low-u),neither=340-len(u|low))
        assert min(cells.values())>=0 and sum(cells.values())==340
        assert cells['high_and_low']+cells['low_only']==any_low
        matches.append(dict(**labels,segments=340,high_wait=len(u),any_low=len(low),**cells,
                            high_wait_on_low_core=len(u&dominant),high_only_other_low=len(u&(low-dominant)),
                            applied_up=len(up),up_with_any_low=len(up&low),up_by_low_core=len(up&dominant),
                            up_by_stream=sum(int(cores[j]) in stream for j in up)))
    assert len(result)==96 and len(matches)==48
    for group,size in PROFILE.items():
        for mode in MODES:
            subset=[r for r in result if r['group']==group and r['mode']==mode]
            assert len(subset)==size
            assert all(r['worst_slice_core']!='' for r in subset)
            cols=('segments','low_slices','low_core_slices','simultaneous_low','low_runs','stream_low','chase_low',
                  'min_ipc_is_stream','cpu0_low','cpu1_low','cpu2_low','cpu3_low')
            g={k:sum(r[k] for r in subset) for k in cols}
            assert g['cpu1_low']+g['cpu3_low']==g['stream_low']
            assert g['cpu0_low']+g['cpu2_low']==g['chase_low']
            assert g['stream_low']+g['chase_low']==g['low_core_slices']
            totals.append(dict(group=group,mode=mode,cases=size,**g,
                               max_streak=max(r['max_streak'] for r in subset),
                               max_one_core_streak=max(r['max_one_core_streak'] for r in subset),
                               worst_slice_is_stream=sum(int(r['worst_slice_core']) in (1,3) for r in subset)))
    compact=[]
    for key in sorted({(r['group'],r['mode']) for r in matches}):
        src=[r for r in matches if (r['group'],r['mode'])==key]
        tally={k:sum(r[k] for r in src) for k in matches[0] if k not in labels}
        assert tally['high_and_low']==tally['high_wait_on_low_core']+tally['high_only_other_low']
        assert tally['high_wait']>=tally['applied_up']>=tally['up_with_any_low']>=tally['up_by_low_core']
        compact.append(dict(group=key[0],mode=key[1],cases=len(src),**tally))
    hist=next(r for r in compact if r['group']=='reference')
    for col in ('high_wait','high_and_low','high_only','low_only','neither'):
        assert hist[col]==sum(int(r[col]) for r in read('dram_core_overlap.csv') if r['window']=='full34')
    write('dram_low_by_core.csv',result)
    write('dram_low_summary.csv',totals)
    write('dram_wait_ipc.csv',matches)
    write('dram_wait_summary.csv',compact)
    print('CPU low-event masks:',len(result),'windows. Wait vs performance compared across',len(matches),'feedback windows.')
    return totals,compact


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use without -O')
    count()
