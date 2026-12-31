"""Recompute from the post-event counters. Also test the recorded isolated first-block edge."""
import csv,json
from fractions import Fraction as F
from plan import US,EPOCH,ACTIVE
from native_support import open_raw,table
def select(r,names):
    six=['cpu%d.data'%i for i in range(4)]+['npu0','npu1']
    totals=[[0]*16 for _ in six]
    for src,rw,rank,bk,n,*_ in r['banks']:
        s=names[src]
        if s in six and (s.startswith('npu') or rw==0):totals[six.index(s)][8*rank+bk]+=n
    return totals
def verify_choices(c,run,rows,edges,dst):
    with open_raw(run,'bank_decisions.jsonl') as f:observed=[json.loads(line) for line in f]
    with open_raw(run,'first_block.jsonl') as f:fst=[json.loads(line) for line in f]
    first={t:(a,b) for t,a,b in fst};assert len(first)==len(fst)
    names=json.loads((run/'probe_schema.json').read_text())['requestors']
    raw=[select(r,names) for r in rows]
    detailed=[];actions=[];enabled=0;changes=0;fallback=0;missing=0;abstain=0
    nc=0;last='off'
    for k in range(len(rows)-1):
        t=100*k
        choice='rr' if c.mode=='alt' else 'off'
        votes=['NA']*4;high0=high1=valid=0;A=P=None;sums=['']*6
        ds=['NA']*4;ais=['NA']*4;pis=['NA']*4
        if k>=5 and c.mode in ACTIVE:
            v=[[x-y for x,y in zip(a,b)] for a,b in zip(raw[k],raw[k-5])]
            sums=list(map(sum,v)); assert all(min(s)>=0 for s in v)
            for i in range(4):
                if min(sums[i],*sums[4:])<32:continue
                valid|=1<<i
                x,y=[F(sum(a*b for a,b in zip(v[i],v[j])),sums[i]*sums[j]) for j in (4,5)]
                A=max(A or 0,(x+y)/2);P=max(P or 0,x,y)
                ais[i]=str((x+y)/2);pis[i]=str(max(x,y));ds[i]=str(x-y)
                if 4*(x-y)>1:high0|=1<<i
                if 4*(y-x)>1:high1|=1<<i
            prev=enabled
            if A is not None:
                enabled=int(A*4>=1) if c.mode=='arr' else int(P*100>{'prr80':80,'prr90':90}.get(c.mode,85))
            else:missing+=1
            who='0' if high0 and not high1 else '1' if high1 and not high0 else 'a'
            if who=='a':abstain+=1
            choice='off' if not enabled else who if who!='a' and c.mode=='pd' else 'rr'
            if c.mode=='pd' and enabled and who=='a':fallback+=1
            expected=dict(t=t,n=sums,vectors=v,A=str(A) if valid else 'NA',P=str(P) if valid else 'NA',Ai=ais,Pi=pis,D=ds,valid=valid,
                v0=high0,v1=high1,direction=who,old=prev,on=enabled,action=choice)
            assert observed[nc]==expected,(c.name,t,observed[nc],expected)
            nc+=1
        changes+=int((choice=='off')!=(last=='off'))
        actions.append(choice)
        g=rows[k]['gate'];h=rows[k+1]['gate'];step=[y-x for x,y in zip(g,h)]
        assert (t in first)==(step[9]>0)
        tick=dev=offset=''
        if t in first:
            pre,post=first[t];tick=post[0];offset=tick-EPOCH-t*US
            assert pre[4]==tick==pre[0]+40000 and 0<offset<=100*US and offset%40000==0
            dev=0 if pre[1]==1 else 1
            assert pre[1]==post[1]==1<<dev and pre[9]==g[9] and post[9]==pre[9]+1
            assert post[6]==pre[6]+1 and post[7]==pre[7] and post[14+dev]==pre[14+dev]+1
            assert post[10+dev]==pre[10+dev]+1
            small=(offset-1)//(20*US)
            assert choice!='off' and dev==((t//20+small)%2 if choice=='rr' else int(choice))
            assert (offset-1)%(20*US)<4*US
        detailed.append(dict(case=c.name,slice=k+1,start_us=t,action=choice,changed=int((choice=='off')!=(last=='off')),
              enable=int(choice!='off'),valid=valid,A=A if A is not None else 'NA',P=P if P is not None else 'NA',
              v0=high0,v1=high1,**{'D'+str(i):ds[i] for i in range(4)},counts='|'.join(map(str,sums)),
              first_block_tick=tick,delay_ps=offset,device=dev,slots=step[6],grants=step[7],blocked=step[9],npu0=step[18],npu1=step[19]))
        last=choice
    assert len(observed)==nc==(len(actions)-5 if c.mode in ACTIVE else 0)
    table(dst/'execution.csv',detailed)
    return actions,dict(gate_windows=sum(x!='off' for x in actions),changes=changes,only0=actions.count('0'),only1=actions.count('1'),
       rr=actions.count('rr'),abstain=abstain,missing=missing,decisions=nc,fallback=fallback,windows_blocked=len(fst))
