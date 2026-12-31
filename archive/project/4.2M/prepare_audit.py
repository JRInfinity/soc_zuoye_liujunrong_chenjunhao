"""Adapt only the audited 4.3A offline functions needed by this batch."""
from pathlib import Path
import difflib

B=Path(__file__).resolve().parent
old=(B.parent/"4.3A/audit_probe.py").read_text()
src=old[:old.index("\ndef residual(")]

def change(anchor,replacement):
    global src
    assert src.count(anchor)==1,anchor
    src=src.replace(anchor,replacement)

change("    points = csv_rows(historical(case) / \"snapshots_100us.csv\")\n",'''
    if case.kind=="calibration":
        integer = parse_stats(historical(case),set())
        keys = set().union(*(p.keys() for p in integer.values()))
        assert sorted(integer)==list(range(STEP,101*STEP,STEP))
        return [dict(end_tick=25_000_000_000+t,**{k:p.get(k,0) for k in keys})
                for t,p in sorted(integer.items())],keys
    points = csv_rows(historical(case) / "snapshots_100us.csv")
'''.lstrip("\n"))
change('    keys = original_point_keys(case)[1]\n    orig_points = csv_rows(historical(case)/"snapshots_100us.csv")',
       "    orig_points, keys = original_point_keys(case)")
change('    else:\n        assert not edges\n    hardware = config(run/"config.ini")',
       '    else:\n        assert not edges and all(s["after"]==[0,0] for s in snapshots)\n    hardware = config(run/"config.ini")')
change('        if case.kind in ("regression","baseline") or case.mode=="none" or ordinal*STEP <= case.onset_us*US:',
       '        if case.kind in ("regression","calibration"):')
change('        if case.name=="regression-p100-c2":',
       '        if case.name=="m-p100-old-c2":')
a=src.index("        if meta[\"feedback\"]:")
b=src.index("        sf,bf,ef =",a)
oldbranch=src[a:b]
src=src[:a]+'''        if case.kind=="matched":
            feedback_high_streak = independently_recompute_matched(
                case,b,a,meta,ordinal,feedback_high_streak)
        elif meta["feedback"]:
'''+oldbranch.split("\n",1)[1]+src[b:]
src+='''
def independently_recompute_matched(case,b,a,meta,ordinal,streak):
    """Compute from the raw passive counters, independent of the live controller."""
    reading=meta["feedback"][ordinal-1]
    tuples=[diff(a["cpu"][i],b["cpu"][i],CORE) for i in range(4)]
    calibration=json.loads((BATCH/"target_calibration.json").read_text())["cores"]
    assert meta["matched_calibration"]==calibration and meta["feedback_signal"]=="matched_target"
    means=[c["wait"]/c["targets"] for c in calibration]
    assert meta["calibration_wait_ps"]==means
    ratios=[(c["target_ticks"]/c["targets"])/means[i] if c["targets"] else None
            for i,c in enumerate(tuples)]
    assert all(c["targets"] or c["target_ticks"]==0 for c in tuples)
    maximum=max((r for r in ratios if r is not None),default=None)
    dominant=ratios.index(maximum) if maximum is not None else None
    high=maximum is not None and maximum>1.12
    streak=streak+1 if high else 0
    threshold={"c2":None,"c3p8":5.349676061813812,"c3ref":1.30}[case.mode]
    assert meta["severe_threshold"]==threshold
    fast=threshold is not None and maximum is not None and maximum>threshold
    period=b["gate"]["period"]
    if fast:
        step,decision=8,"severe"
    elif streak>=2:
        step,decision=4,"confirmed"
    elif maximum is None:
        step,decision=0,"missing"
    elif maximum<1.05:
        step,decision=-4,"recover"
    else:
        step,decision=0,"unconfirmed" if high else "hold"
    after=max(8,min(68,period+step))
    apply=ordinal<len(meta["feedback"])
    assert reading==dict(tick=b["tick"],period_cycles=period,core_wait_ratios=ratios,
                         next_period_cycles=after,targets=[c["targets"] for c in tuples],
                         wait_ticks=[c["target_ticks"] for c in tuples],
                         max_wait=maximum,dominant=dominant,streak=streak,fast=fast,
                         decision=decision,requested_step=step,clipped=after!=period+step,
                         applied_delta=after-period if apply else 0,applied=apply,
                         first_pending_slot=b["gate"]["next_slot"]), (case.name,ordinal,reading,tuples)
    if apply:
        assert meta["feedback"][ordinal]["period_cycles"]==after
    assert len(meta["feedback"])==400
    return streak
'''
(B/"audit_probe.py").write_text(src,newline="\n")
(B/"offline_audit.patch").write_text("".join(difflib.unified_diff(
    old.splitlines(keepends=True),src.splitlines(keepends=True),
    "a/audit_probe.py","b/audit_probe.py")),newline="\n")
