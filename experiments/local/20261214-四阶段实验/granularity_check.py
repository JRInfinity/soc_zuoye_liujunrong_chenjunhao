"""Same compute tail, different first eligible output. Pair within each duration."""
from itertools import product
from auditlib import keyed,read,write,check_run,check_transport,eq,tiles,gap,passed,sha
from stage1_check import PHASES,R,G
from stage3_check import same_measure,C1,C2
from stage4a_check import pair
from feedback_check import audit,unpack
from npu_reference import PROFILES
from auditlib import ROOT,DATA
from pathlib import PurePosixPath

BL,ROW='block','row'


def dependencies():
    paths=keyed('gran_dependencies.csv',('path',))
    binaries=keyed('reference/binary_sha256.csv',('artifact',))
    out=[]
    matrix={}
    by_name={'delivery.csv':'s4c_build.csv','functional_tiles.csv':'s4c_functional.csv',
             'all_rows.csv':'s4c_all_rows.csv','slot_reuse.csv':'s4c_reuse.csv','negative_check.csv':'s4c_invalid.csv'}
    for k,r in paths.items():
        name=PurePosixPath(k).name
        if name in by_name:
            file=DATA/by_name[name]
            raw=file.read_text(encoding='utf-8').replace('\n','\r\n').encode('utf-8')
            encoding='restore_CRLF'
        elif name in ('streaming.S','pointer_chase.S'):
            file=ROOT/'inputs'/name
            raw=file.read_bytes()
            encoding='raw'
        elif name in ('pointer_chase','streaming'):
            assert binaries[name]['sha256']==r['sha256']
            continue
        elif name in ('matrices.in.bin','matrices1.in.bin'):
            assert int(r['bytes'])==768
            matrix.setdefault(name,[]).append(r['sha256'])
            continue
        else:continue
        assert len(raw)==int(r['bytes']) and sha(raw)==r['sha256'],name
        out.append(dict(desktop=k,review_file=file.relative_to(ROOT).as_posix(),conversion=encoding,
                        bytes=len(raw),sha256=sha(raw)))
    assert len(out)==7 and len(paths)==48
    assert len(matrix)==2 and all(len(x)==2 and x[0]==x[1] for x in matrix.values())
    write('gran_source_check.csv',out)


def check_device(r,a,q,i):
    """Counts with different event clocks are kept apart, even when their totals coincide."""
    def count(tag):
        return int(q[tag])
    def time(event,events):
        assert count(event)>=0 and events>0
        return round(count(event)/(1000*events),9)
    dev='npu'+str(i)
    assert q['device']==dev and q['case']==r['case']
    z=count('blocks')
    assert z==int(r[dev+'_tiles'])
    x,y,m,h,w=map(count,('selected_reads','selected_rows','ready_rows','accepted_rows','responded_rows'))
    hold0,hold1=map(count,('retained_start','retained_end'))
    flight0,flight1=map(count,('in_flight_start','in_flight_end'))
    assert min(x,y,m,h,w,z)>0
    assert x+y==int(a[dev+'_requests']) and x+y-20*z==count('unfinished_delta')==int(a[dev+'_unfinished_credit_delta'])
    assert max(abs(m-16*z),abs(y-16*z),abs(w-16*z),abs(m-y),abs(y-w),abs(m-w))<=32
    assert abs(x-4*z)<=16 and abs(y-h)<=1
    assert hold0 in (0,1) and hold1 in (0,1) and min(flight0,flight1)>=0 and max(flight0,flight1)<=8
    assert count('rejected')-count('retries')==hold1-hold0 and min(count('rejected'),count('retries'))>=0
    # Each NPU can retain just one pending request per boundary. Read and write backlogs share the cap.
    assert -hold0<=y-h<=hold1 and -flight0<=h-w<=flight1
    early,lead=map(count,('early_writes','early_lead_ps'))
    top={256:240,47:15}[int(r['cycles'])] if r['granularity']==ROW else 0
    assert 0<=early<=y and early<=lead<=1000*top*early
    if r['granularity']==BL:assert early==lead==0 and m%16==0
    return dict(case=r['case'],device=dev,cycles=r['cycles'],granularity=r['granularity'],phase=r['phase'],
        policy=r['policy'],mode=r['mode'],blocks=z,selected_writes=y,early_selections=early,
        early_pct=round(100*early/y,9),lead_per_early_ns=round(lead/(1000*early),9) if early else '',
        ready_to_select_ns=time('ready_to_select_ps',y),select_to_accept_ns=time('select_to_accept_ps',h),
        accept_to_response_ns=time('accept_to_response_ps',w),x_delta=x-4*z,ready_delta=m-16*z,selected_delta=y-16*z,
        responded_delta=w-16*z,held_write_delta=y-h,inflight_write_delta=h-w)


def first_change(x,y):
    (p,s,u),(q,t,v)=unpack(x),unpack(y)
    def first(a,b):
        return next((j for j,(a1,b1) in enumerate(zip(a,b,strict=True),1) if a1!=b1),'')
    flags=first(s,t)
    per=first(p,q)
    if per:assert flags and flags<per
    return dict(block=x['case'],row=y['case'],first_new_cpu=first(u,v),first_new_action=flags,
                first_new_period=per,changed_periods=sum(a!=b for a,b in zip(p,q,strict=True)),
                changed_flags=sum(a!=b for a,b in zip(s,t,strict=True)))


def explain(d,proof,act,replay):
    rows=[]
    for c,ph,p in product(PROFILES,PHASES,(R,G)):
        x=d[c,BL,ph,p,C1]
        u=d[c,ROW,ph,p,'replay']
        y=d[c,ROW,ph,p,C1]
        # The fixed-tape term includes the effect of using the same granularity during warm-up.
        q=replay[u['case']]
        r=dict(cycles=c,phase=ph,policy=p,block=x['case'],row_replay=u['case'],row=y['case'],
               all_pass=int(all(map(passed,(x,u,y)))),same_media_start=q['same_media_start'],same_npu_start=q['same_npu_start'])
        def early(h):
            return sum(int(act[h['case'],'npu'+str(i)]['early_writes']) for i in range(2))
        def col(k):return lambda h:int(h[k])
        def media(h):
            return sum(int(proof[h['case']][k+'_requests']) for k in ('isp','display'))
        funcs=dict(slots=col('slots'),total=tiles,npu0=col('npu0_tiles'),npu1=col('npu1_tiles'),gap_us=gap,
                   cpu_pp=lambda h:100*float(h['min_ipc']),low=col('low_slices'),early=early,media=media)
        for key,f in funcs.items():
            a,b,g=map(f,(x,u,y))
            fix,feedback,total=round(b-a,8),round(g-b,8),round(g-a,8)
            eq(fix+feedback,total,tol=2e-8)
            r.update({key+'_fixed':fix,key+'_retiming':feedback,key+'_live':total})
        assert r['slots_fixed']==0 and r['early_fixed']>=0 and r['early_live']>=0
        assert r['total_fixed']==r['npu0_fixed']+r['npu1_fixed']
        rows.append(r)
    write('gran_path.csv',rows)


def analyze():
    dependencies()
    rows=read('gran_results.csv')
    d={(int(r['cycles']),r['granularity'],r['phase'],r['policy'],r['mode']):r for r in rows}
    ref=keyed('s3_results.csv',('phase','policy','mode'))
    old=keyed('s3_tracks.csv',('phase','policy','mode'))
    tracks=keyed('gran_tracks.csv')
    proof=keyed('gran_conservation.csv')
    act=keyed('gran_activity.csv',('case','device'))
    replay_check=keyed('gran_replay.csv')
    match=keyed('gran_regression.csv')
    assert len(replay_check)==16 and len(match)==8
    live=set(product(PROFILES,(BL,ROW),PHASES,(R,G),(C1,C2)))
    replay_grans=(BL,ROW)
    replay=set(product(PROFILES,replay_grans,PHASES,(R,G),('replay',)))
    assert set(d)==live|replay and len(rows)==len(d)==len(proof)==48 and len(act)==96
    assert len(live)==len(tracks)==32
    receipt,=read('gran_receipts.csv')
    assert [int(receipt[k]) for k in ('results_partial','closed','legacy_receipts','replay_receipts','npu_rows')]==[48,32,8,16,96]
    counts=[]
    comparisons=[]
    conditional=[]
    response=[]
    balance=[]
    all_steps=[]
    timings=[]
    divergence=[]
    tapes=[]
    for (c,v,ph,p,m),r in d.items():
        check_run(r)
        label=r['case']
        assert r['warmup']=='native'
        assert int(r['slowest_core'])==min(range(4),key=lambda i:float(r[f'cpu{i}_ratio']))
        for k in ('phase','policy','mode','granularity','cycles','warmup'):
            if k in proof[label]:assert r[k]==proof[label][k]
        balance.append(check_transport(r,proof[label],2754,2754))
        for i in range(2):timings.append(check_device(r,proof[label],act[label,'npu'+str(i)],i))
        if m=='replay':
            source=d[c,BL,ph,p,C1]
            assert r['slots']==source['slots'] and r['pre_slots']==source['pre_slots']
            raw=','.join(map(str,unpack(tracks[source['case']])[0])).encode('ascii')
            tapes.append(dict(case=label,original_case=source['case'],sha256=sha(raw),slots=r['slots']))
            hit=replay_check[label]
            assert hit['source']==source['case'] and hit['tape_sha256']==sha(raw) and int(hit['slices'])==340
            assert hit['slots']==r['slots'] and int(hit['grant_delta'])==int(r['grants'])-int(source['grants'])
            for k in ('same_start_tick','same_periods','same_slots_each_slice'):assert hit[k]=='1'
            for k in ('phase','policy','granularity','cycles'):assert hit[k]==r[k]
            assert int(proof[label]['final_period'])==unpack(tracks[source['case']])[0][-1]
            if v==BL:
                same_measure(source,r)
                assert all(hit[k]=='1' for k in ('same_operational_counters','same_endpoint_states','same_npu_start','same_media_start'))
                assert int(hit['sim_stat_values'])>340*63 and int(hit['terminal_cleanup_fields'])>=0
                for k in hit:
                    if k.endswith('_delta'):assert int(hit[k])==0
                for i in range(2):
                    left,right=(act[k,'npu'+str(i)] for k in (source['case'],label))
                    for field in left.keys()-{'case'}:assert left[field]==right[field],(label,field)
            else:
                assert hit['same_npu_start']==hit['same_media_start']==('1' if c==47 else '0')
        else:
            count,steps=audit(tracks[label],r,confirm=1 if m==C1 else 2)
            for k,j in [('applied_up','applied_up'),('filtered_up','held_up'),('up_signals','up_requests'),
                        ('upper_clamped','at_cap_up')]:
                if r.get(k):assert int(r[k])==count[j]
            all_steps.extend(steps)
            counts.append(dict(case=label,**count))
            assert count['last_flag']==proof[label]['final_signal'] and count['last_period']==int(proof[label]['final_period'])
            assert int(proof[label]['final_decision_without_next_slice'])==count['last_requested_period']
            if c==256 and v==BL:
                same_measure(ref[ph,p,m],r)
                assert unpack(tracks[label])==unpack(old[ph,p,m])
                q=match[label]
                assert q['reference']==ref[ph,p,m]['case'] and q['legacy_fields']=='63'
                assert int(q['matched_slices'])==int(q['stat_dumps'])==340 and int(q['sim_stat_values'])>340*63
                assert all(q[k]=='1' for k in ('feedback_exact','delivery_exact','endpoints_exact','match'))
                for k in ('phase','policy','mode','granularity','cycles'):assert q[k]==r[k]
    for c,ph,p in product(PROFILES,PHASES,(R,G)):
        for m in (C1,C2,'replay'):
            x=d[c,BL,ph,p,m]
            y=d[c,ROW,ph,p,m]
            comparisons.append(dict(cycles=c,phase=ph,policy=p,mode=m,**pair(x,y)))
            if c==47:
                same_measure(x,y)
                if m!='replay':assert unpack(tracks[x['case']])==unpack(tracks[y['case']])
                for i in range(2):
                    vx,vy=(act[t['case'],'npu'+str(i)] for t in (x,y))
                    for field in vx.keys()-{'case','ready_to_select_ps','eligible_to_select_ps'}:
                        assert vx[field]==vy[field],(x['case'],field)
            if m!='replay':
                divergence.append(dict(cycles=c,phase=ph,policy=p,mode=m,
                    **first_change(tracks[x['case']],tracks[y['case']])))
        for v in (BL,ROW):
            response.append(dict(cycles=c,phase=ph,policy=p,granularity=v,**pair(d[c,v,ph,p,C1],d[c,v,ph,p,C2])))
    for c,ph,v,m in product(PROFILES,PHASES,(BL,ROW),(C1,C2)):
        conditional.append(dict(cycles=c,phase=ph,granularity=v,mode=m,**pair(d[c,v,ph,R,m],d[c,v,ph,G,m])))
    assert len(all_steps)==10880 and len(comparisons)==24
    assert sum(r['selected_writes'] for r in timings if r['granularity']==ROW)==6846544
    assert sum(r['early_selections'] for r in timings)==0
    write('gran_accounting.csv',balance)
    write('gran_per_device.csv',timings)
    write('gran_first_change.csv',divergence)
    write('gran_tape_hash.csv',tapes)
    write('gran_counts.csv',counts)
    write('gran_steps.csv',all_steps)
    write('gran_block_vs_row.csv',comparisons)
    write('gran_G_vs_RT.csv',conditional)
    write('gran_C2_vs_C1.csv',response)
    explain(d,proof,act,replay_check)
    print("Granularity",len(d),"of which",len(replay),"replays. Passes",sum(map(passed,d.values())))
    return d

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    analyze()
