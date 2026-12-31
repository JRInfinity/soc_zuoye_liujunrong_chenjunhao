"""Factorial warmup and ROI start-of-compute modes. Never split a live tile."""
from itertools import product
from datetime import datetime
from auditlib import read,write,keyed,passed,check_run,check_transport,tiles,gap,eq
from stage1_check import R,G,PHASES
from stage3_check import same_measure
from stage4a_check import pair
from feedback_check import unpack,audit

F=('BB','BR','RB','RR')


def boundary(record,r,s,dev):
    """Check ownership by counting created, released and still occupied output slots."""
    w,l=r['transition']
    first=int(record['first_new_tile'])
    t=int(record['first_new_tick'])
    cut=int(s['roi_start'])
    carries=int(record['carry_at_start'])
    unreturned=int(record['carry_at_end'])
    computing=int(record['carry_computing'])
    assert 0<=unreturned<=carries<=2 and 0<=computing<=min(1,carries)
    assert record['carry_verified']=='1'
    assert int(record['old_completed'])==carries-unreturned
    assert 0<=int(record['old_ready'])<=16*computing
    assert 0<=int(record['old_selected'])<=16*carries
    assert 0<=int(record['old_responses'])<=16*carries
    if not unreturned:assert int(record['old_responses'])>=int(record['old_selected'])
    assert 0<=t-cut<34_000_000_000
    assert int(record['warm_slots'])==2084 and record['roi_slots']==r['slots']
    starts=selected=rows=advanced=ready=responses=0
    finished={'b':0,'r':0}
    begun={'b':0,'r':0}
    result={}
    for window,mode in (('warm',w),('roi',l)):
        def get(k):return int(record[window+'_'+k])
        n=get(mode.lower()+'_starts')
        assert n>0 and get('b_starts')+get('r_starts')==n
        if window=='warm':assert first==n
        starts+=n
        rows+=get('r_starts')
        selected+=get('selected')
        ready+=get('ready')
        responses+=get('responses')
        advanced+=get('early_ready')
        for tag in ('b','r'):
            finished[tag]+=get(tag+'_finishes')
            begun[tag]+=get(tag+'_starts')
            assert 0<=begun[tag]-finished[tag]<=1
        unfinished=starts-sum(finished.values())
        assert 0<=unfinished<=1 and responses<=selected<=ready<=starts*16
        assert ready==finished['b']*16+finished['r']+advanced
        assert 15*finished['r']<=advanced<=15*begun['r']
        count=get('early')
        assert 0<=count<=get('candidates') and 0<=get('equal_selected')<=get('equal_tick')
        assert 0<=get('candidates')+get('equal_tick')<=get('eligible')<=get('slots')
        assert count+get('equal_selected')<=get('selected')<=get('eligible')
        assert count<=get('lead_ps')<=count*256000 and 0<=get('early_ready')
        witness=record[window+'_first_early']
        if count:
            at,done,block,line=map(int,witness.split('|'))
            assert 0<=line<15 and 0<done-at<=256000 and 0<=block<starts
            assert (at<=cut if window=='warm' else cut<=at<=cut+34_000_000_000)
            assert (w if block<first else l)=='R'
            result[window+'_first_lead_ps']=done-at
        else:
            assert witness=='-'
            result[window+'_first_lead_ps']=''
        assert 15*(rows-1)<=advanced<=15*rows
        if window=='warm':
            assert unfinished==computing
            assert 16*(n-carries)<=responses<=selected<=n*16
            assert selected-responses<=9
    completed=int(r[dev+'_tiles'])
    alive=starts-first+carries-completed
    assert unreturned<=alive<=2
    assert 16*(starts-alive)<=responses<=selected<=16*starts
    assert selected-responses<=9
    return dict(case=r['case'],device=dev,history=r['transition'],warm_start_count=first,
                started_in_roi=starts-first,carried=carries,computing_at_start=computing,
                completed_in_roi=completed,occupied_at_end=alive,carried_at_end=unreturned,
                first_new_after_cut_ps=t-cut,rows_ready_early=advanced,writes_selected=selected,
                **result)


def check_probes():
    probes=keyed('switch_probes.csv',('kind','transition'))
    assert set(probes)==set(product(('single','mixed'),('BR','RB')))
    build,=read('switch_build.csv')
    prior,=read('s4c_build.csv')
    assert build['reference_sha256']==prior['new_gem5_sha256']
    assert build['gem5_version']==prior['version'] and build['build_exit']=='0'
    assert build['gem5_sha256']=='d0e05420543404f3681d831481795257c87bc336addb3a4193351dad50c32454'
    assert build['gem5_commit']=='c8222cc67a399bfc01e8658dd14b30d5bfd634f9'
    assert int(build['probe_pass'])==len(probes) and build['diff_verified']=='True'
    assert 'phase-reversal-stage4e.' in build['build_command']
    start,end=(datetime.fromisoformat(build[k]) for k in ('build_start','build_end'))
    assert start<end
    for (kind,t),d in probes.items():
        assert end<=datetime.fromisoformat(d['started'])<datetime.fromisoformat(d['ended'])
        assert d['pass_audit']=='1' and int(d['roi_ps'])>0 and int(d['probe_warmup_ps'])>0
        assert int(d['carry_tiles'])>=int(d['carry_computing'])>=0
        for k in ('warm','roi'):
            assert 0<=int(d[k+'_early'])<=int(d[k+'_candidates'])
        if kind=='single':
            assert int(d['carry_computing'])==1 and int(d['warm_early' if t=='RB' else 'roi_early'])>0
        else:
            assert int(d['probe_warmup_ps'])==50_000_000
        assert d['warm_hash'] and d['roi_hash']
    return probes


def audit_external(data,slots,observed,track,old):
    """Recalculate the reported contrasts and check the PC's more detailed proofs."""
    keys=('phase','policy','left','right')
    regression=keyed('switch_regression.csv')
    ready=max(datetime.fromisoformat(r['ended']) for r in read('switch_probes.csv'))
    same_warm=keyed('switch_roi_match.csv',keys)
    same_roi=keyed('switch_warm_match.csv',keys)
    assert len(regression)==len(same_warm)==len(same_roi)==8
    oldcase={r['case']:r for r in old.values()}
    for (ph,p,t),r in data.items():
        label=r['case']
        s=slots[label]
        for col in ('phase','policy','transition','mode'):
            assert s[col]==r[col]
        assert int(s['roi_end'])-int(s['roi_start'])==34_000_000_000
        assert int(s['first_slot_tick'])-int(s['roi_start'])==16_000
        assert 0<int(s['warm_grants'])<=int(s['warm_slots'])==2084
        assert s['roi_slots']==r['slots'] and s['roi_grants']==r['grants']
        assert ready<=datetime.fromisoformat(s['started'])<datetime.fromisoformat(s['ended'])
        for k in ('warm_hash','roi_hash'):assert 0<=int(s[k])<2**64
        z=[observed[label,'npu'+str(i)] for i in range(2)]
        assert int(s['warm_start_computing'])==sum(int(o['carry_computing']) for o in z)
        for o in z:
            assert o['case']==label
        source=old['256','block' if t[0]=='B' else 'row',ph,p,'confirm1']['case']
        assert source in s['source']
        if t[0]==t[1]:
            a=regression[label]
            assert a['reference']==source and a['source_pass']==oldcase[source]['passes']==r['passes']
            assert int(a['matched_fields'])==63 and int(a['matched_slices'])==340
            assert int(a['first_difference_slice'])==0 and a['first_difference_field']==''
            for k in ('feedback_exact','delivery_exact','endpoints_exact','stats_exact','matches'):
                assert a[k]=='1'
    decisions=[]
    for ph,p in product(PHASES,(R,G)):
        for axis,left,right in (('roi','BB','BR'),('roi','RB','RR'),
                                ('warmup','BB','RB'),('warmup','BR','RR')):
            table=same_warm if axis=='roi' else same_roi
            a=table[ph,p,left,right]
            assert a['axis']==axis
            u,v=(data[ph,p,m] for m in (left,right))
            x,y=(slots[r['case']] for r in (u,v))
            if axis=='roi':
                assert a['same_warm_start']=='1'
                for key in ('warm_hash','warm_slots','warm_grants','warm_turn','warm_ages','warm_npu_turn',
                            'warm_start_computing','roi_start','first_slot_tick'):
                    assert x[key]==y[key]
                for dev in ('npu0','npu1'):
                    l,h=(observed[r['case'],dev] for r in (u,v))
                    for key in l:
                        if key.startswith('warm_') or key in ('carry_at_start','carry_computing','first_new_tile'):
                            assert l[key]==h[key]
            for part in ('warm','roi'):
                assert int(a['same_'+part+'_hash'])==int(x[part+'_hash']==y[part+'_hash'])
            for k,r in (('left',u),('right',v)):
                assert int(a[k+'_pass'])==int(passed(r)) and int(a[k+'_total'])==tiles(r)
            assert int(a['delta_total'])==tiles(v)-tiles(u)
            if passed(u) and passed(v) and tiles(u)>0:
                eq(a['pct_if_both_pass'],100*(tiles(v)-tiles(u))/tiles(u))
            else:assert a['pct_if_both_pass']==''
            for k,d in a.items():
                if k.startswith('delta_') and k!='delta_total':
                    field=k[6:]
                    eq(d,float(v[field])-float(u[field]))
            t0,t1=(unpack(track[r['case']]) for r in (u,v))
            different=next((i for i,(h,j) in enumerate(zip(t0[0],t1[0],strict=True),1) if h!=j),0)
            assert int(a['first_period_slice'])==different
            if axis=='roi':
                for field in ('same_warm_start','same_warm_hash','same_roi_hash','same_63_fields',
                              'same_media_end','same_operational_endpoints'):
                    assert a[field]=='1',(a['phase'],a['policy'],a['left'],field)
                assert x['first_slot_source']==y['first_slot_source'] and t0==t1
            if different:
                j=different-2
                assert j>=0 and t0[0][j]==t1[0][j] and t0[1][j]!=t1[1][j]
                assert 0<int(a['first_feedback_slice'])<=j+1
                decisions.append(dict(phase=ph,policy=p,axis=axis,left=left,right=right,
                                    first_stat_slice=a['first_stat_slice'],first_stat_field=a['first_stat'],
                                    left_value=a['first_stat_left'],right_value=a['first_stat_right'],
                                    first_feedback_slice=a['first_feedback_slice'],decision_slice=j+1,end_us=(j+1)*100,
                                    common_period=t0[0][j],left_wait_core=t0[2][j],right_wait_core=t1[2][j],
                                    left_flag=t0[1][j],right_flag=t1[1][j],first_period_slice=different,
                                    left_next_period=t0[0][j+1],right_next_period=t1[0][j+1],
                                    left_slots=u['slots'],right_slots=v['slots'],delta_slots=a['delta_slots'],
                                    delta_total=a['delta_total']))
            for k in ('first_stat_slice','first_hash_slice','first_feedback_slice'):
                assert 0<=int(a[k])<=340
            assert bool(int(a['same_63_fields']))==(not int(a['first_stat_slice']))
            if int(a['same_63_fields']):
                assert not any(a[k] for k in ('first_stat','first_stat_left','first_stat_right'))
                assert int(a['first_stat_fields'])==0
                same_measure(u,v)
            else:
                assert 1<=int(a['first_stat_fields'])<=63 and a['first_stat'] and a['first_stat_left']!=a['first_stat_right']
            if not int(a['first_feedback_slice']):assert t0==t1
            if not int(a['first_hash_slice']):assert a['same_roi_hash']=='1'
            if a['same_roi_hash']=='0':assert int(a['first_hash_slice'])>0
    assert len(decisions)==8
    write('switch_decisions.csv',decisions)


def analyze():
    check_probes()
    data=keyed('switch_results.csv',('phase','policy','transition'))
    old=keyed('gran_results.csv',('cycles','granularity','phase','policy','mode'))
    original=keyed('gran_tracks.csv')
    counts4c=keyed('gran_activity.csv',('case','device'))
    track=keyed('switch_tracks.csv')
    transport=keyed('switch_conservation.csv')
    slots=keyed('switch_states.csv')
    observed=keyed('switch_activity.csv',('case','device'))
    assert set(data)==set(product(PHASES,(R,G),F))
    assert len(data)==len(transport)==len(track)==len(slots)==16 and len(observed)==32
    audit_external(data,slots,observed,track,old)
    summary=[]
    select=[]
    compare=[]
    totals=[]
    all_steps=[]
    endpoints=[]
    for (ph,p,t),r in data.items():
        label=r['case']
        check_run(r)
        assert r['mode']=='confirm1'
        a=transport[label]
        result=check_transport(r,a,2754,2754)
        summary.append(result)
        s=slots[label]
        assert s['warm_hash'] and s['roi_hash']
        count,steps=audit(track[label],r,confirm=1)
        all_steps.extend(steps)
        if t in ('BB','RR'):
            before=old['256','block' if t=='BB' else 'row',ph,p,'confirm1']
            same_measure(before,r)
            assert unpack(track[label])==unpack(original[before["case"]])
        matched=slots[data[ph,p,t[0]+'B']['case']]
        assert matched['warm_hash']==s['warm_hash'] and matched['roi_start']==s['roi_start']
        vals=dict(case=label,phase=ph,policy=p,transition=t)
        for stem in ('warm','roi'):
            for tag in ('early','candidates','equal_tick'):
                vals[stem+'_'+tag]=0
        for i in range(2):
            o=observed[label,'npu'+str(i)]
            endpoints.append(boundary(o,r,s,'npu'+str(i)))
            if t in ('BB','RR'):
                prior=counts4c[before['case'],'npu'+str(i)]
                assert o['roi_early']==prior['early_writes'] and o['roi_selected']==prior['selected_rows']
                assert o['roi_lead_ps']==prior['early_lead_ps']
                assert o['roi_ready']==prior['ready_rows'] and o['roi_responses']==prior['responded_rows']
            assert int(o['first_new_tile'])>=0 and int(s['roi_start'])<=int(o['first_new_tick'])<int(s['roi_start'])+34_000_000_000
            z=observed[matched['case'],'npu'+str(i)]
            for stem in ('warm','roi'):
                for tag in ('early','candidates','equal_tick'):
                    k=stem+'_'+tag
                    if stem=='warm':assert z[k]==o[k]
                    assert int(o[k])>=0
                    vals[k]+=int(o[k])
                assert int(o[stem+'_early'])<=int(o[stem+'_candidates'])
            if t[0]=='B':
                assert int(o['warm_early'])==int(o['warm_candidates'])==0
            if t=='BB':
                assert int(o['roi_early'])==int(o['roi_candidates'])==0
        select.append(vals)
    for ph,p in product(PHASES,(R,G)):
        by={t:data[ph,p,t] for t in F}
        for kind,held,left,right in (('roi','B','BB','BR'),('roi','R','RB','RR'),
                                     ('warmup','B','BB','RB'),('warmup','R','BR','RR')):
            u,v=by[left],by[right]
            a,b=(slots[x["case"]] for x in (u,v))
            x,y=(unpack(track[h["case"]]) for h in (u,v))
            if kind=='roi':assert a['warm_hash']==b['warm_hash']
            periods_differ=sum(s!=t for s,t in zip(x[0],y[0],strict=True))
            turns=sum(s!=t for s,t in zip(x[1],y[1],strict=True))
            compare.append(dict(phase=ph,policy=p,vary=kind,held=held,contrast=left+'_to_'+right,
                        same_warm_selections=int(a['warm_hash']==b['warm_hash']),
                        same_roi_selections=int(a['roi_hash']==b['roi_hash']),periods_different=periods_differ,
                        flags_different=turns,same_control_trace=int(x==y),**pair(u,v)))
        for tag,metric in (('tiles',tiles),('slots',lambda v:int(v['slots'])),('gap_us',gap),
                           ('low_slices',lambda v:int(v['low_slices'])),('minimum_ipc_pp',lambda v:100*float(v['min_ipc']))):
            z={t:metric(by[t]) for t in F}
            aa,ab,ba,bb=(z[t] for t in F)
            effect=bb-aa
            warm_a,warm_b=ba-aa,bb-ab
            live_a,live_b=ab-aa,bb-ba
            eq(effect,warm_a+live_b)
            eq(effect,live_a+warm_b)
            eq(warm_b-warm_a,live_b-live_a)
            vals=dict(total=effect,warm_if_roi_B=warm_a,warm_if_roi_R=warm_b,
                      roi_if_warm_B=live_a,roi_if_warm_R=live_b,interaction=live_b-live_a)
            totals.append(dict(phase=ph,policy=p,metric=tag,passed_all=int(all(passed(j) for j in by.values())),
                               **{k:round(v,8) for k,v in {**z,**vals}.items()}))
    assert len(all_steps)==5440 and len(compare)==16
    write('switch_accounting.csv',summary)
    write('switch_boundary.csv',endpoints)
    write('switch_measured.csv',select)
    write('switch_steps.csv',all_steps)
    write('switch_pairs.csv',compare)
    write('switch_paths.csv',totals)
    print("NPU start-mode factorial:",len(data),"complete,",sum(passed(r) for r in data.values()),"eligible")
    return totals


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    analyze()
