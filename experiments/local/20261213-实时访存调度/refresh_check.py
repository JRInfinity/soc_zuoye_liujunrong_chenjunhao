"""Cross-check the 17 ms Display deadline tables against earlier case records."""
from __future__ import annotations

from itertools import product

from audit import rows, bycase, eq
from compare import write

CASES=("slack","slack_npu_rr","guard1024")
BANDS=("0-<100","100-<200","200-<300","300-<400","400-<600","600+")


def validate_anchor(case,summary,anchor):
    old=bycase("dram_path.csv")[summary["source_dir"].split("/")[-1]]
    assert anchor["category"]=="accepted_late"
    assert int(anchor["last_accept_sequence"])<int(anchor["deadline_sequence"])<int(anchor["last_response_sequence"])
    assert anchor["last_offset"]==anchor["latest_observed_offset"]=="5696"
    assert anchor["last_due_at_accept"]=="1" and anchor["last_refreshing_at_accept"]=="0"
    assert int(anchor["last_address"],16)==int(old["addr"],16)==0x7c000+int(old["line"])%64*5760+5696
    assert int(anchor["response_count"])*64==int(old["rt_bytes"])
    for k in ("line","deadline_tick"):
        eq(anchor[k],old[k])
    for k in ("rank","bank","row","grant_tick","accept_tick"):
        eq(anchor["last_"+k],old[k])
    eq(anchor["last_response_tick"],old["callback_tick"])
    eq(int(anchor["last_accept_to_response_ticks"])/1000,old["accept_to_callback_ns"])
    eq(int(anchor["last_response_minus_deadline_ticks"])/1000,-float(old["deadline_margin_ns"]))
    assert summary["first_underflow_tick"]==anchor["deadline_tick"]


def validate():
    table=bycase("refresh_summary.csv")
    anchors=bycase("refresh_anchors.csv")
    cross=bycase("cross_results.csv")
    guard=bycase("guard_open.csv")["open-f75-original-g1024"]
    strata=rows("refresh_strata.csv")
    assert set(table)==set(CASES) and set(anchors)==set(CASES[:2])
    index={(r["case"],r["margin_ns"],int(r["due_at_accept"])):r for r in strata}
    assert len(index)==len(strata)==36 and set(index)==set(product(CASES,BANDS,(0,1)))
    for case,m in table.items():
        def n(k):
            return int(m[k])
        assert (n("matched_intervals"),n("matched_fields"))==(170,61)
        assert n("deadline_lines")==1377==n("on_time")+n("underflows")
        assert n("underflows")==n("grant_incomplete")+n("accept_incomplete")+n("accepted_late")
        assert n("accept_incomplete")==n("accepted_fragments_right_censored")==0
        assert n("same_tick_ontime_responses")==n("same_tick_late_responses")==0
        assert n("accepted_last_late")+n("accepted_earlier_only_late")==n("accepted_late")
        assert n("accepted_last_and_earlier_late")<=n("accepted_last_late")
        if case in anchors:
            validate_anchor(case,m,anchors[case])
            earlier=cross[m["source_dir"].split("/")[-1]]
            assert n("underflows")==int(earlier["display_losses"])
            assert n("accepted_late")==int(earlier["display_all_granted_at_miss"])
            assert n("on_time")==int(earlier["display_delivered"])
        else:
            earlier=guard
            assert n("underflows")==int(earlier["display_loss"])==0
            assert not m["first_underflow_tick"]
        assert n("slots")==int(earlier["slots"]) and n("grants")==int(earlier["grants"])
        for rank in range(2):
            def cnt(field):
                return n(f"rank{rank}_"+field)
            assert cnt("due_in_roi")==cnt("refresh_started_from_roi_due")==cnt("refresh_done_from_roi_due")==2183
            assert cnt("open_at_roi_end")==cnt("preroll_orphan_events")==0
        for group,den in (("ontime",n("on_time")),("late",n("accepted_late"))):
            assert n(group+"_last_response_n")==den and n(group+"_last_censored")==0
            assert 0<=n(group+"_refreshing_at_accept")<=n(group+"_due_at_accept")<=den
            for measure in ("last_response","margin"):
                q=[m[f"{group}_{measure}_{v}_ns"] for v in ("p50","p95","p99","max")]
                if den:
                    vals=list(map(float,q))
                    assert vals==sorted(vals) and vals[0]>=0
                else:
                    assert not any(q)
        if n("grant_incomplete"):
            a,b,c=(n("grant_incomplete_missing_"+k) for k in ("p50","p95","max"))
            assert 1<=a<=b<=c<=90 and n("grant_incomplete")<=n("grant_incomplete_missing_total")<=c*n("grant_incomplete")
        obs=[r for r in strata if r["case"]==case]
        for r in obs:
            assert 0<=int(r["any_late_refreshing_overlap"])<=int(r["any_late_due_overlap"])<=int(r["underflows"])<=int(r["lines"])
            assert int(r["last_late"])+int(r["earlier_only_late"])==int(r["underflows"])
            assert int(r["refreshing_at_accept"])<=int(r["lines"])*int(r["due_at_accept"])
        def tally(field):
            return sum(int(r[field]) for r in obs)
        assert tally("lines")==n("on_time")+n("accepted_late")
        assert tally("underflows")==n("accepted_late") and tally("last_late")==n("accepted_last_late")
        assert tally("earlier_only_late")==n("accepted_earlier_only_late")
        assert tally("refreshing_at_accept")==n("ontime_refreshing_at_accept")+n("late_refreshing_at_accept")
        assert tally("due_after_accept")==n("ontime_due_after_accept")+n("late_due_after_accept")
        assert sum(int(x["lines"]) for x in obs if int(x["due_at_accept"]))==n("ontime_due_at_accept")+n("late_due_at_accept")
        assert sum(int(x["underflows"]) for x in obs if int(x["due_at_accept"]))==n("late_due_at_accept")
        for kind in ("due","refreshing"):
            field="any_late_"+kind+"_overlap"
            assert tally(field)==n("accepted_losses_"+field)
            assert n("all_losses_"+field)==tally(field)+n("grant_incomplete_observed_late_"+kind+"_overlap")
        print(case,n("deadline_lines"),"deadlines,",n("grant_incomplete"),"grant incomplete,",
              n("accepted_late"),"accepted late,",n("on_time"),"on time")
    p,=rows("refresh_pair.csv")
    a,b=table["slack"],table["guard1024"]
    assert a["slots"]==b["slots"] and a["grants"]==b["grants"]
    assert int(p["same_track_lines"])==int(a["deadline_lines"])
    assert int(p["both_accepted"])==int(a["accepted_late"])+int(a["on_time"])
    assert int(p["guard_higher_margin_band"])<=int(p["guard_wider_margin"])<=int(p["both_accepted"])
    assert int(p["guard_completed_acceptance_after_old_incomplete"])==int(a["grant_incomplete"])
    assert int(p["guard_rescued_original_underflows"])==int(a["underflows"])
    assert int(p["guard_rescued_original_underflows_with_earlier_accept"])==int(a["accepted_late"])
    line,=rows("refresh_guard_381.csv")
    anchor=anchors["slack"]
    assert line["line"]==anchor["line"] and line["deadline_tick"]==anchor["deadline_tick"]
    assert line["slack_margin_ticks"]==anchor["last_accepted_margin_ticks"]
    assert line["slack_category"]==anchor["category"] and line["guard_category"]=="on_time"
    assert int(line["guard_margin_ticks"])-int(line["slack_margin_ticks"])==int(line["delta_margin_ticks"])==660000
    assert line["original_underflow"]==line["both_accepted"]==line["higher_margin_band"]=="1" and line["guard_underflow"]=="0"

    # Pool the two loss-bearing paths for counting, never as independent trials.
    summary=[]
    for band,e in product(BANDS,(0,1)):
        def combine(k):
            return sum(int(index[case,band,e][k]) for case in CASES[:2])
        lines=combine("lines")
        losses=combine("underflows")
        summary.append(dict(margin_ns=band,due_at_accept=e,fully_accepted_lines=lines,
                            underflows=losses,loss_pct=round(100*losses/lines,6) if lines else "",
                            late_active_refresh_overlap=combine("any_late_refreshing_overlap")))
    write("refresh_bands_combined.csv",summary)
    def pooled(k):
        return sum(int(table[c][k]) for c in CASES[:2])
    print("Two prior paths:",pooled("underflows"),"losses,",
          pooled("accepted_late"),"fully accepted,",pooled("all_losses_any_late_refreshing_overlap"),"active overlaps.")
    for row in summary:
        if row["margin_ns"] in ("0-<100","300-<400"):
            print(row["margin_ns"],"due =",row["due_at_accept"],row["underflows"],"/",row["fully_accepted_lines"])


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    validate()
