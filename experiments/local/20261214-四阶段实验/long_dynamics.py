"""Observe extended-run pacing from 680 live feedback decisions and 2x680 completed-tile increments."""
from collections import Counter
from itertools import groupby
from auditlib import keyed,read,write,tiles
from long_evidence import BOUNDS,F,A,B
from reference_check import slots_by_slice

def dynamics():
    runs=keyed('s4b_results.csv',('case','window'))
    tracks=keyed('s4b_tracks.csv')
    signals=keyed('s4b_steps.csv',('case','slice'))
    progress=keyed('s4b_segments.csv')
    stats=[]
    hist=[]
    caps=[]
    for case,meta in tracks.items():
        slots=[int(i) for i in meta['periods'].split('|')]
        row=[signals[case,str(i+1)] for i in range(680)]
        assert [int(r['period']) for r in row]==slots
        assert slots_by_slice(slots)==[int(r['slots']) for r in row]
        n0,n1=[list(map(int,progress[case][n].split('|'))) for n in ('tiles0','tiles1')]
        for w,(l,u) in BOUNDS.items():
            r=runs[case,w]
            tags=dict(case=case,phase=r['phase'],policy=r['policy'],mode=r['mode'],window=w)
            p=slots[l:u]
            peak=max(p)
            cap=68
            selected=row[l:u]
            past=0
            spent=Counter()
            for k,items in groupby(selected,key=lambda x:int(x['period'])):
                block=list(items)
                t=len(block)
                if k==cap:
                    first=l+past
                    last=l+past+t
                    caps.append(dict(**tags,start_slice=first+1,end_slice=last,n=t,span_us=100*t,
                                     slots=sum(int(v['slots']) for v in block),npu0=sum(n0[first:last]),npu1=sum(n1[first:last])))
                spent[k]=max(spent[k],t)
                past+=t
            assert past==len(p)
            for interval in sorted(set(p)):
                idx=[j for j in range(l,u) if slots[j]==interval]
                acts=[row[j]['applied_delta'] for j in idx]
                hist.append(dict(**tags,period=interval,segments=len(idx),max_streak=spent[interval],
                                 opportunities=sum(int(row[j]['slots']) for j in idx),
                                 npu0=sum(n0[j] for j in idx),npu1=sum(n1[j] for j in idx),
                                 up=acts.count('4'),down=acts.count('-4'),no_next=acts.count('')))
            subset=[q for q in hist if q['case']==case and q['window']==w]
            assert sum(s['npu0']+s['npu1'] for s in subset)==tiles(r)
            assert sum(s['opportunities'] for s in subset)==int(r['slots'])
            at_cap=[q for q in subset if q['period']==cap]
            if at_cap:
                n=sum(at_cap[0][k] for k in ('npu0','npu1'))
                per=n/at_cap[0]['segments']
            else:n=0;per=''
            stats.append(dict(**tags,n=len(p),start=p[0],end=p[-1],peak=peak,at_cap=p.count(cap),
                              longest_at_cap=spent[cap],at_cap_tiles=n,at_cap_tiles_per_slice=per,
                              actual_slots=int(r['slots']),effective_period=100_000*len(p)/int(r['slots']),
                              total_tiles=tiles(r),tiles_per_ms=tiles(r)/(len(p)/10),low_slices=int(r['low_slices']),
                              up_actions=sum(s['up'] for s in subset),down_actions=sum(s['down'] for s in subset)))
    assert len(stats)==24
    write('s4b_dynamics.csv',stats)
    write('s4b_period_histogram.csv',hist)
    assert caps
    write('s4b_at_cap.csv',caps)
    print("68 ms trajectories by period:",len(hist),"groups")
    return stats

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    dynamics()
