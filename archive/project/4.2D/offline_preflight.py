
"""Exercise arithmetic boundaries and preserve the frozen experiment plan."""
from prepare import DIR, T, write_csv
from run import plan
from sample_metrics import controls, predict_slots

def test(mode, ratios, counts, periods, nexts, scale=1):
    snap=100_000_000
    meta=dict(snapshot_us=100,feedback_sample_us=100,feedback_confirmation=2,
              feedback_severe_threshold=T,feedback_severe_step=8 if mode!="c3p4" else 4,
              feedback_severe_min_misses=32 if mode=="c3guard" else 0,roi_start=0,feedback=[])
    raw=[]
    misses=0
    waits=0
    for i,(ratio,count,period,following) in enumerate(zip(ratios,counts,periods,nexts,strict=True),1):
        misses+=count
        waits+=(int(round(ratio*scale)) if scale!=1 else ratio)*count if count else 0
        raw.append(dict(m=misses,w=waits))
        value=(raw[-1]["w"]-(raw[-2]["w"] if i>1 else 0))/count/scale if count else None
        meta["feedback"].append(dict(tick=i*snap,period_cycles=period,core_wait_ratios=[value],next_period_cycles=following))
    rows=controls(raw,raw,meta,mode,500,100,[float(scale)],{"cpu0_misses":"m","cpu0_wait_ticks":"w"},["cpu0"],lambda *_:False)
    assert all(r["next_period"]==p for r,p in zip(rows,nexts,strict=True))
    assert rows[-1]["applied_delta"]==0
    return rows

def main():
    a=test("c3p8",[T,T+0.01,2,None,2,2],[1,1,1,0,1,1],
           [24,24,32,36,36,36],[24,32,36,36,36,40])
    assert a[0]["gt_t"]==0 and a[1]["streak"]==2 and a[3]["streak"]==0
    b=test("c3guard",[T+0.1,T+0.1,T+0.1],[1,32,1],[24,24,32],[24,32,36])
    assert [r["severe_eligible"] for r in b]==[0,1,0]
    assert b[1]["dominant_misses"]==32 and b[0]["guard_rejected"]==1
    c=test("c3p8",[8]*8,[1]*8,[24,32,40,48,56,64,68,68],[32,40,48,56,64,68,68,68])
    assert c[5]["clamped"]==1 and c[5]["applied_delta"]==4 and c[6]["upper_blocked"]==1
    d=test("c3p4",[1.12,1.05,1.049,1.049,1.049,1.049,1.049],[1]*7,
           [24,24,24,20,16,12,8],[24,24,20,16,12,8,8],scale=1000)
    assert [r["signal"] for r in d[:3]]==list("HHD") and d[-1]["clamped"]==1
    s=list(predict_slots([24,20],50,dict(dma_launch_tick=0,roi_start=50_000_000,clock_period_ticks=1000)))
    assert s[0]["first_due_ps"]==50_016_000 and s[1]["first_due_ps"]==s[0]["next_due_ps"]
    write_csv(DIR/"experiment_plan.csv",[dict(case=c,mode=m,phase_us=p,sample_us=s,
              roi_us=40000,snapshots=800 if s==50 else 400,decisions=0 if m=="cpu-only" else 40000//s)
              for c,m,p,s in plan("all")])
    print("Controller boundary checks passed: equal, strict, minimum samples, streak, missing, caps, final, next slot.")

if __name__=="__main__":
    main()
