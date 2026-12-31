"""Collect measured clock and identity evidence for each selected trajectory."""
from collections import Counter
import json

from audit_cases import START, marks, slots_exact
from native_support import US, csv_rows, table
from prefix_check import read_series
from runner_support import BATCH
from schedule import G, HOLD, ROI

def main():
    receipts=csv_rows(BATCH/"summary.csv")
    sources=csv_rows(BATCH/"prefix_detail.csv")
    prefixes={r["case"]:r for r in sources}
    clocks=[]
    for r in receipts:
        f=BATCH/r["run"]
        info=json.loads((f/"run.json").read_text())
        native=json.loads((f/"audit.json").read_text())
        before,early,switches,schema=read_series(f)
        edges=[p for p in early.values() if p["edge"]]
        differences=[]
        for s in before:
            e=early[s["tick"]]
            diff=s["gate"]["slots"]-e["gate"]["slots"]
            assert diff==int(e["gate"]["next_slot"]==s["tick"])
            differences.append(diff)
        assert (before[0]["tick"],before[-1]["tick"])==(START,START+ROI*US)
        if r["kind"]=="B":
            begin=int(r["t"])
            es,ee=edges
            g=early[START+(begin+G)*US]
            assert (es["tick"],ee["tick"])==(START+begin*US,START+(begin+HOLD)*US)
            pause_edges=dict(pause_tick=es["tick"],measure_begin_tick=g["tick"],resume_tick=ee["tick"],
                next_at_pause_ps=es["gate"]["next_slot"]-es["tick"],
                next_at_resume_ps=ee["gate"]["next_slot"]-ee["tick"],
                coincident_pause=int(es["gate"]["next_slot"]==es["tick"]),
                coincident_resume=int(ee["gate"]["next_slot"]==ee["tick"]))
            if r["origin"]=="new":
                p=prefixes[r["case"]]
                assert int(p["onset_slot_offset_ps"])==pause_edges["next_at_pause_ps"]
                assert int(p["release_slot_offset_ps"])==pause_edges["next_at_resume_ps"]
        else:
            assert not edges
            pause_edges={}
        n=Counter(s["cpu"] for s in switches)
        err={f"max_error_cpu{i}_ps":max(s["error_ps"] for s in switches if s["cpu"]==i) for i in (1,3)}
        assert len(n)==2 and max(err.values())<US
        clocks.append(dict(case=r["case"],input=r["input"],arm=r["arm"],start_tick=START,end_tick=START+ROI*US,
            roi_limit=info["cause"],clock_ps=info["clock_period_ticks"],first_slot_ps=native["first_slot_ps"],
            post_minus_pre_max=max(differences),post_minus_pre_one=sum(differences),coarse_anchors=len(before),
            pre_event_samples=len(early),hard=sum(p["hard"] for p in early.values()),
            marks_cpu1=n[1],marks_cpu3=n[3],**err,**pause_edges))
    table(BATCH/"clock_audit.csv",clocks)

if __name__=="__main__":
    main()
