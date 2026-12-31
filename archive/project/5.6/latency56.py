"""Tick-exact comparison of independently recovered effects and recovery."""
from pathlib import Path
from native_support import csv_rows,table
from decimal import Decimal as D
from statistics import median
from collections import Counter
import sys
r=Path(__file__).resolve().parent
def check(group):
    out=r/'stages'/group
    if not (out/'transitions.csv').exists():return
    doc=csv_rows(out/'transitions.csv')
    result=[]; timeline=[]
    for c in csv_rows(out/'summary.csv'):
        case=c['case']
        rows=[u for u in doc if u['case']==case]
        if not rows:continue
        rev=r/'review'/'output'/case/Path(c['run']).name/'transition.csv'
        import json
        rev=(r/'review'/json.loads((rev.parent/'audit.json').read_text())['window_table']).parent/rev.name
        checks=csv_rows(rev);assert len(rows)==len(checks)==2
        for u,v in zip(rows,checks):
            a={}
            if group=='B':
                # The reviewer reserves t1/t2 for online choices. Verify scheduled edges against its raw event series.
                w=csv_rows(rev.parent/'windows.csv')
                target=int(u['to_state']!='B')
                start=int(v['t0']);end=next((int(y['t0']) for y in checks if int(y['t0'])>start),70000000000)
                old=int(next(o['gate_on'] for o in w if int(o['begin_tick'])<start<=int(o['end_tick'])))
                j=next((j for j,y in enumerate(w) if start<=int(y['begin_tick'])<end and int(y['gate_on'])==target),None)
                if old!=target and j is not None:
                    v['t1']=w[j]['begin_tick'];v['t2']=w[j]['first_block_tick' if target else 'first_release_tick']
                    v['already_recovered_before_effect']=int(bool(v['t3'] and v['t2'] and int(v['t3'])<int(v['t2'])))
            for i in range(4):
                t='t'+str(i)
                val=u[t+'_us']
                a[t]=str(int(D(val)*1000000)+int(c['epoch_ms'])*1000000000) if val else ''
                assert a[t]==v[t],(case,t,a[t],v[t])
            assert u['phase_low']==v['phase_low'] and u['first10_low']==v['first10_low'],(case,u,v)
            assert int(u['early_recovery'] or 0)==int(v['already_recovered_before_effect'])
            timeline.append(dict(case=case,event=u['event'],**a,phase_low=u['phase_low'],errors=0))
    table(out/'time_checks.csv',timeline)
    if group!='D':return
    sums={x['case']:x for x in csv_rows(out/'summary.csv')}
    for role in ('P40','PS40'):
        for before in ('B','H0'):
            for phase in ('all','50','180'):
                rows=[u for u in doc if u['from_state']==before and u['role']==role and (phase=='all' or sums[u['case']]['first1_us']==phase)]
                assert len(rows)==(16 if phase=='all' else 8)
                cnt=Counter(u['gate_status'] for u in rows)
                s=dict(role=role,direction=before+'-to-'+rows[0]['to_state'],first1_us=phase,n=len(rows),effects=cnt['effect'],already=cnt['already'],missed=cnt['missed'],no_effect=cnt['no_effect'],wrong_flips=sum(int(u['wrong_changes']) for u in rows),recovered=sum(u['recovery']=='recovered' for u in rows),before_t2=sum(int(u['early_recovery'] or 0) for u in rows),no_low=sum(u['recovery']=='no_low' for u in rows),not_recovered=sum(u['recovery']=='unrecovered' for u in rows))
                assert sum(s[k] for k in ('effects','already','missed','no_effect'))==len(rows)
                for name,k in [('marker','delay_us'),('t1_t0','detect_us'),('t2_t1','effect_us'),('t2_t0','total_effect_us'),('t3_t0','recovery_us')]:
                    ds=[D(u[k]) for u in rows if u[k]]
                    for stat,f in [('min',min),('median',median),('max',max)]:s[name+'_'+stat+'_us']=f(ds) if ds else 'NA'
                result.append(s)
    table(out/'latency.csv',result)
if __name__=='__main__':
    for g in sys.argv[1]:check(g)
