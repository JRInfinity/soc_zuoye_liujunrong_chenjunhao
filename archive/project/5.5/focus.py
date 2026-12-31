"""Offline phase detail only. Not accessible by the simulation process."""
from pathlib import Path
import csv,json,itertools,sys,collections,statistics
from verify import rows,js,R,US,BASE,lines
from native_support import table
from fractions import Fraction as Q

def main(folder):
    events=rows(folder/'transitions.csv')
    summary={r['case']:r for r in rows(folder/'summary.csv')}
    timeline=collections.defaultdict(list)
    for x in rows(folder/'timeline.csv'):timeline[x['case']].append(x)
    direction=collections.defaultdict(list)
    for e in events:
        a=summary[e['case']]
        direction[(a['group'],a['role'],e['from_state']+'-'+e['to_state'])].append(e)
    d=[]
    for (group,role,which),s in direction.items():
        def count(key,c):return sum(r[key]==c for r in s)
        q=dict(group=group,role=role,direction=which,n=len(s))
        q.update({key:count('gate_status',key) for key in ('same','U','already','locked','effect','no_effect','missed')})
        q.update({key:count('recovery',key) for key in ('no_low','unrecovered','recovered')})
        for key in ['first10_low','stable_low','phase_low','changes','wrong_changes','old_selected_after','queued_before','service_tail']:
            q[key]=sum(int(x[key]) for x in s)
        for key in ['delay_us','detect_us','effect_us','recovery_us']:
            data=[float(x[key]) for x in s if x[key]!='']
            for f in [min,max,statistics.median]:
                q[key+'_'+f.__name__]=f(data) if data else ''
        d.append(q)
    table(folder/'direction.csv',d)
    cross=[];teacher=[];reconcile=[]
    for case,a in summary.items():
        yy=timeline[case];r=R/a['run']
        aa=R/'analysis'/case/r.name
        # Verify all measured controller inputs and resulting decisions cover the active phase.
        raw=lines(aa/'observed.jsonl.gz')
        marks=[x for x in events if x['case']==case]
        b=lines(r/'bank_decisions.jsonl')
        for event in marks:
            time=int(event['t0_ps'])
            begin=int(event['marker_window'])
            measure=[v for v in yy if int(v['phase'])==int(event['event'])+1]
            seen=0
            for v in measure:
                if int(v['gate'])!=int(event['to_state']!='B'):seen+=1
                else:break
            for v in yy[max(0,begin-3):min(400,begin+10)]:
                j=int(v['j'])
                obs=b[j-6]
                assert obs['j']==j and obs['P']==v['P_exact']
                col=[n for n in obs['vectors'][0]]
                dominant='|'.join('cpu'+str(i)+'_npu'+str(m) for i,l in enumerate(obs['R']) for m,f in enumerate(l) if f==obs['P'])
                sig=obs['P']
                cross.append(dict(case=case,event=event['event'],j=j,offset_from_marker_us=round((BASE+int(v['begin_us'])*US-time)/US,6),
                    at=v['begin_us'],end=v['end_us'],P=sig,lead=dominant,CPU0_B0_5windows=col[0],CPU0_B1_5windows=col[1],CPU0_all=sum(col),
                    gate=v['gate'],blocked=v['blocked'],period=v['period'],mask=v['mask'],low=v['low'],cpu0_ratio=v['ipc0'],
                    worst=min(float(v['ipc'+str(i)]) for i in range(4)),tiles=int(v['tiles0'])+int(v['tiles1'])))
            reconcile.append(dict(case=case,event=event['event'],mismatch_initial_windows=seen,
                marker_delay_us=event['delay_us'],new_select_delay_ps=int(event['first_select'])-time,
                old_selected_after=event['old_selected_after'],queued_before=event['queued_before'],
                old_after_delay_ps=int(event['last_old_after'])-time if event['last_old_after'] else '',
                tail=event['service_tail'],first_pa=event['first_pa'],first_idx=event['first_idx'],first_row=event['row'],first_bank=event['bank']))
        # first service of initially cold chain has no pre-t0 attribution implied
        for v in cross[-26:]:
            if v['case']=='M-B-H0-P40' and v['event']=='1' and 100<=v['j']<=111:teacher.append(v)
    table(folder/'decision_neighborhood.csv',cross)
    table(folder/'service_at_marks.csv',reconcile)
    table(folder/'lesson.csv',teacher)
    control=[]
    for case,a in summary.items():
        if a['role']!='Once40':continue
        peer=a['scenario']+('-F40' if a['scenario'].split('-')[1]=='B' else '-RR40')
        if peer not in summary:continue
        b=summary[peer]
        def get(y):
            return lines(R/'analysis'/y['case']/Path(y['run']).name/'observed.jsonl.gz')
        left,right=get(a),get(b)
        bad=[i for i,(p,q) in enumerate(zip(left,right,strict=True)) if p!=q]
        early=[x for x in timeline[case][:5]]
        other=[x for x in timeline[peer][:5]]
        keys=[i+1 for i,(p,q) in enumerate(zip(timeline[case],timeline[peer],strict=True)) if p['gate']!=q['gate']]
        if not keys:assert not bad
        control.append(dict(once=case,peer=peer,different_gates=len(keys),different_snapshots=len(bad),first_difference=bad[0] if bad else '',same_after500=int(all(i<=5 for i in keys)),
            once_blocked_first500=sum(int(x['blocked']) for x in early),peer_blocked_first500=sum(int(x['blocked']) for x in other),
            delta_tiles=int(a['tiles'])-int(b['tiles']),delta_low=int(a['low_slices'])-int(b['low_slices'])))
    table(folder/'static_comparison.csv',control)
    print('roles',len(summary),'events',len(reconcile),'direction cells',len(d),'decision neighborhoods',len(cross),'startup checks',len(control))
if __name__=='__main__':main(R/'interim'/sys.argv[1] if len(sys.argv)>1 else R)
