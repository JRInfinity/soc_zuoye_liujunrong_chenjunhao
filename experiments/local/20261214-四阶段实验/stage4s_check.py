"""Separate static-rate ablation, including the fixed24 development reuses."""
from itertools import product
from auditlib import read,write,keyed,check_run,check_transport,compare,passed,tiles,gap,eq
from reference_check import slots_by_slice
from stage1_check import R,G,PHASES
from stage3_check import C1,C2,FIX
from stage4a_check import pair
from holdout_design import deadlines,phase_ticks,generate

MEDIUM='fixed36'


def signature(r):
    return (int(r['fps']),int(r['cycles']),r['phase'],int(r['seed_index']),r['policy'])


def ablation():
    returned=keyed('s4s_results.csv')
    proof=keyed('s4s_conservation.csv')
    assert len(returned)==36 and returned.keys()==proof.keys()
    base=keyed('s3_results.csv')
    validation=keyed('s4a_results.csv')
    from precision import overlay
    for src,q in [('3',base),('4A',validation),('4S',returned)]:
        overlay(src,q.values())
    data={}
    for r in base.values():
        data[(75,256,r['phase'],0,r['policy']),r['mode']]=r
    for r in validation.values():
        data[signature(r),r['mode']]=r
    ref_slots=sum(int(r['slots']) for r in base.values() if r['mode']==C2)
    assert ref_slots==3927737 and round((136_000_000/ref_slots)/4)*4==36
    predicted={p:slots_by_slice([p]*340) for p in (24,36)}
    for p,total in ((24,1416667),(36,944445)):
        assert sum(predicted[p])==total
        assert total==34_050_000//p-50_000//p
        assert all(sum(predicted[p][:j])==(50_000+100_000*j)//p-50_000//p for j in range(1,341))
    write("s4s_schedule.csv",[dict(spacing_ns=p,slice=i+1,slots=n,first_roi_slot_ps=1000*(p-50000%p))
                            for p,items in predicted.items() for i,n in enumerate(items)])
    accounted=[]
    for name,r in returned.items():
        check_run(r)
        group=signature(r)
        hz,cycles,ph,seed,pol=group
        assert (group,r['mode']) not in data and r['mode'] in (FIX,MEDIUM)
        data[group,r['mode']]=r
        q=proof[name]
        spacing=24 if r['mode']==FIX else 36
        assert int(r['fixed_period'])==int(r['peak_period'])==int(r['min_period'])==int(q['fixed_period_cycles'])==spacing
        assert int(r['first_slot_offset_ps'])==int(q['first_slot_offset_ps'])==1000*(spacing-50000%spacing)
        assert all(int(r[k])==0 for k in ('applied_up','applied_down','filtered_up','entered_upper','entered_lower'))
        assert q['opportunities_match']==q['tile_boundary_match']==q['retry_and_inflight_match']=='1'
        assert sum(predicted[spacing])==int(r['slots'])
        if r.get('pre_slots'):assert sum(predicted[spacing][:170])==int(r['pre_slots'])
        if r.get('isp_delay_ps'):assert int(r['isp_delay_ps'])==phase_ticks(hz,ph)
        accounted.append(check_transport(r,q,deadlines(hz,ph,'isp'),deadlines(hz,ph,'display')))
    design={(75,256,ph,0,p) for ph,p in product(PHASES,(R,G))}|{signature(r) for r in generate()}
    assert set(data)==set(product(design,(C1,C2,FIX,MEDIUM)))
    assert len(data)==80
    effects=[]
    details=[]
    for cond in sorted(design):
        hz,c,phase,s,pol=cond
        g="unseen" if s else "regression" if hz>100 else "development"
        tags=dict(group=g,fps=hz,cycles=c,phase=phase,seed_index=s,policy=pol)
        for mode in (C1,C2,FIX,MEDIUM):
            a=data[cond,mode]
            if mode in (FIX,MEDIUM):assert int(a['slots'])==sum(predicted[24 if mode==FIX else 36])
            if mode in (C1,C2):assert int(a['slots'])<=34_000_000//8+1
            details.append(dict(**tags,mode=mode,case=a['case'],slots=a['slots'],npu0=a['npu0_tiles'],npu1=a['npu1_tiles'],
                                tiles=tiles(a),max_gap_us=gap(a),min_ipc=a['min_ipc'],worst_slice=a['worst_slice_ipc'],
                                low_slices=a['low_slices'],isp_loss=a['isp_loss'],display_loss=a['display_loss'],passes=int(passed(a))))
        for m in (C1,FIX,MEDIUM):
            a,b=data[cond,m],data[cond,C2]
            effects.append(dict(**tags,left_mode=m,right_mode=C2,
                                **pair(a,b),left_slots=a['slots'],right_slots=b['slots'],
                                slot_change_pct=round(100*(int(b['slots'])/int(a['slots'])-1),6),
                                left_per_1000_slots=round(1000*tiles(a)/int(a['slots']),6),
                                right_per_1000_slots=round(1000*tiles(b)/int(b['slots']),6)))
    groups=keyed('s4s_group_PC.csv',('scope','mode'))
    comp=keyed('s4s_contrasts_PC.csv',('scope','comparison_mode'))
    assert len(groups)==12 and len(comp)==6
    for (scope,m),metric in groups.items():
        bucket='unseen' if scope=='holdout' else scope
        if bucket=='development':sample=[r for (k,mode),r in data.items() if k[3]==0 and k[0]==75 and mode==m]
        elif bucket=='unseen':sample=[r for (k,mode),r in data.items() if k[3] and mode==m]
        else:sample=[r for (k,mode),r in data.items() if k[0]>100 and mode==m]
        assert len(sample)==int(metric['cases']) and sum(map(passed,sample))==int(metric['joint_pass'])
        assert int(metric['tiles_sum'])==sum(map(tiles,sample))
        for k in ('slots','grants','low_slices','isp_loss','display_loss'):
            assert int(metric[k+'_sum'])==sum(int(v.get('old_'+k,v[k])) for v in sample)
        for col in ('min_ipc','worst_slice_ipc'):eq(metric[col+'_min'],min(float(r[col]) for r in sample))
        for i in range(2):eq(metric[f'max_gap{i}_us'],max(float(r[f'max_gap{i}_us']) for r in sample))
        if m not in (FIX,MEDIUM):continue
        q=comp[scope,m]
        assert q['reference_mode']==C2
        # The desktop report uses C2 as the reference. The local table has C2 on the right.
        x=[r for r in effects if r['group']==bucket and r['left_mode']==m]
        assert len(x)==len(sample)==int(q['paired_cases'])
        assert -sum(r['slot_delta'] for r in x)==int(q['slots_delta_total'])
        assert all((r['left_pass'] and r['right_pass']) for r in x)
        gain=[100*(r['left_tiles']/r['right_tiles']-1) for r in x]
        eq(q['throughput_pct_min_if_both_pass'],min(gain))
        eq(q['throughput_pct_max_if_both_pass'],max(gain))
    charge={row['case']:row for row in read("s3_accounting.csv")+read("s4a_accounting.csv")+accounted}
    assert len(charge)==80
    receipts=[]
    for e in effects:
        a,b=charge[e['left']],charge[e['right']]
        q={k:int(b[k])-int(a[k]) for k in ('slots','idle','video_requests','unfinished_delta','completed_requests')}
        assert q['slots']==q['idle']+q['video_requests']+q['unfinished_delta']+q['completed_requests']
        assert 20*e['tile_delta']==q['completed_requests']
        receipts.append(dict(left=e['left'],right=e['right'],left_mode=e['left_mode'],group=e['group'],
                             **{'delta_'+k:v for k,v in q.items()},delta_tiles=e['tile_delta'],
                             same_direction=int(q['slots']*e['tile_delta']>0)))
    write('s4s_delta_ledger.csv',receipts)
    write("s4s_accounting.csv",accounted)
    write("s4s_all_modes.csv",details)
    write("s4s_pairs.csv",effects)
    for m in (C1,C2,FIX,MEDIUM):
        q=[r for r in details if r['mode']==m]
        print(m,len(q),"passed",sum(r['passes'] for r in q),"low slices",sum(int(r['low_slices']) for r in q))
    return data

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    ablation()
