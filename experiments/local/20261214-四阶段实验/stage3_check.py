"""Confirm paired initial state and identify the first changed decision before divergence."""
from itertools import product
from auditlib import keyed,read,write,check_run,eq,tiles,passed,gap,compare,check_transport
from feedback_check import unpack,audit
from reference_check import slots_by_slice
from stage1_check import R,G,PHASES

C1,C2,FIX='confirm1','confirm2','fixed24'
MODES=(C1,C2,FIX)


def same_measure(a,b,tol=1e-8):
    cols=['slots','grants','min_ipc','max_gap0_us','max_gap1_us','npu0_tiles','npu1_tiles','isp_loss','display_loss','passes']
    assert set(cols)<=a.keys()&b.keys()
    for k in cols+['worst_slice_ipc','low_slices','low_core_slices',*(f"cpu{i}_ratio" for i in range(4)),
                   'guard_overrides','pre_slots','pre_npu0','pre_npu1','pre_isp_loss','pre_display_loss']:
        if k in a and k in b:eq(a[k],b[k],tol=tol)


def fixed(t,r,n=340):
    periods,signals,cores=unpack(t,n)
    assert set(periods)=={24}
    assert all(int(r.get(k,"0"))==0 for k in ('applied_up','applied_down'))
    slots=slots_by_slice(periods)
    assert int(r["slots"])==sum(slots)
    if 'pre_slots' in r:assert int(r['pre_slots'])==sum(slots[:n//2])
    return [dict(case=r["case"],slice=i+1,period=24,slots=slots[i],flag=signals[i],cpu=cores[i],
                 request=24,applied_delta=0 if i<n-1 else '') for i in range(n)]


def analyze():
    idx=('phase','policy','mode')
    runs=keyed('s3_results.csv',idx)
    tracks=keyed('s3_tracks.csv',idx)
    old=keyed('s1_results.csv',('phase','track','policy'))
    prior=keyed('reference/phase_feedback.csv')
    balance=keyed('s3_conservation.csv')
    packet=keyed('s3_conservation_details.csv')
    receipts=read('s3_attempts.csv')
    baseline=keyed('s3_reference.csv')
    expected=keyed('s3_difference.csv',('phase','policy','reference_mode','comparison_mode'))
    assert len(receipts)==20 and len(baseline)==4
    assert len({t['case'] for t in receipts if t['accepted']=='1'})==12
    for rr in receipts:
        if rr['accepted']=='1':assert rr['status']=='exit_code=0'
        else:assert rr['attempt']=='attempt-01' and 'check_run' in rr['reason'] and rr['mode']!=FIX
    for a in baseline.values():
        assert int(a['stats_dumps'])==int(a['intervals'])==340 and a['exit_code']=='0'
        assert all(a[k]=='1' for k in a if k.endswith('_match'))
    outcomes=keyed('s3_outcomes.csv')
    assert len(balance)==len(outcomes)==12
    assert set(runs)==set(tracks)==set(product(PHASES,(R,G),MODES))
    changes=[]
    pairs=[]
    inputs=[]
    totals=[]
    accounted=[]
    for (ph,pol,m),r in runs.items():
        t=tracks[ph,pol,m]
        assert r["case"]==t["case"]
        check_run(r)
        a=balance[r['case']]
        accounted.append(check_transport(r,a,2754,2754))
        detail=packet[r['case']]
        for col in set(a)&set(detail):
            assert a[col]==detail[col]
        for obj in ('isp','display','npu0','npu1'):
            part={col.split('_',1)[1]:int(v) for col,v in detail.items() if col.startswith(obj+'_')}
            assert all(part['retain_'+edge] in (0,1) and 0<=part['inflight_'+edge]<=8 for edge in ('start','end'))
            held=part['retain_end']-part['retain_start']
            assert held==part['rejected']-part['retries']==part['requests']-part['accepted']
            assert part['inflight_end']-part['inflight_start']==part['accepted']-part['returned']
            if obj.startswith('npu'):
                assert part['tiles']==int(r[obj+'_tiles'])
                assert part['input_credit_delta']+part['output_credit_delta']==part['unfinished_credit_delta']
                assert part['output_credits_end']-part['output_credits_start']==part['output_credit_delta']
        v=outcomes[r['case']]
        assert int(v['passes'])==int(r['passes']) and bool(v['reason'])==bool(not passed(r))
        assert int(r['low_core_slices'])==sum(int(v[f'low_core{i}_slices']) for i in range(4))
        assert int(v["slowest_core"])==min(range(4),key=lambda i:float(r[f"cpu{i}_ratio"]))
        eq(r['worst_slice_ipc'],v['worst_slice_ipc'])
        assert int(a['final_period'])==unpack(t)[0][-1] and a['final_signal']==unpack(t)[1][-1]
        if m==C1:
            same_measure(old[ph,pol,pol],r)
            assert unpack(t)==unpack(prior[f"f75-c256-{ph}-{pol}"])
        if m==FIX:
            inputs.extend(fixed(t,r))
        else:
            result,items=audit(t,r,confirm=1 if m==C1 else 2)
            assert int(a['final_decision_without_next_slice'])==result['last_requested_period']
            if 'filtered_up' in r:assert int(r['filtered_up'])==result['held_up']
            if 'upper_clamped' in r:assert int(r['upper_clamped'])==result['at_cap_up']
            totals.append(dict(phase=ph,policy=pol,mode=m,**result))
            inputs.extend(items)
    from precision import overlay
    overlay('3',runs.values())
    for ph,pol in product(PHASES,(R,G)):
        for left,right in [(C1,C2),(C1,FIX),(FIX,C2)]:
            u,v=runs[ph,pol,left],runs[ph,pol,right]
            lp,lf,lc=unpack(tracks[ph,pol,left])
            rp,rf,rc=unpack(tracks[ph,pol,right])
            first=next((j for j in range(340) if lp[j]!=rp[j]),340)
            assert lf[:first]==rf[:first] and lc[:first]==rc[:first]
            if first<340:
                assert first>0
                info=expected[ph,pol,left,right]
                assert first==int(info['first_decision_slice'])==int(info['first_effective_slice'])-1
                assert first==int(info['equal_prefix_slices'])
                changes.append(dict(phase=ph,policy=pol,before=left,after=right,decision_slice=first,
                                    feedback=lf[first-1],core=lc[first-1],initial_period=lp[first-1],
                                    old_next=lp[first],new_next=rp[first]))
            pairs.append(dict(phase=ph,policy=pol,before=left,after=right,**compare(u,v),
                              min_ipc_pp=100*(float(v["min_ipc"])-float(u["min_ipc"])),
                              low_slice_delta=int(v['low_slices'])-int(u['low_slices'])))
    assert len(inputs)==4080
    for m in read("s3_modes.csv"):
        group=[r for r in runs.values() if r["mode"]==m["mode"]]
        eq(m["lowest_IPC"],min(float(r["min_ipc"]) for r in group))
        eq(m["worst_slice"],min(float(r["worst_slice_ipc"]) for r in group))
        assert int(m["passes"])==sum(passed(r) for r in group)
        assert int(m["filtered"])==sum(int(r["filtered_up"]) for r in group)
        assert int(m["up_signals"])==sum(tracks[r["phase"],r["policy"],r["mode"]]["feedback"].count('U') for r in group)
    write("s3_feedback_counts.csv",totals)
    write("s3_steps.csv",inputs)
    write("s3_pairs.csv",pairs)
    write("s3_accounting.csv",accounted)
    write("s3_first_change.csv",changes)
    for m in MODES:
        s=[r for (ph,pol,mode),r in runs.items() if mode==m]
        print(m,'meets criteria',sum(map(passed,s)),'of',len(s),'minimum IPC',round(min(float(r['min_ipc']) for r in s),5),
              'low slices',sum(int(r['low_slices']) for r in s))
    return runs

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    analyze()
