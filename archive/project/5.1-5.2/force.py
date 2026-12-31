from scores import *
from native_support import open_raw
def analyze():
    c=preflights()[0]
    base=next(x for x in mains() if x.name==c.base_case)
    seg=read(c); ref=read(base)
    receipts=official(c)
    with open_raw(receipts,'probe.jsonl') as f: raw=[json.loads(l) for l in f]
    with open_raw(receipts,'switch_control.jsonl') as f: cmd={t:(pre,post) for t,pre,post in map(json.loads,f)}
    z=[0,5000,10000,15000,20000,25000,40000]
    rows=[]
    for j,(left,right) in enumerate(zip(z,z[1:])):
        lo,hi=left//100,right//100
        a,b=raw[lo],raw[hi]
        g=a['gate']
        old,new=cmd.get(left,(g,g))
        assert g==old and old[4]==new[4]
        due=new[4]; step=new[5]*1000
        assert g[0]<due<=g[0]+old[5]*1000
        slots=(b['tick']-due)//step+1
        assert b['gate'][6]-g[6]==slots and b['gate'][4]==due+step*slots
        sub=seg[lo:hi]
        def interval(k):return sum(row[k] for row in sub)
        row=dict(begin_us=left,end_us=right,decision_ps=a['tick'],previous_period=old[5],period=new[5],mask=new[1],
          scheduled_before_ps=old[4],scheduled_after_ps=due,until_first_ns=(due-a['tick'])//1000,
          next_under_period_ps=due+step,slots=slots,grants=interval('dma_budget.grants'),blocked=interval('gate_idle'),
          idle=interval('natural_idle'))
        low=0
        for idx in range(lo,hi):
            low+=int(any(seg[idx][f'cpu{i}_inst']*10<ref[idx][f'cpu{i}_inst']*9 for i in range(4)))
        row['low_slices']=low
        for i in range(4):
            key=f'cpu{i}_inst'
            mix=interval(key); denom=sum(r[key] for r in ref[lo:hi])
            row.update({key:mix,'base_'+key:denom,f'ratio{i}':mix/denom})
        for i in range(2):
            device=a['npu'][i]
            row.update({f'npu{i}':interval(f'npu{i}.completedTiles'),f'npu{i}_grants':interval(f'device{i}_new'),
                f'npu{i}_retained_start':device[1],f'npu{i}_inflight_start':device[0],
                f'npu{i}_retry':interval(f'device{i}_retry'),f'npu{i}_response':interval(f'device{i}_response')})
            if new[1]&(1<<i):
                assert row[f'npu{i}_grants']==0
            row.update({f'video{i}_grants':interval(f'device{i+2}_new'),f'video{i}_delivery':interval(f'stream{i}.deliveredLines')})
        row['isp_loss']=interval('stream0.overflowLines');row['display_loss']=interval('stream1.underflowLines')
        rows.append(row)
    table(BATCH/'interface.csv',rows)
    print('matched six segments and all five changes')
if __name__=='__main__':analyze()
