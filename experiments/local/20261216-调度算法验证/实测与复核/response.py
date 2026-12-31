"""Relate decisions to synchronous workload transitions. No model of future CPU behaviour."""
import statistics as st
from checks import *

def responses(periods,dwell_us,cap,offset_us=0,sample_us=100):
    # A change at t is based on data up to t. Changes at the switch itself
    # cannot be caused by the new phase. Keep the count at the deadline separate.
    end=len(periods)*sample_us
    result=[]
    t=offset_us+dwell_us
    while t<=0:t+=dwell_us
    while t<end:
        idx=(t-offset_us)//dwell_us
        goal=1 if idx%2 else -1
        finish=min(end,t+dwell_us)
        initial=periods[t//sample_us]
        at_limit=initial==(cap if goal==1 else 8)
        events=[]
        edge=0
        for i in range(t//sample_us+1,min(finish//sample_us+1,len(periods))):
            effect=(periods[i]-periods[i-1])*goal
            if i*sample_us==finish:
                edge=effect
            elif effect:
                events.append((i*sample_us-t,effect))
        good=next((delay for delay,delta in events if delta>0),None)
        result.append(dict(index=idx,switch_us=t,target='stream' if goal>0 else 'compute',
              initial=initial,saturated=int(at_limit),complete=int(finish-t==dwell_us),
              first_move=('same' if events[0][1]>0 else 'opposite') if events else 'none',
              delay_us=good if good is not None else '',hit=int(good is not None),
              effective_us=finish-t-good if good is not None else 0,
              moves_same=sum(d>0 for _,d in events),moves_opposite=sum(d<0 for _,d in events),
              edge_same=int(edge>0),edge_opposite=int(edge<0)))
        t+=dwell_us
    return result

def direction_summary(r):
    complete=[x for x in r if x['complete']]
    eligible=[x for x in complete if not x['saturated']]
    hits=[x['delay_us'] for x in eligible if x['hit']]
    return dict(switches=len(complete),at_bound=len(complete)-len(eligible),available=len(eligible),
                timely=len(hits),no_timely=len(eligible)-len(hits),first_wrong=sum(x['first_move']=='opposite' for x in eligible),
                delay_median_us=st.median(hits) if hits else '',edge_same=sum(x['edge_same'] for x in eligible))

def condition_stats(mask,periods,dwell_us,offset_us=0,sample_us=100):
    require(len(mask)==len(periods) and dwell_us>0)
    d={'compute':[],'stream':[],'cross':[]}
    for i in range(len(periods)):
        a=(i*sample_us-offset_us)//dwell_us
        b=((i+1)*sample_us-1-offset_us)//dwell_us
        d['cross' if a!=b else 'stream' if a%2 else 'compute'].append(i)
    for key,s in d.items():
        if not s:continue
        yield dict(target=key,segments=len(s),mean_period=round(st.mean(periods[i] for i in s),6),
                   low=sum(bool(mask[i]) for i in s),core_low=sum(mask[i].bit_count() for i in s))

def test():
    p=[24,24,24,28,32,28,24,24,28]
    a=responses(p,200,68)
    require(len(a)==4 and [x['target'] for x in a]==['stream','compute']*2)
    require(a[0]['delay_us']==100 and a[0]['edge_same']==1)
    require(a[1]['delay_us']==100 and a[2]['edge_same']==1 and a[2]['hit']==0)
    require(a[-1]['complete']==0)
    b=responses(p,100,68)
    require(all(not x['hit'] for x in b))
    require(responses([24,24,28,28],100,68,50)[0]['delay_us']==50)
    require(responses([24,24,68,68,68],200,68)[0]['saturated']==1)
    require([q['segments'] for q in condition_stats([0]*400,[24]*400,500,50)]==[160,160,80])
    print('Transition time, boundary, delayed change, partial phase and saturation checks passed.')

if __name__=='__main__':test()
