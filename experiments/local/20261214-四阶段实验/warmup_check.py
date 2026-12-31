"""Common-RT warmup controls: distinguish direct reordering and feedback history."""
from itertools import product
from auditlib import keyed,write,check_run,check_transport,eq,tiles,gap,compare,passed,sha
from stage1_check import PHASES,R,G,S,decompose
from stage3_check import same_measure
from feedback_check import audit,unpack
from stage4a_check import pair
from reference_check import slots_by_slice


def boundary(d,states):
    short=keyed('s4c_warm.csv',('phase','policy','unified'))
    old=keyed('s1_initial.csv',('phase','track','policy'))
    hist=keyed('s2_baselines.csv',('layout','cpu'))['original','0']
    regression=keyed('warm_regression.csv')
    assert len(regression)==4
    phases={}
    values=[]
    for (ph,t,p,w),x in d.items():
        name=x['case']
        q=states[name]
        for col in ('phase','track','policy','warmup'):
            assert q[col]==x[col]
        u='1' if w=='common' else '0'
        brief=short[ph,p,u]
        assert int(q['matched_short'])==1 and int(q['matched_same_phase_rt'])==int(u)
        assert q['warmup_hash']==q['short_warmup_hash']==brief['hash']
        assert q['workbegin']==hist['workbegin'] and q['roi_start']==hist['roi_start']
        assert int(q['roi_start'])-int(q['workbegin'])==50_000_000
        assert q['next_slot']==q['first_slot_tick']
        for merged,smoke in [('pre_slots','slots'),('pre_grants','grants'),('previous_slot','previous'),
                             ('next_slot','next'),('next_offset_ps','next_offset_ps'),('turn','turn'),('npu_turn','npu_turn'),
                             ('ages','ages'),('first_grant_tick','first_grant_tick'),('first_grant_source','first_grant_code')]:
            assert q[merged]==brief[smoke],(name,merged,q[merged],brief[smoke])
        # Exclude the first ROI choice because the target policy is already in effect.
        channels=[f'{dev}_q_inflight_return_pending' for dev in ('isp','display')]
        channels.extend(f'npu{i}_inflight_retained_completed_pending' for i in range(2))
        selectors=('workbegin','workbegin_ticks','roi_start','warmup_hash','pre_slots','pre_grants','turn','npu_turn',
                   'ages','previous_slot','next_slot',*channels)
        state={k:q[k] for k in selectors}
        if w=='common':
            assert state==phases.setdefault(ph,state)
        prior=old[ph,R,R] if w=='common' else old[ph,G,G]
        for dev,c in zip(('isp','display','npu0','npu1'),channels,strict=True):
            data=list(map(int,q[c].split('|')))
            assert len(data)==4 and min(data)>=0
            if dev in ('isp','display'):
                assert data[:2]==[int(prior[dev+'_'+col]) for col in ('queued','inflight')],(name,dev,data)
            else:
                assert data[:3]==[int(prior[dev+'_'+col]) for col in ('inflight','retained','completed')]
        should_match=t=='live' and ((p,w)==(R,'common') or (p,w)==(G,'native'))
        assert should_match==(name in regression)
        if should_match:
            a=regression[name]
            assert int(a['intervals'])==int(a['stat_dumps'])==340 and int(a['raw_fields'])>=61
            assert int(a['raw_sim_stat_values'])>0 and int(a['exit_code'])==0
            assert a['initial_warmup_hash']==q['warmup_hash']
            assert all(a[k]=='1' for k in ('roi_exact','feedback_exact','delivery_exact','device_endpoints_exact','matched_stage4c_short'))
        values.append(dict(case=name,phase=ph,policy=p,track=t,warmup=w,roi_start=q['roi_start'],
                           warmup_slots=q['pre_slots'],warmup_grants=q['pre_grants'],source_hash=q['warmup_hash'],
                           matches_same_phase_RT=int(u),next_offset_ps=q['next_offset_ps'],
                           first_grant_code=q['first_grant_source'],long_regression=int(should_match)))
    assert set(phases)==set(PHASES) and phases['original']['warmup_hash']!=phases['half']['warmup_hash']
    write('warm_state_checks.csv',values)


def analyze():
    d=keyed('warm_results.csv',('phase','track','policy','warmup'))
    old=keyed('s1_results.csv',('phase','track','policy'))
    checks=keyed('warm_conservation.csv')
    states=keyed('warm_initial.csv')
    tracks=keyed('warm_tracks.csv')
    prior=keyed('reference/phase_feedback.csv')
    tapes=keyed('warm_tapes.csv',('phase','track'))
    assert set(tapes)==set(product(PHASES,(R,G)))
    for (ph,tr),v in tapes.items():
        name=f'f75-c256-{ph}-{tr}'
        periods=unpack(prior[name])[0]
        assert sha(','.join(map(str,periods)).encode('ascii'))==v['sha256']
        assert int(v['expected_slots'])==sum(slots_by_slice(periods)) and '/'+name+'/' in v['source']
    keys=set(product(PHASES,(R,G,'live'),(R,G,S),('common',)))|{(ph,'live',G,'native') for ph in PHASES}
    assert d.keys()==keys and len(d)==len(checks)==len(states)==20 and len(tracks)==8
    assert set(checks)==set(states)=={r['case'] for r in d.values()}
    boundary(d,states)
    p=[]
    basis={}
    changes=[]
    paths=[]
    counters=[]
    transitions=[]
    for (ph,t,pol,w),r in d.items():
        name=r['case']
        check_run(r)
        p.append(check_transport(r,checks[name],2754,2754))
        if t=='live':
            a,steps=audit(tracks[name],r)
            test=keyed('s4c_warm.csv',('phase','policy','unified'))[ph,pol,'1' if w=='common' else '0']
            assert sum(s['slots'] for s in steps[:5])==int(test['slots_roi'])
            counters.append(dict(case=name,**a))
            transitions.extend(steps)
            if (pol,w) in ((R,'common'),(G,'native')):
                same_measure(old[ph,pol,pol],r)
                assert unpack(tracks[name])==unpack(prior[f"f75-c256-{ph}-{pol}"])
            o=old[ph,pol,pol] if pol!=S else old[ph,'live',S]
        else:
            o=old[ph,t,pol]
            assert r['slots']==o['slots'] and r['pre_slots']==o['pre_slots']
            slots=slots_by_slice(unpack(prior[f'f75-c256-{ph}-{t}'])[0])
            assert int(r['slots'])==sum(slots) and int(r['pre_slots'])==sum(slots[:170])
            if pol==R:same_measure(o,r)
        if w=='common':
            basis[ph,t,pol]=r
            changes.append(dict(phase=ph,track=t,policy=pol,**pair(o,r)))
    differences=[]
    warm_live=[]
    for ph in PHASES:
        for window in ('full','first17','last17'):
            paths.append(decompose(basis,ph,window))
        for tr in (R,G,'live'):
            for a,b in ((R,G),(S,G)):
                differences.append(dict(phase=ph,track=tr,before=a,after=b,**pair(basis[ph,tr,a],basis[ph,tr,b])))
        live_R=basis[ph,'live',R]
        live_G=basis[ph,'live',G]
        replay_G=basis[ph,G,G]
        native_G=d[ph,'live',G,'native']
        baseline_R=basis[ph,R,R]
        same_measure(live_R,baseline_R)
        swap=tiles(replay_G)-tiles(native_G)
        reaction=tiles(live_G)-tiles(replay_G)
        overall=tiles(live_G)-tiles(native_G)
        assert swap+reaction==overall
        warm_live.append(dict(phase=ph,rt_live=tiles(live_R),g_native=tiles(native_G),
                              g_shared_on_native_tape=tiles(replay_G),g_common_live=tiles(live_G),
                              initial_at_native_signal=swap,remaining_closed_loop= reaction,
                              total_common_minus_native=overall,native_G_minus_RT=tiles(native_G)-tiles(live_R),
                              common_G_minus_RT=tiles(live_G)-tiles(live_R),
                              changed_slots=int(live_G['slots'])-int(native_G['slots']),
                              pass_all=int(all(passed(h) for h in (live_R,live_G,replay_G,native_G)))))
    write('warm_feedback_paths.csv',warm_live)
    write('warm_budget.csv',p)
    write('warm_counts.csv',counters)
    write('warm_steps.csv',transitions)
    write('warm_vs_native.csv',changes)
    write('warm_order_and_feedback.csv',differences)
    write('warm_paths.csv',paths)
    print("Common-warmup matrix plus native controls:",len(d),"passes",sum(passed(r) for r in d.values()))
    return d

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    analyze()
