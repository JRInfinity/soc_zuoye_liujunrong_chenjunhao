"""Explain actual clock edges and separate actuation, qualification and transient counts."""
from plan import *
from run import official
from native_support import table,csv_rows,open_raw
from audit import output,load
from fractions import Fraction as F
from collections import Counter,defaultdict
import sys
def read_lines(folder,name):
    with open_raw(folder,name+'.jsonl') as s:return [json.loads(a) for a in s]
def firstdiff(seq,new,old):
    return next((i for i,(a,b) in enumerate(zip(new,old),1) if any(a[k]!=b[k] for k in seq)),401)
def evidence(outdir=BATCH):
    summary=csv_rows(outdir/'summary.csv');all_={r['case']:r for r in summary}
    layout=defaultdict(list)
    for r in csv_rows(outdir/'decisions.csv'):layout[r['case']].append(r)
    times=[];entry=[];prefix=[];pulse=[];bank=[];cost=[];power=[]
    for c in mains():
        if c.name not in all_:continue
        r=all_[c.name]
        rows=layout[c.name]
        for key in ('P','S'):
            xs=[F(a[key]) for a in rows[5:] if a[key]]
            if not xs:continue
            thr=F(17,20) if key=='P' else F(28,25)
            bank.append(dict(case=c.name,mode=c.mode,metric=key,valid=len(xs),min=float(min(xs)),max=float(max(xs)),
              above=sum(x>thr for x in xs),equal=sum(x==thr for x in xs),crossings=sum((x>thr)!=(y>thr) for x,y in zip(xs,xs[1:]))))
        if c.mode=='cpu-only':continue
        actual=official(c);opening=dict(read_lines(actual,'openings'));e=read_lines(actual,'edges')
        multi=c.mode in ONLINE
        gates=Counter()
        if multi:
            ref=c.input+'-fixed'+str(c.period)
            if ref in all_:
                old=layout[ref]
                diverge=firstdiff(['pulse','gate'],rows,old)
                past=read_lines(BATCH/all_[ref]['run'],'probe')
                live=read_lines(actual,'probe')
                keys=[k for k in past[0] if k not in ('after','after_period')]
                for i in range(diverge):
                    for k in keys:assert past[i][k]==live[i][k],(c.name,i,k)
                prefix.append(dict(case=c.name,reference=ref,identical_through=diverge-1,
                      first_action=diverge if diverge!=401 else '',raw_fields=len(keys),mismatch=0))
        for k,rw in enumerate(rows):
            pos=k+1
            m=int(rw['gate']);slow=int(rw['pulse'])
            start=e[k*(10 if multi else 1)][1]
            retained=int(rw['kept_slot'])
            offset=retained-int(rw['decision_tick'])
            assert 0<offset<=int(rw['prev_period'])*1000
            snaps=opening[pos]
            for order,(prev,s) in enumerate(zip([start]+snaps,snaps),1):
                dd=[s[i]-prev[i] for i in range(22)]
                choices=['NPU0','NPU1','ISP','Display']
                pick=next((choices[i] for i in range(4) if dd[10+i]),'idle')
                grant=next((choices[i] for i in range(4) if dd[18+i]),'none')
                if slow or int(rw['prev_period'])!=int(rw['period']) or int(rw['changed']):
                    times.append(dict(case=c.name,j=pos,pulse=slow,gate=m,period=rw['period'],prev_period=rw['prev_period'],
                              decision_ps=rw['decision_tick'],ordinal=order,observed_ps=s[0],offset_ps=s[0]-int(rw['decision_tick']),
                              old_period_projection=retained+(order-1)*int(rw['prev_period'])*1000,
                              mask=s[1],candidate=pick,selected=grant,forced_idle=dd[9],following=s[4]))
            if slow:
                pulse.append(dict(case=c.name,j=pos,block=(pos-6)//10,gate=m,high=rw['high'],t_us=100*k,S=rw['S'],P=rw['P'],
                    retained_ps=retained,first_period_effect=snaps[1][0],
                    recovery_ps=int(rw['decision_tick'])+100*US if k<399 else '',retained_after=rw['next_slot'] if k<399 else '',
                    recovery_effect=opening[pos+1][1][0] if k<399 else '',low=rw['low'],blocked=rw['blocked'],grants=rw['grants']))
            for quantity in ('slots','grants','blocked','npu0','npu1','isp','display','tiles0','tiles1','low'):
                gates[m,slow,quantity]+=int(rw[quantity])
            gates[m,slow,'windows']+=1
        for g in (0,1):
            for a in (0,1):
                power.append(dict(case=c.name,gate=g,slow=a,**{k:gates[g,a,k] for k in ('windows','slots','grants','blocked','npu0','npu1','isp','display','tiles0','tiles1','low')}))
        if c.mode.startswith(('ps','pm','s')):
            prior=c.input+'-'+('p' if c.mode.startswith('p') else 'fixed')+str(c.period)
            if prior not in all_:continue
            aa=layout[prior];b=all_[prior]
            add=sum(y['low']=='0' and x['low']=='1' for x,y in zip(rows,aa))
            remove=sum(y['low']=='1' and x['low']=='0' for x,y in zip(rows,aa))
            assert add-remove==int(r['low_slices'])-int(b['low_slices'])
            cost.append(dict(case=c.name,reference=prior,added=add,removed=remove,balance=add-remove,
                        gate_changes=sum(x['gate']!=y['gate'] for x,y in zip(rows,aa)),
                        high_mismatch=sum(x['high']!=y['high'] for x,y in zip(rows,aa)),
                        npu_request_delta=int(r['npu_requests'])-int(b['npu_requests']),
                        tile_delta=int(r['tiles'])-int(b['tiles']),common=int(r['pass40']==b['pass40']=='1')))
    for name,v in [('slot_timeline',times),('slow_timeline',pulse),('equal_prefix',prefix),('signal_range',bank),('low_movements',cost),('joint_exposure',power)]:
        if v:table(outdir/(name+'.csv'),v)
    print('Evidence roles',len(summary),'window starts with rate changes / gate change (4 observed slots)',len(times),'pulses',len(pulse),'prefix',len(prefix))
if __name__=='__main__':evidence(BATCH if len(sys.argv)==1 else BATCH/'progress-tables'/sys.argv[1])
