"""Real changed-width grants and program markers. Only reads the measurement files."""
from deriveF import *
from collections import Counter,defaultdict
from statistics import median
from itertools import groupby
import argparse
E=30000000000
def markers(c):
    if not c.cpu2_program.startswith('T'):return []
    return list(csv.DictReader(open(official(c)/'cpu2_phase.tsv'),delimiter='\t'))
def observed(c):
    def source(x):
        with open_raw(official(c),x+'.jsonl') as f:return [json.loads(r) for r in f]
    v=source('width_witness')
    returns={t:(old,new,p,q) for t,old,new,p,q in v}
    assert len(v)==len(returns)
    records=source('edges')
    ex=csv_rows(output(c)/'execution.csv')
    assert len(records)==10001 and all(int(t)==4*i for i,(t,*_) in enumerate(records))
    changes=[]
    for i,r in enumerate(ex):
        a,b=int(ex[i-1]['width']) if i else 0,int(r['width'])
        if a==b:continue
        start=i*100;found=None
        for k in range(25*i,25*i+25):
            t,z,mask,*_=records[k]; nxt=records[k+1][1]
            if min(a,b)<=t%20<max(a,b):
                who=(t//20)%2
                assert mask==(1<<who if b>a else 0)
                if nxt[10+who]>z[10+who]:
                    found=k,who;break
        assert bool(found)==(start in returns),(c.name,i)
        slot=cpu=delta=cell=result=''
        if found:
            k,cpu=found;cell,z,*_=records[k];nl=records[k+1][1]
            old,new,p,q=returns.pop(start)
            slot=q[0]; delta=slot-(E+start*US)
            assert (old,new)==(a,b) and E+cell*US<slot<=E+(cell+4)*US
            assert p[4]==slot and slot%40000==0 and p[1]==q[1]==records[k][2]
            assert q[6]-p[6]==1 and p[10+cpu]==z[10+cpu] and q[10+cpu]-p[10+cpu]==1
            assert q[6]<=nl[6] and q[10+cpu]<=nl[10+cpu] and q[4]==slot+40000
            assert q[14+cpu]-p[14+cpu]==int(a<b) and q[18+cpu]-p[18+cpu]==int(a>b)
            result='blocked' if b>a else 'released'
        changes.append(dict(case=c.name,j=i+1,decision_us=start,old=a,new=b,cell_us=cell,unit=cpu,first_ps=slot,lag_ps=delta,evidence=result or 'none'))
    assert not returns
    return changes
def spans(c,changes):
    # Decisions are at the left of an action window. Endpoint measurements remain right-closed.
    marks=markers(c)
    if not marks:return []
    by_t={r['decision_us']:r for r in changes}
    cmds=csv_rows(output(c)/'execution.csv')
    events=[]
    for ix,m in enumerate(marks[1:],1):
        t0=int(m['actual_tick']);state=m['state'];enter=state=='chase'
        stop=int(marks[ix+1]['actual_tick']) if ix+1<len(marks) else E+40000*US
        prior=(t0-E-1)//(100*US)
        prev=int(cmds[prior]['width'])
        seq=[r for r in cmds if t0<=int(r['decision_tick'])<stop]
        def both(r):return int(r['matched'])&5==5
        def ms(r):return int(r['decision_tick'])
        def desired(w):return (w==12)==enter
        actual=[r for r in seq if desired(int(r['width']))]
        already=desired(prev)
        ch=[r for r in seq if int(r['width_change'])]
        hit=next(iter(actual),None)
        decision=ms(hit) if hit and not already else ''
        proof=by_t.get((decision-E)//US) if decision else None
        if decision:assert proof
        eff=proof['first_ps'] if proof else ''
        if already:status='already'
        elif not hit:
            if not seq:status='no_boundary'
            elif enter and any(int(r['dense']) for r in seq):status='dense_first'
            elif all(int(r['p_valid'])==0 for r in seq):status='missing'
            else:status='missed'
        elif not eff:status='no_witness'
        elif eff>=stop:status='after_end'
        else:status='observed'
        events.append(dict(case=c.name,index=ix,state=state,target_ps=m['target_tick'],marker_ps=t0,phase_end_ps=stop,
          jitter_ps=t0-int(m['target_tick']),before=prev,decision_ps=decision,witness_ps=eff,decision_lag_ps=decision-t0 if decision else '',
          effect_lag_ps=eff-t0 if eff else '',decision_to_grant_ps=eff-decision if eff else '',previous_width=proof['old'] if proof else '',new_width=proof['new'] if proof else '',
          npu=proof['unit'] if proof else '',evidence=proof['evidence'] if proof else '',state_at_decision=hit['matched'] if hit else '',
          opportunities=len(seq),matched02=sum(map(both,seq)),first_matched_ps=next((ms(r) for r in seq if both(r)),''),
          dense_decisions=sum(bool(int(r['dense'])) for r in seq),middle=sum(int(r['width'])==12 for r in seq),switches=len(ch),
          reversals=sum(not desired(int(r['width'])) for r in ch if (already or (decision and ms(r)>decision))),
          initial_overlap=int(t0<E+500*US),status=status))
    return events
def aggregate(events):
    agg=[]
    for case in dict.fromkeys(r['case'] for r in events):
        for direction in ('chase','compute'):
            a=[r for r in events if r['case']==case and r['state']==direction]
            count=Counter(x['status'] for x in a)
            row=dict(case=case,direction=direction,n=len(a),**{k:count[k] for k in ('observed','already','dense_first','missing','missed','no_boundary','no_witness','after_end')},
                 wrong_back=sum(x['reversals'] for x in a),max_jitter_ps=max(x['jitter_ps'] for x in a))
            for field in ('decision_lag_ps','effect_lag_ps','decision_to_grant_ps'):
                vals=[q[field] for q in a if q['status']=='observed']
                for name,fun in [('min',min),('med',median),('max',max)]:row[name+'_'+field]=fun(vals) if vals else 'NA'
            agg.append(row)
    return agg
def runcheck(path):
    mark=[];shifts=[];events=[]
    for c in mains():
        mark.extend([dict(case=c.name,**r) for r in markers(c)])
        if c.role!='Multi12':continue
        ch=observed(c);shifts+=ch
        events+=spans(c,ch)
    for name,r in [('cpu2_markers',mark),('width_witness',shifts),('transitions',events),('latency',aggregate(events))]:
        table(path/(name+'.csv'),r)
        print(name,len(r))
if __name__=='__main__':runcheck(Path('tables'))
