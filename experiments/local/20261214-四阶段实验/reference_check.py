"""Verify the four frozen gate schedules, including carried gate events."""
from collections import Counter
from itertools import groupby
from auditlib import DATA,read,keyed,write,check_run,sha,tiles

STEP_NS=100_000
WARMUP_NS=50_000


def slots_by_slice(periods):
    # The first slot still in the event queue after warmup uses the old spacing.
    # A gate event exactly at a measurement boundary is processed before the snapshot.
    due = periods[0] - WARMUP_NS % periods[0]
    result=[]
    for i,p in enumerate(periods,1):
        end=i*STEP_NS
        assert end-STEP_NS < due <= end and p>0
        n=(end-due)//p+1
        due+=n*p
        result.append(n)
    return result


def decision(p,flag,previous,cap=68,confirm=1):
    assert flag in 'UDH' and confirm in (1,2)
    if flag=='U' and (confirm==1 or previous=='U'):
        return min(p+4,cap)
    if flag=='D':
        return max(p-4,8)
    return p


def analyze():
    for r in read('reference/origins.csv'):
        raw=(DATA/'reference'/r['name']).read_bytes()
        assert sha(raw)==r['sha256'] and len(raw)==int(r['bytes'])
    tracks=keyed('reference/phase_feedback.csv')
    baseline=keyed('reference/phase_holdout.csv')
    extra=keyed('reference/phase_devices.csv')
    scheduled=keyed('reference/first_batch.csv')
    assert len(scheduled)==14 and len(tracks)==4
    assert Counter(r['stage'] for r in scheduled.values())==dict(A=4,B=4,C=4,D=2)
    diagnostics=[]
    series=[]
    for case,t in tracks.items():
        result=baseline[case]
        start=extra[case]
        check_run({**result,**start})
        plan=[r for r in scheduled.values() if r['track_source']==case]
        assert len(plan)==3
        data=(DATA/'reference'/(case+'.txt')).read_bytes()
        assert all(sha(data)==r['track_sha256'] for r in plan)
        assert data.decode("ascii")==t["periods"].replace("|",",")
        p=list(map(int,t["periods"].split("|")))
        flags,cores=t["feedback"],t["worst_cores"]
        assert len(p)==len(flags)==len(cores)==340
        assert p[0]==24 and max(p)==int(result['peak_period'])<=68 and min(p)>=8
        assert all(n%4==0 for n in p)
        slots=slots_by_slice(p)
        assert sum(slots)==int(result['slots']) and sum(slots[:170])==int(start['pre_slots'])
        assert all(sum(slots)==int(r['expected_slots']) for r in plan)
        assert int(start["display_raster_lines"])==int(start["isp_raster_lines"])==2754
        bursts=[len(list(g)) for flag,g in groupby(flags) if flag=='U']
        up=Counter()
        for j,(current,flag,core,n) in enumerate(zip(p,flags,cores,slots,strict=True)):
            nxt=decision(current,flag,flags[j-1] if j else None)
            if j<len(p)-1:
                assert nxt==p[j+1]
                if nxt>current: up[core]+=1
            series.append(dict(case=case,slice=j+1,period=current,expected_slots=n,peak_cpu=core,
                               wait_class=flag,next_requested=nxt))
        diagnostics.append(dict(case=case,slots=sum(slots),pre_slots=sum(slots[:170]),post_slots=sum(slots[170:]),
                                npu_tiles=tiles(result),up_requests=flags.count('U'),up_bursts=len(bursts),
                                isolated_bursts=bursts.count(1),max_streak=max(bursts),effective_up=sum(up.values()),
                                streaming_effective_up=up['1']+up['3']))
    write('reference_audit.csv',diagnostics)
    write('reference_tracks.csv',series)
    def total(k):return sum(r[k] for r in diagnostics)
    print("Four tracks, 1356 transitions matched. U bursts:",total('up_bursts'),
          "isolated:",total('isolated_bursts'),"streaming up / applied up:",
          total("streaming_effective_up"),"/",total("effective_up"))
    return diagnostics


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    analyze()
