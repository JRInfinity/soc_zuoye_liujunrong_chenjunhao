"""Bounded, matched comparisons. Queue time per read is a ratio of sums.

A single run and the matching CPU-only data can appear in several comparisons.
None of the grouped contrasts are statistical replications or population means.
"""
from auditlib import read,write,keyed,eq
from dram_check import metrics
from tradeoffs import PROFILE,MODES
from itertools import product
from statistics import median


def group():
    raw=keyed('dram_results.csv',('stage','case'))
    measures=keyed('dram_by_case.csv',('stage','case'))
    low=keyed('dram_low_by_core.csv',('stage','case'))
    pairs=read('dram_contrasts.csv')
    stats=keyed('dram_low_summary.csv',('group','mode'))
    assert len(pairs)==68 and len(low)==96
    grouped=[]
    relative=[]
    for key,r in low.items():
        other=('base',r['baseline'])
        a,b=measures[other],measures[key]
        rec=dict(stage=key[0],case=key[1],group=r['group'],mode=r['mode'],baseline=other[1])
        for field in ('read_GBps','write_GBps','sum_GBps','read_hit','write_hit','read_ns','queue_ns'):
            x,y=a[field],b[field]
            rec['base_'+field]=x
            rec['mixed_'+field]=y
            rec['difference_'+field]=float(y)-float(x) if x and y else ''
        relative.append(rec)
    for scope,m in product(PROFILE,MODES):
        keys=[k for k,v in low.items() if v['group']==scope and v['mode']==m]
        assert len(keys)==PROFILE[scope]
        baselines=[('base',low[k]['baseline']) for k in keys]
        a=stats[scope,m]
        for label,ids in (('mixed',keys),('matched_base',baselines)):
            fields='read_bytes write_bytes rd_hits wr_hits rd_bursts wr_bursts rd_queue_ticks rd_den rd_latency_ticks rd_retry wr_retry'.split()
            amounts={field:sum(int(raw[k][field]) for k in ids) for field in fields if all(raw[k].get(field) not in (None,'','NA','N/A') for k in ids)}
            z=metrics(amounts,34*len(ids))
            eq(z['sum_GBps'],sum(float(measures[k]['sum_GBps']) for k in ids)/len(ids))
            if z['queue_ns']!='':
                eq(z['queue_ns'],sum(float(measures[k]['queue_ns'])*int(raw[k]['rd_den']) for k in ids)/amounts['rd_den'])
            grouped.append(dict(group=scope,mode=m,source=label,n=len(ids),unique_records=len(set(ids)),
                                **z,rd_den=amounts.get('rd_den',''),rd_queue_ticks=amounts.get('rd_queue_ticks',''),
                                low_slices=a['low_slices'] if label=='mixed' else '',
                                max_streak=a['max_streak'] if label=='mixed' else '',
                                min_cpu_ratio=min(float(measures[k]['worst_ipc']) for k in keys) if label=='mixed' else '',
                                tile_rate=sum(int(measures[k]['npu_tiles']) for k in keys)/(34*len(ids)) if label=='mixed' else ''))
    groups={}
    changes=[]
    for p in pairs:
        r=low[p['right_stage'],p['right']]
        scope=r['group'] if p['kind'].startswith('C2_') else 'control'
        key=scope,p['kind']
        groups.setdefault(key,[]).append(p)
    assert len(groups)==11
    for (scope,kind),rows in groups.items():
        assert len(rows)==PROFILE.get(scope,4)
        for field in ('sum_GBps','queue_ns','read_ns','read_hit','write_hit','read_retry','write_retry','slots','npu_tiles','worst_ipc','low_slices'):
            values=[float(r['delta_'+field]) for r in rows if r['delta_'+field]!='']
            if not values: continue
            assert len(values)==len(rows)
            changes.append(dict(group=scope,kind=kind,field=field,n=len(values),
                            both_pass=sum(int(r['both_pass']) for r in rows),
                            min_delta=min(values),median_delta=median(values),max_delta=max(values),
                            positive=sum(x>0 for x in values),negative=sum(x<0 for x in values),equal=values.count(0.0)))
    write('dram_relative_to_cpu.csv',relative)
    write('dram_group_rates.csv',grouped)
    write('dram_contrast_ranges.csv',changes)
    print('DRAM grouped rates:',len(grouped),'weighted rows. Matched contrasts:',len(pairs),'across',len(groups),'subgroups.')
    return grouped,changes


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use without -O')
    group()
