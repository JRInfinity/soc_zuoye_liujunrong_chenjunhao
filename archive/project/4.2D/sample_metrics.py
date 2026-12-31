
"""Independent sample-boundary, feedback and carried-slot reconstruction."""
from prepare import T

PS_PER_US = 1_000_000

def controller_parameters(mode):
    if mode == "cpu-only" or mode == "c2":
        return (None, None, 0)
    return (1.30 if mode == "c3ref" else T, 4 if mode == "c3p4" else 8,
            32 if mode == "c3guard" else 0)

def predict_slots(periods, snapshot_us, metadata):
    origin = metadata["dma_launch_tick"]
    start = metadata["roi_start"]
    interval = snapshot_us * PS_PER_US
    tick_cycle = metadata["clock_period_ticks"]
    spacing = periods[0]*tick_cycle
    upcoming = origin + ((start-origin)//spacing+1)*spacing
    for i, period in enumerate(periods, 1):
        end = start+i*interval
        spacing = period*tick_cycle
        first = upcoming
        count = max(0,(end-upcoming)//spacing+1)
        upcoming += count*spacing
        yield dict(slice=i, period_cycles=period, expected_slots=count, end_tick=end,
                   first_due_ps=first, next_due_ps=upcoming)

def nominal_state(start_i, end_i):
    return ("stream" if start_i%2 else "compute") if start_i==end_i else "cross"

def controls(raw, ref, metadata, mode, phase, sample_us, means, cpu, cores, exact_low):
    sample, snap = (sample_us*PS_PER_US, metadata["snapshot_us"]*PS_PER_US)
    expected_stride = sample//snap
    assert sample%snap==0 and len(raw)%expected_stride==0
    threshold, boost, minimum = controller_parameters(mode)
    for k, v in dict(feedback_sample_us=sample_us, feedback_confirmation=2 if mode!="cpu-only" else 1,
                     feedback_severe_threshold=threshold, feedback_severe_step=boost,
                     feedback_severe_min_misses=minimum).items():
        assert metadata[k]==v, (mode,k,metadata[k],v)
    live = mode!="cpu-only"
    assert len(metadata["feedback"]) == (len(raw)//expected_stride if live else 0)
    period, streak = 24, 0
    previous, base_previous = {}, {}
    start = metadata["roi_start"]
    rows = []
    for i, j in enumerate(range(expected_stride-1, len(raw), expected_stride), 1):
        a = {key: raw[j].get(key, 0)-previous.get(key,0) for key in cpu.values()}
        b = {key: ref[j].get(key, 0)-base_previous.get(key,0) for key in cpu.values()}
        previous, base_previous = raw[j], ref[j]
        assert all(v>=0 for v in (*a.values(),*b.values()))
        counts = [a[cpu[f"{c}_misses"]] for c in cores]
        waits = [a[cpu[f"{c}_wait_ticks"]] for c in cores]
        ratios = [wait/count/mean if count else None for wait,count,mean in zip(waits, counts, means, strict=True)]
        ok = [(ratio,-k) for k,ratio in enumerate(ratios) if ratio is not None]
        maximum, core = max(ok) if ok else (None,None)
        if core is not None:
            core = -core
        signal = "M" if maximum is None else "D" if maximum<1.05 else "U" if maximum>1.12 else "H"
        severe_t = maximum is not None and maximum>T
        strong_t = any(count>=32 and r is not None and r>T for r,count in zip(ratios,counts,strict=True))
        level = "S" if severe_t else signal
        streak = streak+1 if signal=="U" else 0
        ordinary = 4 if streak>=2 else -4 if signal=="D" else 0
        crossed = threshold is not None and maximum is not None and maximum>threshold
        eligible = crossed and (not minimum or strong_t)
        asked = (boost if eligible else ordinary) if live else 0
        next_period = max(8,min(68,period+asked))
        tick=start+(j+1)*snap
        archived = dict(tick=tick,period_cycles=period,core_wait_ratios=ratios,next_period_cycles=next_period)
        if live:
            assert archived == metadata["feedback"][i-1], (mode,phase,sample_us,i,archived,metadata["feedback"][i-1])
        begin_phase = (i-1)*sample_us//phase
        end_phase = (i*sample_us-1)//phase
        legal = live and j+1<len(raw)
        mask=sum(1<<k for k,c in enumerate(cores) if exact_low(a,b,c))
        rows.append(dict(idx=i,phase_index=begin_phase,phase_end=end_phase,state=nominal_state(begin_phase,end_phase),
                         begin_tick=tick-sample,end_tick=tick,period=period,next_period=next_period,
                         max_wait=maximum,dominant=core,dominant_misses=counts[core] if core is not None else None,
                         dominant_wait_ps=waits[core] if core is not None else None,
                         zero_cores=counts.count(0),signal=signal,level=level,streak=streak,low_mask=format(mask,"x"),
                         gt_t=int(severe_t),strong_t_32=int(strong_t),severe_crossed=int(crossed),severe_eligible=int(eligible),
                         actionable=int(legal),asked=asked,ordinary_asked=ordinary,
                         ordinary_next=max(8,min(68,period+ordinary)),
                         severe_changed=int(eligible and next_period!=max(8,min(68,period+ordinary))),
                         filtered=int(live and signal=="U" and not asked),
                         guard_rejected=int(crossed and not eligible),clamped=int(live and next_period!=period+asked),
                         upper_blocked=int(legal and asked>0 and next_period==period),
                         lower_blocked=int(legal and asked<0 and next_period==period),
                         applied_delta=next_period-period if legal else 0,
                         **{k:a[v] for k,v in cpu.items()}, **{f"base_{k}":b[v] for k,v in cpu.items()},
                         **{f"{c}_wait_ratio":ratio for c,ratio in zip(cores,ratios,strict=True)}))
        period = next_period
    return rows
