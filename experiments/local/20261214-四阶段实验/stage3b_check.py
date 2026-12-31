"""Check matching and delivery under a fixed inventory of per-interval issue opportunities."""
from collections import Counter,defaultdict
from auditlib import keyed,write,read,tiles,gap,passed,check_run,check_transport,eq
from datetime import datetime
from stage3_check import same_measure
from stage4a_check import pair
from equal_budget import design,graph,digest_list,fingerprint
from holdout_design import deadlines,phase_ticks
from reference_check import slots_by_slice

EXPECTED='40133fb3918eca7a558214785dda330990cbd17cbd3d1af9ddd8c9903e1f6d48'


def analyze():
    ref,inp=design()
    assert fingerprint(ref)==EXPECTED
    receipt,=read('s3b_frozen_hash.csv')
    assert receipt['sha256']==EXPECTED and receipt['executed_cases']=='49' and receipt['strict_reused']=='11'
    assert receipt['figure_source']=='hold-f90-c256-s3-guard1024-confirm2' and receipt['figure_strict_changed_slices']=='174'
    plan={(r['source_case'],r['control']):r for r in ref}
    sequence={(r['source_case'],r['control']):r for r in inp}
    old={**keyed('s3_results.csv'),**keyed('s4a_results.csv')}
    d=keyed('s3b_results.csv',('source_case','control'))
    auth=keyed('s3b_schedule.csv')
    checks=keyed('s3b_conservation.csv')
    diagonal=keyed('s3b_self.csv')
    assert len(diagonal)==20
    assert set(d)=={p for p,q in plan.items() if q['run']} and len(auth)==len(d)==len(checks)==49
    assert checks.keys()==auth.keys()=={r['case'] for r in d.values()}
    balance={}
    comparisons=[]
    totals=[]
    diag_index={r.get("source_case",r["case"]):r for r in diagonal.values()}
    assert len(diag_index)==20
    measured=[]
    for k,r in d.items():
        check_run(r)
        source,ctl=k
        src=old[source]
        assert src['mode']=='confirm2'
        case=r['case']
        q=plan[k]
        sent=auth[case]
        assert sent['source_case']==source and sent['control']==ctl
        for field in ('fps','phase','policy','cycles','seed_index'):assert r[field]==sent[field]
        assert int(sent['per_slice_events_checked'])==340 and int(sent['first_slot_offset_ns'])==16
        assert sent['first_slot_basis']=='event recurrence and measured slice totals'
        elapsed=(datetime.fromisoformat(sent['ended'])-datetime.fromisoformat(sent['started'])).total_seconds()
        assert elapsed==int(sent['wall_seconds']) and elapsed>0
        assert all(sent[field]=='1' for field in ('same_joint_histogram','first_last_fixed','exact_total','feedback_off','cfg_and_start_exact'))
        if ctl!='shuffle':assert sent['same_adjacent_period_histogram']=='1'
        for field in ('total_slots','final_due_ns','periods_changed','permuted_sha256'):
            assert str(q[field])==sent[field],(case,field,q[field],sent[field])
        assert int(r['slots'])==q['total_slots']==int(src['slots'])
        assert r['phase']==src['phase'] and r['policy']==src['policy']
        for col,standard in (('fps','75'),('seed_index','0'),('cycles','256')):
            assert r[col]==src.get(col,standard)
        if ctl=='self':
            same_measure(r,src)
            receipt=diag_index[source]
            assert case==receipt['case'] and receipt['exit_code']=='0'
            assert all(receipt[flag]=='1' for flag in ('periods_exact','source_feedback_reconstructed','config_exact','npu_endpoints_exact',
                       'media_endpoints_and_delivery_exact','loss_log_exact','all_equal','archived_summary_exact'))
            for name,expected in [('matched_slices',340),('core_fields',61),('total_fields',63),('matched_stat_values',340*63)]:
                assert int(receipt[name])==expected
        t=sequence[k]
        p=list(map(int,t['original'].split('|')))
        a=list(map(int,t['permuted'].split('|')))
        assert digest_list(a)==sent['permuted_sha256']
        assert digest_list(slots_by_slice(a))==sent['actual_slots_sha256']
        assert max(abs(x-y) for x,y in zip(a,a[1:]))==int(sent['max_period_jump'])
        edges=graph(a,ctl!='shuffle')
        assert a[0]==p[0] and a[-1]==p[-1]
        assert min(a)==int(r['min_period']) and max(a)==int(r['peak_period'])
        assert int(r['slowest_core'])==min(range(4),key=lambda i:float(r[f'cpu{i}_ratio']))
        if ctl=='strict':assert Counter(zip(a,a[1:]))==Counter(zip(p,p[1:]))
        assert Counter(zip(a,slots_by_slice(a)))==Counter(zip(p,slots_by_slice(p)))
        if r.get('pre_slots'):assert int(r['pre_slots'])==sum(slots_by_slice(a)[:170])
        assert sum(n for s,e,n in edges)==int(src['slots'])
        hz=int(r['fps'])
        fi,fd=(deadlines(hz,r['phase'],s) for s in ('isp','display'))
        balance[k]=check_transport(r,checks[case],fi,fd)
        if ctl=='self':
            prefix='s3' if source.startswith('confirm2-') else 's4a'
            history=keyed(prefix+'_conservation.csv')[source]
            for tag in ('slots','grants','idle','npu0_requests','npu1_requests','isp_requests','display_requests'):
                assert history[tag]==checks[case][tag]
        measured.append(dict(sent,run=1))
    assert fingerprint(measured)==EXPECTED
    from precision import overlay
    overlay('3B',d.values())
    for k,r in sorted(d.items()):
        source,ctl=k
        if ctl=='self':continue
        orig=source,'self'
        a=d[orig]
        loc=plan[k]
        inc={name:balance[k][name]-balance[orig][name] for name in
             ('slots','idle','video_requests','unfinished_delta','completed_requests')}
        assert inc['slots']==0 and sum(inc.values())==0 and inc['completed_requests']==20*(tiles(r)-tiles(a))
        group='unseen' if int(r['seed_index']) else ('regression' if int(r['fps'])>100 else 'development')
        initial=sum(int(r[f'pre_npu{i}'])-int(a[f'pre_npu{i}']) for i in (0,1))
        early=int(r['pre_slots'])-int(a['pre_slots'])
        worst=round(100*(float(r['worst_slice_ipc'])-float(a['worst_slice_ipc'])),6)
        comparisons.append(dict(source_case=source,control=ctl,group=group,fps=r['fps'],phase=r['phase'],
                                seed_index=r['seed_index'],policy=r['policy'],periods_changed=loc['periods_changed'],
                                jumps_gt4=loc['jumps_gt4'],**pair(a,r),
                                worst_slice_ipc_change_pp=worst,first17_delta_tiles=initial,
                                last17_delta_tiles=tiles(r)-tiles(a)-initial,
                                first17_delta_slots=early,last17_delta_slots=-early,
                                extreme_behind=loc['min_cumulative_slot_delta'],extreme_ahead=loc['max_cumulative_slot_delta'],
                                delta_npu0=int(r['npu0_tiles'])-int(a['npu0_tiles']),
                                delta_npu1=int(r['npu1_tiles'])-int(a['npu1_tiles']),
                                delta_idle=inc['idle'],delta_media=inc['video_requests'],delta_unfinished=inc['unfinished_delta']))
    assert len(comparisons)==29
    pc=keyed('s3b_comparisons_PC.csv',('source_case','control'))
    assert set(pc)=={k for k in plan if k[1]!='self'}
    for k,b in pc.items():
        name,ctl=k
        reused=int(not plan[k]['run'])
        assert int(b['reused_self'])==reused and (not reused or ctl=='strict')
        left=d[name,'self']
        right=left if reused else d[k]
        assert b['case']==name+'-'+ctl and b['equal_slots']==left['slots']==right['slots']
        assert [int(b[t]) for t in ('self_tiles','new_tiles','delta_tiles')]==[tiles(left),tiles(right),tiles(right)-tiles(left)]
        assert [b[t] for t in ('self_pass','new_pass')]==[left['passes'],right['passes']]
        assert int(b['both_pass'])==int(passed(left) and passed(right))
        if int(b['both_pass']):eq(b['conditional_pct'],100*(tiles(right)/tiles(left)-1))
        else:assert b['conditional_pct']==''
        for field in ('min_ipc','worst_slice_ipc','low_slices','low_core_slices','max_gap0_us','max_gap1_us','isp_loss','display_loss'):
            eq(b['delta_'+field],float(right.get('old_'+field,right[field]))-float(left.get('old_'+field,left[field])))
    for ctl in ('shuffle','strict'):
        for group in ('development','unseen','regression','all'):
            samples=[r for r in comparisons if r['control']==ctl and (r['group']==group or group=='all')]
            if not samples:continue
            valid=[r for r in samples if r['left_pass']==r['right_pass']==1]
            rec=dict(control=ctl,group=group,total=len(samples),both_pass=len(valid),
                     after_pass=sum(r['right_pass'] for r in samples))
            for label,get in (('tiles',lambda r:r['tile_delta']),('low_slices',lambda r:r['low_delta']),
                              ('max_gap_us',lambda r:round(r['right_gap_us']-r['left_gap_us'],6)),
                              ('first17_tiles',lambda r:r['first17_delta_tiles']),
                              ('worst_slice_pp',lambda r:r['worst_slice_ipc_change_pp']),
                              ('min_ipc_pp',lambda r:r['min_ipc_change_pp'])):
                values=[get(r) for r in valid]
                for key,test in (('less',lambda n:n<0),('same',lambda n:n==0),('more',lambda n:n>0)):
                    rec[label+'_'+key]=sum(test(v) for v in values)
                rec[label+'_min']=min(values,default='')
                rec[label+'_max']=max(values,default='')
            totals.append(rec)
    write('s3b_accounting.csv',balance.values())
    write('s3b_pairs.csv',comparisons)
    write('s3b_summary.csv',totals)
    schedule_detail(d,sequence,plan,checks)
    print("C2 self-control matches",len(diagonal),"of 20, opportunity-preserving perturbations",len(comparisons))
    return comparisons


def schedule_detail(d,seq,plan,con):
    """Pick by permutation size, before evaluating any schedule outcome."""
    strict=[r for k,r in plan.items() if k[1]=='strict']
    max_change=max(r['periods_changed'] for r in strict)
    choice,=[r['source_case'] for r in strict if r['periods_changed']==max_change]
    assert choice=='hold-f90-c256-s3-guard1024-confirm2' and max_change==174
    recordings=keyed('s3b_sample.csv',('control',))
    assert set(recordings)=={'self','shuffle','strict'}
    base_mask=[int(v,16) for v in recordings['self']['low_mask']]
    timeline=[]
    endpoints=[]
    for name in ('self','shuffle','strict'):
        case=d[choice,name]
        row=recordings[name]
        assert case['case']==row['case']
        real=con[row['case']]
        source=seq[choice,name]
        period,old=(list(map(int,source[k].split('|'))) for k in ('permuted','original'))
        prev=slots_by_slice(old)
        mask=[int(value,16) for value in row['low_mask']]
        slots,media,u,v=(list(map(int,row[k].split('|'))) for k in ('slots','media','npu0','npu1'))
        assert len(mask)==len(slots)==len(media)==len(u)==len(v)==340
        assert slots==slots_by_slice(period) and sum(s>0 for s in mask)==int(case['low_slices'])
        assert sum(s.bit_count() for s in mask)==int(case['low_core_slices'])
        assert sum(slots)==int(case['slots']) and sum(slots[:170])==int(case['pre_slots'])
        assert sum(media)==int(real['isp_requests'])+int(real['display_requests'])
        assert min(u+v+media)>=0
        for i,counts in enumerate((u,v)):
            assert sum(counts)==int(case['npu'+str(i)+'_tiles'])
            assert sum(counts[:170])==int(case['pre_npu'+str(i)])
        pos=n=m=prev_pos=0
        delta=[0]
        for j,(a,b,k,x,y) in enumerate(zip(slots,media,mask,u,v,strict=True)):
            assert a>=b
            pos+=a
            prev_pos+=prev[j]
            n+=x+y
            m+=b
            delta.append(pos-prev_pos)
            timeline.append(dict(case=row['case'],control=name,segment=j+1,end_us=(j+1)*100,
                period=period[j],slots=a,media=b,npu0=x,npu1=y,tiles=x+y,
                **{'low_cpu'+str(i):int(bool(k&(1<<i))) for i in range(4)},any_low=int(k>0),
                total_slots=pos,total_tiles=n,total_media=m,slot_delta_to_self=delta[-1]))
        assert delta[-1]==0 and min(delta)==plan[choice,name]['min_cumulative_slot_delta']
        assert max(delta)==plan[choice,name]['max_cumulative_slot_delta']
        resolved=sum(bool(b) and not a for a,b in zip(mask,base_mask,strict=True))
        new=sum(bool(a) and not b for a,b in zip(mask,base_mask,strict=True))
        assert sum(map(bool,mask))==sum(map(bool,base_mask))-resolved+new
        endpoints.append(dict(case=row['case'],control=name,cum_slot_delta_min=min(delta),minimum_at_us=100*delta.index(min(delta)),
                              cum_slot_delta_max=max(delta),maximum_at_us=100*delta.index(max(delta)),
                              final_slots=pos,tiles=n,low_slices=case['low_slices'],max_gap_us=gap(case),
                              npu0=sum(u),npu1=sum(v),media=m,
                              change_in_low_mask=sum(a!=b for a,b in zip(mask,base_mask,strict=True)),
                              newly_low=new,resolved_low=resolved,
                              first_low_slice=next((i for i,val in enumerate(mask,1) if val),0),
                              first17_slots=sum(slots[:170]),first17_npu0=sum(u[:170]),first17_npu1=sum(v[:170]),
                              first17_tiles=sum(u[:170])+sum(v[:170]),last17_tiles=sum(u[170:])+sum(v[170:]),
                              **{'low_cpu'+str(i):sum(bool(k&(1<<i)) for k in mask) for i in range(4)}))
    assert len(timeline)==1020
    write('s3b_sample_timeline.csv',timeline)
    write('s3b_sample_summary.csv',endpoints)

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    analyze()
