"""Audit the controller's input classification and actions one slice at a time."""
from collections import Counter
from itertools import groupby
from auditlib import eq,read,keyed,write
from reference_check import decision,slots_by_slice


def unpack(t,n=340):
    p=list(map(int,t['periods'].split('|')))
    flags=t['feedback']
    cores=t['worst_cores']
    assert len(p)==len(cores)==len(flags)==n and set(cores)<=set('0123') and set(flags)<=set('UDH')
    assert p[0]==24 and all(x%4==0 for x in p)
    return p,flags,cores


def audit(t,r,n=340,cap=68,confirm=1,stream=(1,3)):
    p,flags,cores=unpack(t,n)
    slots=slots_by_slice(p)
    assert min(p)>=8 and max(p)<=cap and sum(slots)==int(r['slots'])
    if r.get('pre_slots'):assert sum(slots[:n//2])==int(r['pre_slots'])
    runs=[len(list(g)) for f,g in groupby(flags) if f=='U']
    inc,dec,clipped,held,eligible=Counter(),0,0,0,0
    entries=[]
    for i,(period,flag,core) in enumerate(zip(p,flags,cores,strict=True)):
        next_period=decision(period,flag,flags[i-1] if i else None,cap,confirm)
        up=flag=='U' and (confirm==1 or (i>0 and flags[i-1]=='U'))
        eligible+=up
        clipped+=int(up and period==cap)
        held+=int(flag=='U' and not up)
        if i<n-1:
            assert next_period==p[i+1],(r["case"],i+1,period,flag,next_period,p[i+1])
            if next_period>period:inc[int(core)]+=1
            if next_period<period:dec+=1
        entries.append(dict(case=r['case'],slice=i+1,period=period,slots=slots[i],flag=flag,cpu=core,
                            request=next_period,applied_delta=next_period-period if i<n-1 else ''))
    assert p[-1]==p[0]+4*(sum(inc.values())-dec)
    counts=dict(up_requests=flags.count("U"),up_bursts=len(runs),isolated_bursts=runs.count(1),
                eligible_up=eligible,held_up=held,at_cap_up=clipped,applied_up=sum(inc.values()),applied_down=dec,
                **{f"up{i}":inc[i] for i in range(4)},stream_up=sum(inc[i] for i in stream),
                last_period=p[-1],last_flag=flags[-1],last_requested_period=next_period)
    for k,v in counts.items():
        if k in r and r[k]!="":
            if k=="last_flag":assert r[k]==v
            else:eq(r[k],v)
    return counts,entries


def first_diff(a,b):
    pa,pb=unpack(a)[0],unpack(b)[0]
    # A divergence at zero-based index j is caused by the decision at one-based slice j.
    j=next((j for j,(x,y) in enumerate(zip(pa,pb,strict=True)) if x!=y),None)
    if j is None:return dict(decision_at_slice='',at_us='',new_rt='',new_g='')
    assert j>0
    return dict(decision_at_slice=j,at_us=100*j,new_rt=pa[j],new_g=pb[j])
