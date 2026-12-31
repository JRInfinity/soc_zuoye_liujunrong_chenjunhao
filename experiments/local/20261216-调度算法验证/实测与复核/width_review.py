"""Independent check of the branch-coverage experiment: a simulated process differs from its label."""
from checks import *
from width import INPUT,TEST,REPLAY,EQUAL,calibrate,identity
from phase41 import get_masks
from c4 import parse
import json

def pulse_fingerprint(events):
    canonical=json.dumps([[e['t'],e['w']] for e in events],separators=(',',':'))+'\n'
    return sha(canonical.encode('ascii'))

def timeline(seq):
    # Independent phase reconstruction. After n slots the next one has the
    # nominal 24 ns grid plus 8 ns for each previously issued 32 ns step.
    n=extra=0
    prev=0
    rows=[]
    for x in seq:
        t=1000*x['t']
        stop=t+1000*x['masked_us']
        end=1000*x['end']
        require(prev<=t<stop<=end)
        if t>prev:n=(t+50000-extra)//24-50000//24
        first=16+24*n+extra
        delay=first-t
        require(0<delay<=x['pre_p'],x,delay)
        during=len(range(first,stop+1,24))
        n+=during
        slots=len(range(16+24*n+extra,end+1,x['p']))
        n+=slots
        extra+=slots*(x['p']-24)
        require(end<16+24*n+extra<=end+x['p'])
        rows.append((delay,during))
        prev=end
    if prev<40000000:n=(40000000+50000-extra)//24-50000//24
    return n,rows

def evaluate(results,profiles,events,stops):
    src=indexed(load('43D/summary.csv'),'case')
    data=indexed(results,'condition','mode')
    low=get_masks(load('43D/low_masks.csv'))
    era=indexed(profiles,'input','mode')
    segments=group(events,'case')
    decay=group(stops,'case')
    settings=calibrate()
    raw=indexed(load('43D/thresholds.csv'),'mode')
    require(all(int(raw[k]['threshold'])==v for k,v in settings.items()))
    good=indexed([r for r in load('43D/attempts.csv') if r['accepted']=='1'],'case')
    old=indexed(load('43C/summary.csv'),'input','mode')
    detail=[]
    copies=[];shifts=[]
    db={}
    for inp,m in it.product(INPUT,TEST):
        x,y=[data[inp,k] for k in (m,'r'+m)]
        key=x['case'];ref=y['case']
        require(key in good and key in src and ref in src)
        s,t=era[inp,m],era[inp,'r'+m]
        act=segments[key]
        replay=segments[ref]
        require([(e['t'],e['w']) for e in act]==[(e['t'],e['w']) for e in replay])
        digest=pulse_fingerprint(act)
        require(digest==pulse_fingerprint(replay) and s['masked_us']==t['masked_us'])
        # The same start/stop time need not contain the same number of slots.
        # The already scheduled first opportunity keeps the old phase.
        ns,hs=timeline(act)
        nt,ht=timeline(replay)
        require(ns==s['slots'] and nt==t['slots'] and t['slow_us']==0)
        require(sum(a[1] for a in hs)==s['mask_slots'] and sum(a[1] for a in ht)==t['mask_slots'])
        for event,(a,b),(d,f) in zip(act,hs,ht,strict=True):
            require(abs(b-f)<=1,key,event,b,f)
            shifts.append(dict(condition=inp,mode=m,case=key,ref=ref,t=event['t'],w=event['w'],
                          previous=event['pre_p'],next_delay_ns=a,ref_delay_ns=d,
                          opportunities=b,ref_opportunities=f,difference=b-f))
        require(all(e['p']==24 and e['valid']==0 and e['high']==0 for e in replay))
        groupkey=(inp,digest)
        if groupkey in db:
            a,b=src[ref],src[db[groupkey]]
            require(not identity(a,b,low[ref],low[b['case']]),'same schedule different counters',ref,b['case'])
        else:db[groupkey]=ref
        copies.append(dict(condition=inp,online=key,replay=ref,source_run=src[ref]['run'],
                    new_run=int(ref in good),first_role=db[groupkey],plan_sha256=digest,starts=len(act),
                    matched_us=s['masked_us'],real_mask_slots=s['mask_slots'],replay_mask_slots=t['mask_slots'],
                    slot_delta=s['mask_slots']-t['mask_slots'],real_blocked=s['blocked'],
                    baseline_blocked=t['blocked'],real_n0=s['n0'],real_n1=s['n1'],baseline_n0=t['n0'],
                    baseline_n1=t['n1'],real_tails=s['residual'],baseline_tails=t['residual']))
        branch=Counter(e['w'] for e in act)
        require(set(branch)<=set((20,50,100)) and sum(branch.values())==len(act))
        seq=decay.get(key,[])
        reason=Counter(z['reason'] for z in seq)
        if m in settings:
            require(len(seq)==len(act) and reason['reached']+reason['timeout_met']+reason['timeout_short']+reason['no_eligible']==len(act))
            require(sum(reason[u] for u in ('timeout_met','timeout_short','no_eligible'))==branch[100])
        else:require(not seq)
        detail.append(dict(condition=inp,mode=m,threshold=settings.get(m,''),case=key,starts=len(act),
                     w20=branch[20],w50=branch[50],w100=branch[100],distinct=len(branch),
                     changes=s['width_changes'],guard_us=10*len(act),sample_us=sum(e['w'] for e in act),
                     masked_us=s['masked_us'],slow_us=s['slow_us'],at32=s['on32'],
                     short_timeout=reason['timeout_short'],met_at_timeout=reason['timeout_met'],
                     no_counter=reason['no_eligible'],no_valid=sum(not e['valid'] for e in act),
                     residual=s['residual'],low=x['low'],tiles=x['tiles'],gap=x['gap'],worst=x['rmin'],
                     primary=x['primary'],target=x['target'],old320_tiles=sum(int(old[inp,'hybrid'][f'npu{i}_tiles']) for i in range(2)),
                     fixed28_tiles=sum(int(old[inp,'fixed28'][f'npu{i}_tiles']) for i in range(2))))
    require(len(copies)==24 and sum(r['w20'] for r in detail if r['threshold']) and sum(r['w100'] for r in detail if r['threshold']))
    b=[]
    for m in TEST:
        group1=[r for r in detail if r['mode']==m]
        require(len(group1)==4)
        b.append(dict(mode=m,threshold=settings.get(m,''),n=len(group1),mixed=sum(r['distinct']>1 for r in group1),
                   **{c:sum(row[c] for row in group1) for c in ('starts','w20','w50','w100','changes','short_timeout','met_at_timeout',
                                'no_counter','no_valid','residual','masked_us','slow_us','at32','primary','target','low','tiles')},
                   min_cpu=min(r['worst'] for r in group1),longest_gap=max(r['gap'] for r in group1)))
    print('4.3D paired online roles',len(detail),'distinct (input, schedule)',len(db),'actual launches admitted',len(good))
    emit('43D/按首次机会核查每次暂停.csv',shifts)
    emit('43D/同时间表的对照来源.csv',copies)
    emit('43D/逐输入采样停止点.csv',detail)
    emit('43D/采样策略汇总.csv',b)
    reconcile(src,data,era,copies,old)
    return detail,b,copies

def reconcile(src,data,era,copies,old):
    schedule=indexed(load('43D/schedule_replay.csv'),'case')
    alias=indexed(load('43D/aliases.csv'),'case')
    require(len(schedule)==len(copies)==24 and len(alias)==10)
    for row in copies:
        k=row['replay'];s=schedule[k]
        require(s['donor']==row['online'] and s['actual_run']==row['source_run'])
        require(s['same_schedule']==s['no32']=='1' and int(s['reuse'])==int(k in alias)==1-row['new_run'])
        require(s['schedule_sha256']==row['plan_sha256'] and int(s['starts'])==row['starts'])
        if k in alias:
            r=alias[k]
            require(r['source']==s['actual_run'] and r['schedule_sha256']==s['schedule_sha256'])
            require(r['trajectory_equal']=='1' and r['donor']==s['donor'] and r['source_case']==s['actual_run'].split('/')[-2])
    original=indexed(load('43C/calibration.csv'),'seed','cpu')
    current=indexed(load('43D/calibration_reference.csv'),'seed','cpu')
    require(current.keys()==original.keys() and all(all(current[k][f]==v for f,v in r.items()) for k,r in original.items()))
    initial=indexed([z for z in load('43C/hybrid_stops.csv') if z['case']=='D5-hybrid'],'t')
    train=indexed(load('43D/threshold_reference.csv'),'t')
    require(initial.keys()==train.keys() and all(all(initial[t][f]==v for f,v in r.items()) for t,r in train.items()))
    refs=indexed(load('43D/references.csv'),'case')
    require(len(refs)==28)
    for k,v in refs.items():
        q=old[v['input'],v['mode']]
        require(q['case']==k)
        for f in ('npu0_tiles','npu1_tiles','low_slices','slots','grants','isp_loss','display_loss')+tuple(f'cpu{i}_ratio' for i in range(4)):
            eq(q[f],v[f])
    controls=indexed(load('43D/condition_audit.csv'),'case')
    clocks=indexed(load('43D/condition_clocks.csv'),'case')
    require(controls.keys()==clocks.keys()=={r['case'] for r in data.values()})
    for (i,m),z in data.items():
        k=z['case'];u=controls[k];p=era[i,m];c=clocks[k]
        require(all(int(u[f])==1 for f in ('grant_retry_inflight','mem_queue_continuity','tile_boundary','clock_markers_match','paired_config_and_regions')))
        require(int(u['max_slot_difference'])==0 and int(u['native_slices'])==400)
        require(sum(int(u[x+'_requests']) for x in ('npu0','npu1','isp','display'))==z['grants']==int(u['grants']))
        require(int(u['slots'])==z['slots'] and all(int(u[f'npu{j}_requests'])==p[f'n{j}'] for j in range(2)))
        require(int(u['joint_pass'])==z['primary'] and int(u['short_goal'])==int(z['low']<=40))
        require(int(c['max_error_ps'])==int(src[k]['max_switch_error_ps'])<1000000)
        require(c['paired_config_and_regions']=='1' and int(c['max_residual_skew_ps'])<1000000)
    e=indexed(load('43D/effects.csv'),'case')
    cmp=indexed(load('43D/comparison.csv'),'case','reference')
    w=indexed(load('43D/widths.csv'),'case')
    require(len(cmp)==48 and w.keys()==e.keys() and len(e)==24)
    for i,m in it.product(INPUT,TEST):
        p=era[i,m];a=data[i,m];b=data[i,'r'+m];k=a['case']
        require(all(p[f]==int(w[k][f]) for f in ('starts','w20','w50','w100')))
        base=old[i,'fixed24'];r=e[k]
        require(r['cost']==b['case'] and r['reference']==base['case'])
        require(int(r['fixed24_tiles'])==sum(int(base[f'npu{j}_tiles']) for j in range(2)))
        require(int(r['online_tiles'])==a['tiles'] and int(r['replay_tiles'])==b['tiles'])
        require(int(r['probe_delta_tiles'])==b['tiles']-int(r['fixed24_tiles']))
        require(int(r['adjustment_delta_tiles'])==a['tiles']-b['tiles'])
        require(int(r['total_delta_tiles'])==a['tiles']-int(r['fixed24_tiles']))
        for ref in ('fixed28','hybrid'):
            v=old[i,ref];q=cmp[k,v['case']]
            amt=sum(int(v[f'npu{j}_tiles']) for j in range(2))
            require(int(q['delta_tiles'])==a['tiles']-amt and int(q['low_delta'])==a['low']-int(v['low_slices']))
            eq(q['throughput_ratio'],a['tiles']/amt)
    table=indexed(load('43D/equivalence.csv'),'case')
    calc=indexed(load(OUT/'43D/单一停止点与等宽对照.csv'),'case')
    require(table.keys()==calc.keys())
    for k,z in table.items():
        require(z['reference']==calc[k]['reference'] and z['width_us']==calc[k]['width'] and z['segments']=='400')
        require(all(int(z[f])==0 for f in ('native_diff_slices','cpu_diff_slices','device_diff_slices','hard_diff_points','dram_diff_rows')))
        require(all(z[f]=='1' for f in ('decisions_match','switches_match','endpoints_match','same_schedule')))
    print('Matched 4.3D all 24 schedule hashes, aliases, historical references, residual clocks, costs and widths.')
