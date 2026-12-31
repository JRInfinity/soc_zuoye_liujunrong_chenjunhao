"""Assess how common-state initialisation changes live control vs native fixed traces."""
from collections import defaultdict
from itertools import product
from json import loads
from auditlib import keyed,write,read,tiles,passed,eq
from stage1_check import PHASES,R,G,S
from feedback_check import unpack
from reference_check import slots_by_slice


def comparisons(d,p):
    base=keyed('s2_baselines.csv',('layout','cpu'))
    integer=keyed('s4b_ipc_parts.csv',('case','window'))['cpu-only','first34']
    current=keyed('warm_cpu.csv',('cpu',))
    assert len(current)==4
    for i in range(4):
        a=current['cpu'+str(i)]
        b=base['original',str(i)]
        eq(a['calibration_wait_ticks_per_miss'],b['wait_per_miss_ticks'])
        for field in ('calibration_source','ipc_source'):assert a[field]==b[field]
        for r,s in [('inst','committed_instructions'),('cycles','cycles')]:
            assert integer[f'cpu{i}_{r}']==a[s]
        assert [int(a[k]) for k in ('confirm','initial_period','lower_period','upper_period')]==[1,24,8,68]
        assert (float(a['up_threshold']),float(a['down_threshold']))==(1.12,1.05)
    legacy=keyed('s1_results.csv',('phase','track','policy'))
    fixed=read('warm_matched_PC.csv')
    live=read('warm_live_PC.csv')
    changes=read('warm_changes_PC.csv')
    assert (len(fixed),len(live),len(changes))==(12,6,20)
    def previous(phase,t,pol):
        return legacy[phase,pol if t=='live' and pol!=S else t,pol]
    def measured(q,a,b):
        assert q['window']=='full'
        assert int(q['tiles_before'])==tiles(a) and int(q['tiles_after'])==tiles(b)
        assert int(q['delta_tiles'])==tiles(b)-tiles(a)
        assert int(q['delta_slots'])==int(b['slots'])-int(a['slots'])
        assert int(q['delta_low_slices'])==int(b['low_slices'])-int(a['low_slices'])
        eq(q['delta_min_ipc'],float(b['min_ipc'])-float(a['min_ipc']))
        both=passed(a) and passed(b)
        assert (int(q['a_pass']),int(q['b_pass']),int(q['both_pass']))==(passed(a),passed(b),both)
        if both:eq(q['pct_if_both_pass'],100*(tiles(b)/tiles(a)-1))
        else:assert q['pct_if_both_pass']==''
    assert len({(m['phase'],m['track'],m['contrast']) for m in fixed+live})==18
    for r in fixed+live:
        ph,t=r['phase'],r['track']
        k,j=r['contrast'].split('-')
        before,after=previous(ph,t,j),previous(ph,t,k)
        assert int(r['old_delta_tiles'])==tiles(after)-tiles(before)
        assert int(r['old_both_pass'])==(passed(before) and passed(after))
        a,b=d[ph,t,j,'common'],d[ph,t,k,'common']
        measured(r,a,b)
        if t=='live':continue
        assert int(r['delta_slots'])==0 and r['common_slots']==a['slots']==b['slots']
        for diff,raw in [('grants','grants'),('isp_new_requests','isp_requests'),('display_new_requests','display_requests'),
                         ('npu0_credit_delta','npu0_unfinished_credit_delta'),('npu1_credit_delta','npu1_unfinished_credit_delta')]:
            assert int(r['delta_'+diff])==int(p[b['case']][raw])-int(p[a['case']][raw])
    assert len({(x['phase'],x['track'],x['policy'],x['origin']) for x in changes})==20
    for r in changes:
        ph,t,pol=r['phase'],r['track'],r['policy']
        a=d[ph,t,pol,'native'] if r['origin']=='new_native' else previous(ph,t,pol)
        b=d[ph,t,pol,'common']
        assert r['reference']==a['case'] and r['common_case']==b['case']
        measured(r,a,b)


def analyze():
    d=keyed('warm_results.csv',('phase','track','policy','warmup'))
    p=keyed('warm_conservation.csv')
    comparisons(d,p)
    fb=keyed('warm_tracks.csv')
    lookup=keyed('warm_first_switch.csv',('phase','first_changed_field'))
    delivery=keyed('warm_delivery.csv')
    assert len(delivery)==8 and len(lookup)==6
    details=[]
    contrasts=[]
    motion=[]
    for ph in PHASES:
        base=d[ph,'live',R,'common']
        g=d[ph,'live',G,'common']
        native=d[ph,'live',G,'native']
        profiles=[unpack(fb[r['case']]) for r in (base,g,native)]
        patterns=[q[0] for q in profiles]
        amounts=[slots_by_slice(periods) for periods in patterns]
        for r,slots in zip((base,g,native),amounts,strict=True):assert sum(slots)==int(r['slots'])
        first=next(i for i in range(340) if patterns[1][i]!=patterns[2][i])
        select=lookup[ph,'next_period_cycles']
        effect=lookup[ph,'period_cycles']
        assert int(select['slice'])==first and int(effect['slice'])==first+1
        ratios=lookup[ph,'core_wait_ratios']
        assert int(ratios['slice'])==1
        for i,direction in enumerate(('from_value','to_value'),1):
            assert int(select[direction])==int(effect[direction])==patterns[i][first]
            raw=loads(ratios[direction])
            assert len(raw)==4 and raw[int(profiles[i][2][0])]==max(raw)
            assert profiles[i][1][0]==('U' if max(raw)>1.12 else 'D' if max(raw)<1.05 else 'H')
        cum=[0]*3
        for j in range(340):
            cum=[b+v[j] for b,v in zip(cum,amounts,strict=True)]
            motion.append(dict(phase=ph,slice=j+1,end_us=(j+1)*100,
                               rt_period=patterns[0][j],common_G_period=patterns[1][j],native_G_period=patterns[2][j],
                               cum_slots_RT=cum[0],cum_slots_G_common=cum[1],cum_slots_G_native=cum[2],
                               common_G_minus_RT=cum[1]-cum[0],native_G_minus_RT=cum[2]-cum[0]))
        details.append(dict(phase=ph,first_changed_decision_slice=first,first_decision_us=first*100,
                            first_different_interval=first+1,shared_previous_period=patterns[1][first-1],
                            common_G_decision=patterns[1][first],native_G_decision=patterns[2][first],
                            common_G_signal=profiles[1][1][first-1],native_G_signal=profiles[2][1][first-1],
                            common_G_wait_core=profiles[1][2][first-1],native_G_wait_core=profiles[2][2][first-1],
                            rt_slots=cum[0],native_slots=cum[2],common_slots=cum[1],changed_slots=cum[1]-cum[2]))
        for track in (R,G):
            a,b=(d[ph,track,k,'common'] for k in (R,G))
            pa,pb=(p[q['case']] for q in (a,b))
            da,db=(delivery[q['case']] for q in (a,b))
            for q,dev,cert in ((a,da,pa),(b,db,pb)):
                for col in ('slots','grants'):assert int(q[col])==int(dev[col])==int(cert[col])
                for src in ('isp','display'):
                    assert int(dev[src+'_new_requests'])==int(cert[src+'_requests'])
                assert passed(q) and int(q['isp_loss'])==int(q['display_loss'])==0
            video=sum(int(pb[k])-int(pa[k]) for k in ('isp_requests','display_requests'))
            idle=int(pb['idle'])-int(pa['idle'])
            unfinished=sum(int(pb[k])-int(pa[k]) for k in ('npu0_unfinished_credit_delta','npu1_unfinished_credit_delta'))
            delta=tiles(b)-tiles(a)
            assert int(a['slots'])==int(b['slots']) and 20*delta+video+idle+unfinished==0
            contrasts.append(dict(phase=ph,tape=track,left=a['case'],right=b['case'],delta_tiles=delta,
                                  delta_video_packets=video,delta_idle=idle,delta_pending=unfinished,
                                  video_term_in_tiles=-video/20,idle_term_in_tiles=-idle/20,pending_term_in_tiles=-unfinished/20,
                                  rt_isp_delivered=da['isp_delivered'],g_isp_delivered=db['isp_delivered'],
                                  delta_isp_delivered=int(db['isp_delivered'])-int(da['isp_delivered']),
                                  delta_display_delivered=int(db['display_delivered'])-int(da['display_delivered'])))
    assert len(motion)==680
    write('warm_divergence.csv',details)
    write('warm_cumulative.csv',motion)
    write('warm_media_balance.csv',contrasts)
    print('First changed G decisions and fixed-tape media counters independently checked')
    return details,contrasts,motion


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use without -O')
    analyze()
