"""Account for the residual DMA service at the observed long-pause episode.

The line-clock estimate is a time average. It need not equal the selections
in a particular slice. For the latter use actual ISP and display counts.
A cap on injection slots is not a DRAM bandwidth measurement.
"""
from itertools import groupby,product
from collections import defaultdict
from decimal import Decimal
from auditlib import read,write,keyed,eq,gap
from stage1_check import PHASES,R,G
from feedback_check import unpack

LENGTH=100_000 # ns
REQ_LINE=90
LINES=1080


def estimate(hz,p):
    demand=2*LINES*REQ_LINE*hz
    opportunities=LENGTH/p
    needs=demand/10_000
    return dict(fps=hz,period=p,opportunities_per_100us=opportunities,
                nominal_video_per_100us=needs,video_share_pct=demand*p/1e7,
                nominal_left_per_100us=opportunities-needs,
                nominal_tile_equivalent=(opportunities-needs)/20)


def possible_gaps(values,gap_us):
    """Assign possible locations to a measured max gap. Endpoints at 0 and N.

    Each non-empty bin bounds both its first and its last completion.
    Gaps at the window boundaries and all within-bin gaps are accounted for.
    When there are several compatible intervals no unique location is claimed.
    All bounds are closed conservatively, even for a half-open counter bin.
    """
    t=int(Decimal(gap_us)*1_000_000)
    assert Decimal(t)==Decimal(gap_us)*1_000_000
    h=100*1_000_000
    last=len(values)+1
    active=[0,*[j for j,x in enumerate(values,1) if x>0],last]
    def bounds(j):
        if j==0:return 0,0
        if j==last:return len(values)*h,len(values)*h
        return (j-1)*h,j*h
    pairs=list(zip(active,active[1:]))
    pairs+=[(j,j) for j,x in enumerate(values,1) if x>=2]
    fits=[]
    for i,j in pairs:
        a,b=bounds(i)
        c,d=bounds(j)
        lo=max(a,c-t)
        hi=min(b,d-t)
        if lo<=hi:
            fits.append(dict(prev_segment=i,next_segment=j,zero_slices=max(0,j-i-1),
                             start_lo_ps=lo,start_hi_ps=hi,finish_lo_ps=lo+t,finish_hi_ps=hi+t))
    assert fits
    return fits


def explain():
    theoretical=[]
    for hz in (75,90,105,120):
        bound=4*(10**9//(4*2*LINES*REQ_LINE*hz))
        for period in range(8,bound+1,4):theoretical.append(dict(**estimate(hz,period),is_cap=int(period==bound)))
    sources=[('3',keyed('s3_tracks.csv')),('4A',keyed('s4a_tracks.csv'))]
    known={r['case']:r for r in read('s4s_all_modes.csv')}
    profiles=[]
    for case,row in sorted(known.items()):
        hz=int(row['fps'])
        m=row['mode']
        if m.startswith('fixed'):p=[int(m[5:])]*340
        else:
            tape,=[d[case] for src,d in sources if case in d]
            p=unpack(tape)[0]
        peak=max(p)
        cap=4*(10**9//(4*2*LINES*REQ_LINE*hz))
        assert peak<=cap
        count=p.count(cap)
        longest=max((len(list(seq)) for k,seq in groupby(p) if k==cap),default=0)
        profiles.append(dict(case=case,mode=m,group=row['group'],policy=row['policy'],phase=row['phase'],
                             seed_index=row['seed_index'],**estimate(hz,peak),cap=cap,at_cap=count,max_streak=longest,
                             tiles=row['tiles'],max_gap_us=row['max_gap_us'],low_slices=row['low_slices'],
                             passes=row['passes']))
    assert len(profiles)==80
    original={(x['phase'],x['policy']):x for x in read('s2_results.csv') if x['layout']=='original'}
    ts=defaultdict(list)
    for row in read('s2_timeline.csv'):ts[row['phase'],row['policy']].append(row)
    location=[]
    rows=[]
    bins=[]
    for ph,pol in product(PHASES,(R,G)):
        seq=ts[ph,pol]
        case=original[ph,pol]
        p=[int(v['period']) for v in seq]
        assert len(seq)==340
        for i in range(2):
            delay=case[f'max_gap{i}_us']
            counts=[int(q['tiles'+str(i)]) for q in seq]
            possible=possible_gaps(counts,delay)
            found=len(possible)==1
            position=possible[0] if found else {k:'' for k in possible[0]}
            location.append(dict(case=case['case'],npu=i,reported_us=delay,locations=len(possible),
                                 uniquely_located=int(found),**position))
        for j,v in enumerate(seq):
            slots=int(v['slots'])
            media=int(v['isp_new'])+int(v['display_new'])
            assert slots>=media
            rows.append(dict(case=case['case'],segment=j+1,stop_us=100*(j+1),
                period=p[j],next_period=p[j+1] if j<339 else '',current_wait_core=int(v['max_core']),
                wait_ratio=max(int(v[f'wait{x}']) for x in range(4))/1e6,flag=v['flag'],slots=slots,
                isp=int(v['isp_new']),display=int(v['display_new']),media=media,
                slots_minus_video=slots-media,npu0=int(v['tiles0']),npu1=int(v['tiles1'])))
        for p0 in sorted(set(p)):
            z=[r for r in rows if r['case']==case['case'] and r['period']==p0]
            fields=('slots','media','slots_minus_video','npu0','npu1')
            aggregate={k:sum(r[k] for r in z) for k in fields}
            assert len(z)==p.count(p0)
            bins.append(dict(case=case['case'],**estimate(75,p0),segments=len(z),**aggregate,
                             mean_observed_left=aggregate['slots_minus_video']/len(z),
                             mean_observed_tiles=(aggregate['npu0']+aggregate['npu1'])/len(z)))
    focal=original['original',R]['case']
    ref,=[q for q in location if q['case']==focal and q['npu']==1]
    assert ref['locations']==1 and (ref['prev_segment'],ref['next_segment'])==(233,237)
    assert ref['start_lo_ps']==23_200_000_000 and ref['finish_hi_ps']==23_700_000_000
    assert ref['finish_lo_ps']-ref['start_lo_ps']==432_141_000
    sequence=[r for r in rows if r['case']==focal and 230<=r['segment']<=242]
    first=sequence[2]
    assert first['segment']==232 and first['period']==64 and first['current_wait_core']==3
    assert first['wait_ratio']>1.12 and first['next_period']==68 and first['flag']=='U'
    close=sequence[3:10]
    assert all(r['period']==68 for r in close) and sequence[10]['period']==64
    assert len(rows)==1360 and len(location)==8
    write('control_nominal_margin.csv',theoretical)
    write('control_peak_periods.csv',profiles)
    write('control_gap_location.csv',location)
    write('control_margin_steps.csv',rows)
    write('control_margin_by_period.csv',bins)
    write('control_gap_detail.csv',sequence)
    print('Max gap of NPU 1 bounded to segments 233-237. In segments 233-239:',
          {k:sum(r[k] for r in close) for k in ('slots','media','slots_minus_video','npu0','npu1')})
    return location,sequence


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Use without -O")
    explain()
