"""5.3A evidence tables. No diagnostic signal is fed to the prediction score."""
from common import *
from prepare import cal_n,cal_w,score
def details(rows,signals,leaders,split,y,y1,dest):
    from study import above, matrix
    own=[];overlap=[];offsets=[];mis=[];cross=[];episodes=[]
    methods={n:above(signals[n],112) for n in ['m32','cpu0','cpu1','cpu2','cpu3','pointer32','stream32']}
    for key,mask in [('cpu0',1),('cpu1',2),('cpu2',4),('cpu3',8),('pointer32',5),('stream32',10)]:
        now=[int(bool(r['mask']&mask)) for r in rows]
        future=[int(bool(r['next_mask']&mask)) if r['idx']<400 else NA for r in rows]
        for (level,group),qs in split.items():
            if level not in ('total','hz','timing','input','case'):continue
            for what in ('same','next','onset'):
                ids=qs[what] if what!='onset' else [z for z in qs['next'] if not now[z]]
                own.append(matrix(dict(level=level,group=group,task=what,signal=key,target='own_mask'),ids,
                              now if what=='same' else future,methods[key]))
    for (level,group),qs in split.items():
        if level not in ('total','hz','timing','input','case'):continue
        for where in ('same','next','onset'):
            ids=qs[where]
            for i in ('all',0,1,2,3,'pointer','stream'):
                def match(k):
                    c=leaders['m32'][k]
                    return c is not None and (i=='all' or c==i or i=='pointer' and c%2==0 or i=='stream' and c%2==1)
                chosen=[k for k in ids if match(k)]
                counts=Counter()
                for k in chosen:
                    r=rows[k]; v=r['mask' if where=='same' else 'next_mask']
                    win=1<<r['leader'];same=int(bool(win&v));low=int(bool(v));alarm=r['alarm']
                    counts.update(dict(low=low,overlap=same,alarms=alarm,true_alarm=low*alarm,alarm_overlap=same*alarm,
                         alarm_other=(low-same)*alarm,early_lead=int(r['cpu%d_cross'%r['leader']]>0)))
                overlap.append(dict(level=level,group=group,task=where,leader=i,windows=len(chosen),
                    **{a:counts[a] for a in ('low','overlap','alarms','true_alarm','alarm_overlap','alarm_other','early_lead')},
                    hit_same_core_share=rate(counts['alarm_overlap'],counts['true_alarm']),leader_low_share=rate(counts['overlap'],counts['low'])))
        for i in range(4):
            p=f'cpu{i}_'
            sums=Counter()
            for k in qs['same']:
                r=rows[k];n=r[p+'targets'];v=r[p+'wait'];cx=r[p+'cross'];cw=r[p+'cross_wait']
                sums.update(dict(targets=n,wait=v,early=cx,early_wait=cw,windows_with_early=int(cx>0),
                  early_over_half=int(v>0 and 2*cw>v),no_targets=int(n==0),below32=int(n<32),
                  native_mismatch=int(n!=r[p+'miss']),valid=int(n>=32),alert=int(methods['cpu%d'%i][k]==1),
                  missed_own_low=int(n<32 and bool(r['mask']&(1<<i)))))
            cross.append(dict(level=level,group=group,cpu=i,total=len(qs['same']),**sums,early_target_share=rate(sums['early'],sums['targets']),
                          early_wait_share=rate(sums['early_wait'],sums['wait'])))
            if level=='case':continue
            for kind in ('mixed','U'):
                pp=('u_' if kind=='U' else '')+p
                phases=defaultdict(list)
                for k in qs['same']:phases[rows[k][pp+'phase']].append(k)
                for phase,idx in phases.items():
                    # U rows in aggregated groups are counted once per unique input and time, not once for each fixed mode.
                    if kind=='U':
                        indices={}
                        for k in idx:indices[(rows[k]['base_case'],rows[k]['idx'])]=k
                        idx=list(indices.values())
                    n=sum(rows[k][pp+'targets'] for k in idx)
                    w=sum(rows[k][pp+'wait'] for k in idx)
                    offsets.append(dict(level=level,group=group,workload=kind,cpu=i,phase=phase,count=len(idx),targets=n,wait=w,
                                     mean_ps=rate(w,n),reference_ps=cal_w[i]/cal_n[i],ratio=rate(w*cal_n[i],n*cal_w[i]),
                                     valid=sum(rows[k][pp+'targets']>=32 for k in idx),empty=sum(rows[k][pp+'targets']==0 for k in idx)))
        if level=='case':
            for event in ('FN_onset','FP_stable','TP_onset'):
                found=[k for k in qs['onset'] if (rows[k]['alarm'],y1[k])=={'FN_onset':(0,1),'FP_stable':(1,0),'TP_onset':(1,1)}[event]]
                if not found:continue
                z=found[0]; e=rows[z]
                for kk in range(max(z-e['idx']+1,z-2),min(z+401-e['idx'],z+4)):
                    r=rows[kk];assert r['case']==group
                    mis.append(dict(case=group,event=event,occurrences=len(found),decision_idx=e['idx'],delta=kk-z,
                        **{field:r[field] for field in ('idx','begin_tick','end_tick','score','leader','valid_mask','alarm','mask','next_mask',
                            'cpu0_ratio','cpu1_ratio','cpu2_ratio','cpu3_ratio','cpu1_phase','cpu3_phase')}))
        ids=qs['next']
        for tag,target in [('new',qs['onset']),('continuing',qs['persistent']),('all',ids)]:
            counts=Counter()
            for k in target:
                r=rows[k];fl=r['alarm'];hit=y1[k]
                counts.update(dict(low=hit,alarms=int(fl==1),hits=hit*int(fl==1),no_signal=int(fl==NA),
                    transition_both=int(r['cpu1_phase']=='mixed' and r['cpu3_phase']=='mixed'),transition_any=int('mixed' in (r['cpu1_phase'],r['cpu3_phase']))))
            episodes.append(dict(level=level,group=group,current=tag,n=len(target),**{k:counts[k] for k in ['low','alarms','hits','no_signal','transition_both','transition_any']},
                         base_rate=rate(counts['low'],len(target)),precision=rate(counts['hits'],counts['alarms']),recall=rate(counts['hits'],counts['low'])))
    write(dest/'own_core.csv',own);write(dest/'leader_overlap.csv',overlap)
    write(dest/'phase_offsets.csv',offsets);write(dest/'cross_window.csv',cross)
    write(dest/'first_events.csv',mis);write(dest/'episodes.csv',episodes)
    print('PASS: overlap, phase bias, early receipts and real misclassification neighborhoods')
