"""Descriptive alignment to recorded CPU markers, executed only offline. No control interface."""
from verify import read,R
from native_support import table
from collections import Counter,defaultdict
from itertools import groupby
def align():
    groups=defaultdict(list)
    for d in read('decisions.csv'):groups[d['case']].append(d)
    rows=[];phase=[]
    for s in read('summary.csv'):
        c=s['case'];m=s['mode'];seq=groups[c]
        if m not in ('ps40','ps39','s39','s40','pm39','pm40'):continue
        marks=read(s['run']+'/switches.tsv','\t')
        offsets=Counter();wait=Counter();inflight=Counter();states=Counter();pulses=[];bl=Counter()
        for d in seq[5:]:
            t=int(d['decision_tick']);j=int(d['slice']);block=(j-6)//10
            record={}
            for i in (1,3):
                y=[z for z in marks if z['cpu']==str(i)]
                assert sum(int(z['actual_tick'])<=t for z in y)>=1
                state=max([z for z in y if int(z['actual_tick'])<=t],key=lambda z:int(z['actual_tick']))
                record['cpu%d'%i]=state['state']
                record['cpu%d_recent_ps'%i]=t-int(state['actual_tick'])
                record['cpu%d_prev_switch'%i]=sum(t-100000000<int(z['actual_tick'])<=t for z in y)
                record['cpu%d_next_switch'%i]=sum(t<int(z['actual_tick'])<=t+100000000 for z in y)
            high=int(d['high']);act=int(d['pulse'])
            if high:wait[(j-1)%10]+=1
            if high and j>=396:inflight['tail_high']+=1
            if act:
                pulses.append(j);bl[block]+=1;offsets[(j-1)%10]+=1
                states[(record['cpu1'],record['cpu3'])]+=1
                inflight['prev']+=int(any(record['cpu%d_prev_switch'%i] for i in (1,3)))
                inflight['next']+=int(any(record['cpu%d_next_switch'%i] for i in (1,3)))
                inflight['tail']+=int(j>=396)
            phase.append(dict(case=c,window=j,decision_ps=t,block=block,start_mod_1ms_us=((j-1)%10)*100,**record,high=high,pulse=act,leader=d['leader'],pulse_reason=d['reason']))
        assert sum(offsets.values())==int(s['pulses']) and all(x==1 for x in bl.values())
        rows.append(dict(case=c,mode=m,b0=s['b0'],pulses=len(pulses),highs=sum(wait.values()),hist_pulses='|'.join(str(offsets[i]) for i in range(10)),
                hist_high='|'.join(str(wait[i]) for i in range(10)),spacing10=sum(y-x==10 for x,y in zip(pulses,pulses[1:])),
                used_blocks_first39=sum(i<39 for i in bl),tail_high=inflight['tail_high'],tail_pulses=inflight['tail'],
                previous_transition=inflight['prev'],action_transition=inflight['next'],
                **{a+'_'+b:states[(a,b)] for a in ['compute','stream'] for b in ['compute','stream']},
                j='|'.join(str(i) for i in pulses)))
    table(R/'phase_detail.csv',phase)
    table(R/'pulse_alignment.csv',rows)
    for name in ['ps40','ps39','pm40','pm39','s40','s39']:
        xs=[r for r in rows if r['mode']==name]
        print(name,'offsets',list(map(sum,zip(*(map(int,r['hist_pulses'].split('|')) for r in xs)))),'action crosses',sum(r['action_transition'] for r in xs),'last block highs',sum(r['tail_high'] for r in xs))
if __name__=='__main__':align()
