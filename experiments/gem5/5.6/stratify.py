"""Predefined C/D strata, paired phase comparisons, physical activity and diagnostics."""
from pathlib import Path
from native_support import table,csv_rows
from collections import defaultdict,Counter
from statistics import median
from itertools import groupby
import csv,gzip,sys
from transfer56 import save
root=Path(__file__).resolve().parent
def aggregate(rows):
    d=dict(n=len(rows))
    for k in ['pass40','pass20','pass80','pass_unlimited','low_slices','npu0_tiles','npu1_tiles','gate_windows','pulses','isp_loss','display_loss','changes','npu0_requests','npu1_requests']:
        d[k]=sum(int(u[k]) for u in rows)
    d.update(worst_low=max(int(u['low_slices']) for u in rows),worst_ratio=min(float(u['min_ipc']) for u in rows),
             longest_low=max(int(u['longest_low_slices']) for u in rows),max_gap0=max(float(u['max_gap0_us']) for u in rows),
             max_gap1=max(float(u['max_gap1_us']) for u in rows),failed='|'.join(u['case'] for u in rows if u['pass40']=='0'))
    return d
def run(g):
    dst=root/'stages'/g
    allrows=csv_rows(dst/'summary.csv')
    mix=[r for r in allrows if r['role']!='U']
    groups=defaultdict(list)
    for t in mix:
        first=t['first1_us']
        mark='H' if t['layout'] in ('B1024_000','B000_1024') else 'inner'
        strata={'seed':t['seed'],'hz':t['hz'],'layout':t['layout']}
        if g=='D':strata.update(first=first,hz_first=t['hz']+'-'+first,seq_first=t['layout']+'-'+first)
        else:strata.update(hot=mark,hz_hot=t['hz']+'-'+mark)
        for k,v in strata.items():groups[k,v,t['role']].append(t)
    report=[dict(axis=k,value=v,role=role,**aggregate(group)) for (k,v,role),group in sorted(groups.items())]
    table(dst/'strata.csv',report)
    keys='axis value role n pass40 low_slices worst_low longest_low gate_windows changes pulses npu0_requests npu1_requests npu0_tiles npu1_tiles'
    save(g+'_strata',[r for r in report if r['axis'] in ('hz','hz_hot' if g=='C' else 'hz_first')],keys)
    urows=[r for r in allrows if r['role']=='U']
    baseline=[];ums={}
    with gzip.open(dst/'timeline.csv.gz','rt') as src:
        for key,group in groupby(csv.DictReader(src),lambda r:r['case']):
            if key.endswith('-U'):
                ums[key]=[tuple(r[f'cpu{i}_{m}'] for i in range(4) for m in ['inst','cycles','targets','target_ticks']) for r in group]
    for u in urows:
        ref=next(row for row in urows if row['seed']==u['seed'] and row['layout']==u['layout'] and row['first1_us']==u['first1_us'] and row['hz']=='75')
        ds=[sum(a!=b for a,b in zip(x,y)) for x,y in zip(ums[u['case']],ums[ref['case']],strict=True)]
        assert len(ds)==400 and not sum(ds),(u['case'],ref['case'],sum(ds))
        baseline.append(dict(case=u['case'],base75=ref['case'],windows=len(ds),fields=16,mismatch=sum(ds)))
    table(dst/'negative.csv',baseline)
    if g=='D':
        phase=[]
        for r in allrows:
            if r['first1_us']=='50':
                twin=next(x for x in allrows if (x['first1_us'],x['seed'],x['hz'],x['layout'],x['role'])==('180',r['seed'],r['hz'],r['layout'],r['role']))
                phase.append(dict(normal=r['case'],offset=twin['case'],role=r['role'],normal_pass=r['pass40'],offset_pass=twin['pass40'],
                    **{k+'_delta':int(twin[k])-int(r[k]) for k in ['low_slices','longest_low_slices','hot_low','gate_windows','pulses','tiles','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests']}))
        assert len(phase)==56
        table(dst/'phase_pairs.csv',phase)
        transitions=csv_rows(dst/'transitions.csv')
        flips=csv_rows(dst/'changes.csv')
        matrix=[]
        for r in mix:
            if r['role'] not in ('P40','PS40','Once40'):continue
            evs=[t for t in transitions if t['case']==r['case']]
            assert len(evs)==2
            wrong=sum(int(t['wrong_changes']) for t in evs)
            flips0=[x for x in flips if x['case']==r['case'] and int(x['decision_ps'])<int(evs[0]['t0_ps'])]
            want=int(r['layout']=='M-H0-B')
            wrong+=sum(int(x['gate'])!=want for x in flips0)
            matrix.append(dict(case=r['case'],role=r['role'],changes=r['changes'],wrong_flips=wrong,disagree_windows=r['wrong_windows'],
                initial_transitions=len(flips0),outcomes='|'.join(e['gate_status'] for e in evs),
                phase1_low= int(r['low_slices'])-sum(int(e['phase_low']) for e in evs),phase2_low=evs[0]['phase_low'],phase3_low=evs[1]['phase_low'],
                early_recovery=sum(int(t['early_recovery'] or 0) for t in evs)))
        table(dst/'switch_behavior.csv',matrix)
    print(g,'PASS independent 75/90 U',len(baseline)//2,'pairs')
if __name__=='__main__':
    for letter in sys.argv[1]:run(letter)
