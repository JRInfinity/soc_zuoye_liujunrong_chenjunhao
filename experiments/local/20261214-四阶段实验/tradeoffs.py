"""Use only matched configurations. Frontiers are descriptive diagnostics and never new pass filters."""
from collections import defaultdict,Counter
from auditlib import read,write,eq
from stage3_check import C1,C2,FIX
from stage4s_check import MEDIUM

MODES=(C1,C2,FIX,MEDIUM)
NPU=('tiles','max_gap_us')
ALL=(*NPU,'min_ipc','low_slices')
DIRECTION={'tiles':1,'max_gap_us':-1,'min_ipc':1,'low_slices':-1}
GROUPS=('development','unseen','regression')
PROFILE={'development':4,'unseen':12,'regression':4}


def dominates(a,b,metrics):
    """After the hard filter, all values no worse and at least one is better."""
    if not int(a['passes']) or not int(b['passes']):return False
    margins=[(float(a[k])-float(b[k]))*DIRECTION[k] for k in metrics]
    return min(margins)>=0 and max(margins)>0


def count():
    records=read('s4s_all_modes.csv')
    buckets=defaultdict(dict)
    keys=('group','fps','cycles','phase','seed_index','policy')
    for r in records:
        k=tuple(r[col] for col in keys)
        assert r['mode'] not in buckets[k]
        buckets[k][r['mode']]=r
        val=float(r['min_ipc'])>=.9 and int(r['isp_loss'])==int(r['display_loss'])==0
        assert val==bool(int(r["passes"]))
    assert Counter(k[0] for k in buckets)==PROFILE
    data=[]
    for k,by_mode in sorted(buckets.items()):
        assert set(by_mode)==set(MODES)
        for m in MODES:
            t=by_mode[m]
            row={col:t[col] for col in (*keys,'mode','case','passes','tiles','max_gap_us','min_ipc','low_slices')}
            for label,fields in [('npu',NPU),('with_cpu',ALL)]:
                ahead=[s for s in MODES if dominates(by_mode[s],t,fields)]
                row[label+'_dominated_by']='|'.join(ahead)
                row[label+'_nondominated']=int(not ahead) if int(t['passes']) else ''
            if row['npu_nondominated']==1:assert row['with_cpu_nondominated']==1
            row['most_tiles_among_passing']=int(not any(int(u['passes']) and int(u['tiles'])>int(t['tiles'])
                                                         for u in by_mode.values())) if int(t['passes']) else ''
            data.append(row)
    totals=[]
    for g in GROUPS:
        for m in MODES:
            sub=[r for r in data if r['group']==g and r['mode']==m]
            a=[r for r in sub if int(r['passes'])]
            total=dict(group=g,mode=m,n=len(sub),passes=len(a),
                       min_ipc_all=min(float(r['min_ipc']) for r in sub),
                       total_low_slices_all=sum(int(r['low_slices']) for r in sub),
                       total_slices_all=340*len(sub))
            for col in ('npu_nondominated','with_cpu_nondominated','most_tiles_among_passing'):
                total[col]=sum(r[col] for r in a)
            totals.append(total)
    pairs=[]
    effects=read('s4s_pairs.csv')
    assert len(effects)==60
    for g in GROUPS:
        for m in (C1,FIX,MEDIUM):
            st=[r for r in effects if r['group']==g and r['left_mode']==m]
            assert len(st)==PROFILE[g]
            ok=[r for r in st if int(r['left_pass']) and int(r['right_pass'])]
            for r in st:
                both=int(r['left_pass']) and int(r['right_pass'])
                assert (r['speedup_pct']!='')==bool(both)
                assert (r['gap_change_pct']!='')==bool(both)
            rec=dict(group=g,baseline=m,candidate=C2,n=len(st),both_pass=len(ok),
                     left_pass=sum(int(r['left_pass']) for r in st),right_pass=sum(int(r['right_pass']) for r in st),
                     more_tiles=sum(int(r['tile_delta'])>0 for r in ok),
                     shorter_gap=sum(float(r['right_gap_us'])<float(r['left_gap_us']) for r in ok),
                     npu_strict_both=sum(int(r['tile_delta'])>0 and float(r['right_gap_us'])<float(r['left_gap_us']) for r in ok),
                     fewer_low_slices=sum(int(r['low_delta'])<0 for r in ok),
                     equal_low_slices=sum(int(r['low_delta'])==0 for r in ok),
                     improved_min_cpu=sum(float(r['min_ipc_change_pp'])>0 for r in ok))
            for col in ('speedup_pct','gap_change_pct','min_ipc_change_pp','low_delta'):
                stats=[float(r[col]) for r in ok]
                rec['min_'+col]=min(stats) if stats else ""
                rec['max_'+col]=max(stats) if stats else ""
            pairs.append(rec)
    write('s4s_frontier.csv',data)
    write('s4s_mode_counts.csv',totals)
    write('s4s_pair_counts.csv',pairs)
    print('Static rates + feedback: 20 matched conditions, 60 contrasts, 2 descriptive Pareto sets')
    return data,totals,pairs


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    count()
