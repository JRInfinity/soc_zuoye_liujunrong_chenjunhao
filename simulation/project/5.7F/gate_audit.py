"""Recompute from the post-event counters. Also test the recorded isolated first-block edge."""
import csv,json
from fractions import Fraction as F
from analysis_plan import US,EPOCH,ACTIVE
from native_support import open_raw,table
def select(r,names):
    six=['cpu%d.data'%i for i in range(4)]+['npu0','npu1']
    totals=[[0]*16 for _ in six]
    for src,rw,rank,bk,n,*_ in r['banks']:
        s=names[src]
        if s in six and (s.startswith('npu') or rw==0):totals[six.index(s)][8*rank+bk]+=n
    return totals

from analysis_plan import BATCH,MORE,DROLES
def verify_choices(c,run,rows,edges,dst):
    def scan(name):
        with open_raw(run,name+'.jsonl') as f:return [json.loads(x) for x in f]
    observed=scan('bank_decisions')
    fb=scan('first_block')
    first={t:(a,b) for t,a,b in fb};assert len(first)==len(fb)
    openings=dict(scan('openings'));assert len(openings)==len(rows)-1
    names=json.loads((run/'probe_schema.json').read_text())['requestors']
    vectors=[select(x,names) for x in rows]
    with (BATCH/'upstream/calibration.csv').open() as f:cal=[(int(x['targets']),int(x['wait'])) for x in csv.DictReader(f)]
    mode=c.mode[:-2]
    planned=[]
    if mode=="replay":
        origin=c.reference
        bits=[int(r["on"]) for r in map(json.loads,(origin/"bank_decisions.jsonl").read_text().splitlines())]
        assert len(bits)==395
        planned=[6+i for i in range(395) if bits[(i-int(c.role[5:]))%395]]
    decisions=[]; acts=[];periods=[];executed=[];blocks=set()
    gate=width=0
    assert len(observed)==len(rows)-6
    for k,(a,b) in enumerate(zip(rows,rows[1:])):
        j=k+1;t=k*100;old=gate;prior_width=width;matched=quiet=dense=0;recent=[]
        if mode=="rr":gate=1
        S=P=None;pv=sv=hi=pulse=0;cause='warm';leader=-1
        s_i=['']*4;rd=['']*8;counts=['']*6;obs=[['','']]*4
        if k>=5:
            v=[[x-y for x,y in zip(u,z)] for u,z in zip(vectors[k],vectors[k-5])]
            counts=list(map(sum,v))
            obs=[[aa[2]-bb[2],aa[3]-bb[3]] for aa,bb in zip(a['cpu'],rows[k-1]['cpu'])]
            for i in range(4):
                if min(counts[i],*counts[4:])>=32:
                    pv|=1<<i
                    for n in (4,5):
                        r=F(sum(x*y for x,y in zip(v[i],v[n])),counts[i]*counts[n])
                        P=r if P is None else max(P,r)
                        rd[i*2+n-4]=str(r)
                ct,cw=cal[i];h,w=obs[i]
                if h>=32:
                    sv|=1<<i
                    s=F(w*ct,h*cw);s_i[i]=str(s)
                    if S==None or S<s:S=s;leader=i
            if (mode in ('p','ps') or (mode=='once' and j==6)) and P!=None:gate=int(20*P>17)
            if mode=='replay':gate=int(j in planned)
            hi=int(S!=None and 25*S>28);bl=(j-6)//10
            same=bl in blocks;close=bool(executed and j-executed[-1]<5);cap=len(executed)>=40
            cause='missing' if not sv else 'normal' if not hi else 'block' if same else 'spacing' if close else 'cap' if cap else 'pulse'
            if mode=='pm':cause='scheduled' if j in planned else 'other'
            elif mode not in ('s','ps'):cause='disabled'
            pulse=int(cause in ('pulse','scheduled'))
            f=observed[k-5]
            expected=dict(k=k,j=j,t=t,prev_gate=old,prev_period=a['gate'][5],on=gate,period=c.period+pulse,high=hi,
                used=len(executed),last=executed[-1] if executed else 0,same=int(same),close=int(close),cap=int(cap),reason=cause,
                pulse=pulse,vectors=v,observations=obs,n=counts,p_valid=pv,s_valid=sv,P=str(P) if pv else '',S=str(S) if sv else '',
                Si=s_i,R=[rd[2*i:2*i+2] if pv>>i&1 else [] for i in range(4)],leader=leader)
            for i in range(4):
                r=sum(vectors[k][i])-sum(vectors[k-1][i])
                h=obs[i][0]; ins=a['cpu'][i][0]-rows[k-1]['cpu'][i][0]
                recent.append([r,h,ins])
                if pv>>i&1 and max(F(x) for x in rd[2*i:2*i+2])*20>17:
                    matched|=1<<i
                    if ins and (not(r+h) or (c.role not in DROLES and r in range(32,800) and h in range(32,1024) and F(r,ins)<=F(3,125))):quiet|=1<<i
                    if ins and (r>=1024 or min(6*r,h)>=1536):dense|=1<<i
            living=sum(1<<i for i,(r,h,inst) in enumerate(recent) if (matched>>i)&1 and not (dense>>i)&1 and inst and (r+h)>0)
            if c.role=='Multi12':expected['active_mask']=living
            if c.role in MORE:
                if pv:
                    width=0
                    if matched:
                        width={'P8':8,'P12':12,'P16':16,'P20':20}.get(c.role,4)
                        if c.role=='Multi12' and living.bit_count()>=2:width=12
                        if c.role in ('Relax','Joint','Zero12','Zero20','Multi12') and quiet==matched:width=0
                        if c.role in ('Boost','Joint','Zero12','Zero20','Multi12') and dense:width=20 if c.role in ('Zero20','Multi12') else 12
                gate=int(bool(width))
                expected.update(on=gate,matched=matched,quiet=quiet,dense=dense,recent=recent,width=width,prev_width=prior_width)
            else:width=4*gate
            assert f==expected,(j,[(x,f.get(x),y) for x,y in expected.items() if f.get(x)!=y])
            if pulse:
                assert not (same or close or cap)
                executed.append(j);blocks.add(bl)
        p=c.period+pulse
        acts.append('rr' if gate else 'off');periods.append(p)
        g=a['gate'];end=b['gate'];d=[y-x for x,y in zip(g,end)]
        assert (t in first)==(d[9]>0)
        when=who=''
        if t in first:
            pre,post=first[t];when=post[0];dt=when-g[0]
            assert gate and 0<dt<=100*US and (dt-1)%(20*US)<width*US
            who=((t//20)+(dt-1)//(20*US))%2
            assert pre[1]==post[1]==1<<who and pre[4]==when and pre[9]==g[9] and post[9]==pre[9]+1
            assert pre[6]+1==post[6] and post[7]==pre[7] and post[14+who]==pre[14+who]+1 and post[10+who]==pre[10+who]+1
            assert (when-g[4])%(p*1000)==0
        snaps=openings[j];assert len(snaps)==(0 if c.mode=='cpu-only' else 4)
        for ix,h in enumerate(snaps):
            assert h[0]==g[4]+p*1000*ix and h[4]==h[0]+1000*p and h[5]==p and h[6]==g[6]+ix+1
            # slots/grants reset at ROI, probeNaturalIdle & probeGateIdle count from startup.
            delta=[y-x for x,y in zip(g,h)]
            assert h[1]==a['after'][0] and min(delta[6:])>=0
            assert sum(delta[7:10])==delta[6]==ix+1
            assert delta[7]==sum(delta[18:22]) and delta[9]==sum(delta[14:16])
        decisions.append(dict(case=c.name,slice=j,decision_tick=g[0],prev_period=g[5],width=width,matched=matched,quiet=quiet,dense=dense,width_change=int(prior_width!=width),gate=gate,pulse=pulse,period=p,
            high=hi,reason=cause,P=str(P) if pv else '',S=str(S) if sv else '',p_valid=pv,s_valid=sv,leader=leader,used=len(executed),
            **{'S'+str(i):s_i[i] for i in range(4)},**{'R'+str(i//2)+str(i%2):rd[i] for i in range(8)},
            bank_counts='|'.join(map(str,counts)),targets='|'.join(str(x[0]) for x in obs),waits='|'.join(str(x[1]) for x in obs),
            changed=int(old!=gate),first_block_tick=when,first_block_npu=who,kept_slot=g[4],second_slot=snaps[1][0] if snaps else '',
            unmodified_second=g[4]+1000*g[5] if snaps else '',next_slot=end[4],
            slots=d[6],grants=d[7],blocked=d[9],npu0=d[18],npu1=d[19],isp=d[20],display=d[21]))
    if mode=='pm':assert executed==planned
    table(dst/'execution.csv',decisions)
    ng=acts.count('rr')
    return acts,periods,[z["width"] for z in decisions],dict(gate_windows=ng,changes=sum(z['changed'] for z in decisions),windows_blocked=len(first),
        highs=sum(z['high'] for z in decisions),pulses=len(executed),rejected=sum(z['reason'] in ('spacing','block','cap') for z in decisions),
        exposure=sum(z['pulse']*z['gate'] for z in decisions),recoveries=sum(z['period']<z['prev_period'] for z in decisions))
