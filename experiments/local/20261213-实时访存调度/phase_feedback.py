"""Reconstruct the 75 Hz / 256-cycle gate paths from the archived CPU decisions."""
from __future__ import annotations

from collections import Counter
from itertools import product
from statistics import mean

from audit import bycase
from compare import write


def check():
    inputs=bycase("phase_feedback.csv")
    performance=bycase("phase_holdout.csv")
    halves=bycase("phase_devices.csv")
    assert set(inputs)=={f"f75-c256-{ph}-{p}" for ph,p in product(("original","half"),("rt","guard1024"))}
    results=[]
    for key,r in sorted(inputs.items()):
        m,d=performance[key],halves[key]
        periods=list(map(int,r["periods"].split("|")))
        cores,decisions=r["worst_cores"],r["feedback"]
        limit=int(m["cap"])
        assert len(periods)==len(cores)==len(decisions)==340
        assert periods[0]==24 and max(periods)==int(m["peak_period"])<=limit==68
        assert set(decisions)<={"U","D","H"} and set(cores)<=set("0123")
        updated=[min(limit,p+4) if z=="U" else max(8,p-4) if z=="D" else p
                 for p,z in zip(periods,decisions,strict=True)]
        assert updated[:-1]==periods[1:], key
        pre_slots=int(d["pre_slots"])
        pre_tiles=int(d["pre_npu0"])+int(d["pre_npu1"])
        total_tiles=int(m["npu0_tiles"])+int(m["npu1_tiles"])
        for start in (0,170):
            stop=start+170
            s=periods[start:stop]
            labels=decisions[start:stop]
            selected=cores[start:stop]
            counts=Counter(labels)
            changes=Counter()
            requests=Counter()
            for i in range(start,stop):
                if decisions[i]=="U":
                    requests[int(cores[i])]+=1
                    if updated[i]>periods[i]:
                        changes[int(cores[i])]+=1
            slots=pre_slots if not start else int(m["slots"])-pre_slots
            tiles=pre_tiles if not start else total_tiles-pre_tiles
            ideal=sum(100000/p for p in s)
            # At the gate a pending opportunity may straddle the next 100 us.
            # This estimate is used only as a unit consistency check.
            assert abs(ideal-slots)<=len(s)*2
            assert sum(changes.values())<=sum(requests.values())==counts["U"]
            assert sum(updated[i]-periods[i] for i in range(start,stop))==updated[stop-1]-s[0]
            item=dict(case=key,begin_us=start*100,end_us=stop*100,
                      measured_slots=slots,tiles=tiles,mean_active_cycles=round(mean(s),6),
                      peak_cycles=max(s),slices_at_68=s.count(68),slices_at_least_56=sum(v>=56 for v in s),
                      up_requests=counts["U"],down_requests=counts["D"],hold_requests=counts["H"],
                      effective_up_decisions=sum(changes.values()),blocked_up_decisions=counts["U"]-sum(changes.values()))
            for i in range(4):
                item[f"cpu{i}_worst_count"]=selected.count(str(i))
                item[f"cpu{i}_up_requests"]=requests[i]
                item[f"cpu{i}_effective_up"]=changes[i]
            results.append(item)
            print(key,start,"slots",slots,"tiles",tiles,"at 68",s.count(68),"at least 56",item["slices_at_least_56"],
                  "up requests",dict(requests),"effective up",dict(changes))
        if m["phase"]=="original":
            assert max(periods[:170])==(56 if m["policy"]=="rt" else 44)
    write("phase_feedback_halves.csv",results)
    print("Checked four 340-slice gate paths, including all 1,356 observed transitions.")


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    check()
