"""Independent per-core IPC on the CPU-only and four original recordings.

Ratios use within-slice integer deltas on the same core, not the full-run IPC
as a proxy for progress of a particular slice. Host time is never used.
"""
from collections import Counter
from itertools import product,groupby
from auditlib import keyed,write,eq,read
from stage1_check import R,G,PHASES

CORES=range(4)


def samples():
    orig=keyed('dram_ipc.csv',('case','cpu'))
    src={(name,core.removeprefix('cpu')):r for (name,core),r in orig.items()}
    assert len(src)==len(orig)
    runs={r['case']:r for r in read('s2_results.csv') if r['layout']=='original'}
    basis=keyed('s2_baselines.csv',('layout','cpu'))
    prior=keyed('s4b_ipc_parts.csv',('case','window'))
    schedules=keyed('s2_timeline.csv',('phase','policy','slice'))
    assert len(src)==20 and len(runs)==4
    lab={case for case,cpu in src}
    only,=lab-set(runs)
    assert set(src)==set(product(lab,map(str,CORES)))
    vectors={}
    proof=[]
    for (name,cpu),r in src.items():
        i=int(cpu)
        instr=list(map(int,r['inst'].split('|')))
        clk=list(map(int,r['cycles'].split('|')))
        if len(clk)==1:clk=clk*340
        assert len(instr)==len(clk)==340 and min(instr)>0 and min(clk)>0
        vectors[name,i]=instr,clk
        inst_tot=sum(instr)
        cyc_tot=sum(clk)
        if name==only:
            reference='cpu-only'
            eq(inst_tot/cyc_tot,basis['original',cpu]['ipc_34ms'])
        else:
            m=runs[name]
            reference=f"confirm1-{m['phase']}-{m['policy']}"
        original=prior[reference,'first34']
        assert (inst_tot,cyc_tot)==tuple(int(original[f'cpu{i}_{field}']) for field in ('inst','cycles'))
        proof.append(dict(case=name,cpu=i,match_4b=reference,total_instructions=inst_tot,total_cycles=cyc_tot,ipc=inst_tot/cyc_tot))
    aligned=[]
    measures=[]
    for name,r in runs.items():
        per=[]
        low_core=[]
        for i in CORES:
            ins,clk=vectors[name,i]
            ref,ref_clk=vectors[only,i]
            assert clk==ref_clk
            ipc=[(a/c)/(b/d) for a,b,c,d in zip(ins,ref,clk,ref_clk,strict=True)]
            eq((sum(ins)/sum(clk))/(sum(ref)/sum(ref_clk)),r[f'cpu{i}_ratio'])
            low=[10*a<9*b for a,b in zip(ins,ref,strict=True)]
            assert low==[v<.9 for v in ipc]
            low_core.append(low)
            per.append(ipc)
        assert min(min(z) for z in per)>0
        eq(min(min(z) for z in per),r['worst_slice_ipc'])
        assert sum(map(sum,low_core))==int(r['low_core_slices'])
        selected=[]
        for j in range(340):
            h=schedules[r['phase'],r['policy'],str(j+1)]
            worst=min(per[i][j] for i in CORES)
            slow=[i for i in CORES if per[i][j]==worst]
            c=int(h['max_core'])
            low=sum(v[j] for v in low_core)
            assert (low>0)==(worst<.9)
            event=dict(case=name,phase=r['phase'],policy=r['policy'],slice=j+1,end_us=100*(j+1),
                       period=h['period'],wait_core=c,flag=h['flag'],action=h['action'],
                       **{f'wait{i}':int(h[f'wait{i}'])/1_000_000 for i in CORES},
                       **{f'ipc_ratio{i}':per[i][j] for i in CORES},
                       min_ratio=worst,slowest_cores='|'.join(map(str,slow)),
                       min_core_tied=int(len(slow)>1),max_wait_core_among_slowest=int(c in slow),
                       low_cores=low,low_segment=int(low>0),high_wait=int(h['flag']=='U'))
            selected.append(event)
            aligned.append(event)
        assert sum(x['low_segment'] for x in selected)==int(r['low_slices'])
        for label,s,e in (('first17',0,170),('last17',170,340),('full34',0,340)):
            z=selected[s:e]
            both=sum(x['high_wait']*x['low_segment'] for x in z)
            high=sum(x['high_wait'] for x in z)
            below=sum(x['low_segment'] for x in z)
            overlap=sum(x['max_wait_core_among_slowest'] for x in z)
            streaks=[len(list(stack)) for on,stack in groupby(z,lambda x:x['low_segment']) if on]
            assert both<=min(high,below) and sum(streaks)==below
            measures.append(dict(case=name,window=label,slices=e-s,high_wait=high,low_any_cpu=below,
                                 high_and_low=both,high_only=high-both,low_only=below-both,neither=len(z)-high-below+both,
                                 max_wait_core_also_min_ipc=overlap,slow_ties=sum(x['min_core_tied'] for x in z),
                                 high_wait_core_below_90=sum(x['high_wait']*(x['ipc_ratio'+str(x['wait_core'])]<.9) for x in z),
                                 longest_low_streak=max(streaks,default=0),low_events=len(streaks),
                                 **{f'cpu{i}_low':sum(low_core[i][s:e]) for i in CORES}))
    assert len(aligned)==1360
    write('dram_ipc_totals.csv',proof)
    write('dram_core_100us.csv',aligned)
    write('dram_core_overlap.csv',measures)
    print('CPU-only and four CPU+DMA recordings: 6800 core windows, aligned, IPC and low-slice counts verified')
    return aligned,measures


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    samples()
