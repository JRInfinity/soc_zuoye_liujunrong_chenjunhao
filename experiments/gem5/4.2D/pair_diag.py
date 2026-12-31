
"""Compare actually applied schedules and report the separate same-sample C2 arithmetic."""
from prepare import DIR, SOURCE, read_csv, source_run, write_csv
from run import latest
from regression import capture, snapshots

def main():
    summaries = read_csv(DIR/"summary.csv")
    out = []
    for row in summaries:
        case, mode, state, period = (row[k] for k in ("case","mode","phase_us","sample_us"))
        if not mode.startswith("c3"):
            continue
        control_case=f"p{state}-c2" if period=="100" else f"p{state}-s{period}-c2"
        reference=source_run(control_case) if period=="100" else latest(control_case)
        run=latest(case)
        after=read_csv(run/"control_samples.csv")
        before=read_csv(reference/("segments_100us.csv" if period=="100" else "control_samples.csv"))
        assert len(after)==len(before)
        first_period=first_next=first_signal=None
        differs=0
        for i,(a,b) in enumerate(zip(after,before,strict=True),1):
            assert a["end_tick"]==b["end_tick"]
            if a["max_wait"]!=b["max_wait"] and first_signal is None:
                first_signal=i,a,b
            if a["period"]!=b["period"]:
                differs+=1
                if first_period is None:
                    first_period=i,a,b
            if i<len(after) and a["next_period"]!=b["next_period"] and first_next is None:
                first_next=i,a,b
        matching=""
        if mode=="c3guard" and differs==0:
            native, historic=capture(run),capture(reference)
            matching=int(native==historic and snapshots(run)==snapshots(reference))
            assert matching==1,case
        first_wait=first_signal[0] if first_signal else ""
        when,a,b=first_next if first_next else ("",{}, {})
        out.append(dict(case=case,reference=control_case,sample_us=period,period_different_samples=differs,
                        first_period_diff=first_period[0] if first_period else "",
                        first_wait_diff=first_wait,first_next_diff=when,next_decision_tick=a.get("end_tick",""),
                        our_active=a.get("period",""),our_next=a.get("next_period",""),
                        c2_active=b.get("period",""),c2_next=b.get("next_period",""),
                        source_cpu=a.get("dominant",""),our_wait=a.get("max_wait",""),
                        our_misses=a.get("dominant_misses",""),qualifying=a.get("severe_eligible",""),
                        guard_raw_match_if_same_period=matching))
    write_csv(DIR/"policy_first_difference.csv",out)

if __name__=="__main__":
    main()
