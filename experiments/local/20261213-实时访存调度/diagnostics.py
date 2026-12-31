"""Verify the two paired replay designs. All time values use simulated time."""
from __future__ import annotations

from itertools import product

from audit import bycase, eq, rows
from check_events import events, interventions


def tiles(r):
    return int(r["npu0_tiles"]) + int(r["npu1_tiles"])


def passed(r):
    return float(r["min_ipc"]) >= .90 and int(r["isp_loss"]) == int(r["display_loss"]) == 0


def check_totals(r):
    eq(min(float(r[f"cpu{i}_ratio"]) for i in range(4)), r["min_ipc"])
    assert 0 <= float(r["worst_100us_ipc"]) <= float(r["min_ipc"])
    assert 0 <= int(r["grants"]) <= int(r["slots"])
    eq(r["tiles_s"], tiles(r) / .017)
    assert bool(int(r["passes"])) == passed(r)
    trigger, change, from_npu, over_age = (int(r["guard_" + key]) for key in
                                          ("Triggers", "Overrides", "FromNpu", "OverAging"))
    assert 0 <= max(from_npu, over_age) <= change <= trigger <= int(r["grants"])
    if r["variant"] in ("rt", "service4", "service6"):
        assert not trigger
    assert all(0 < float(r[f"npu{i}_max_gap_us"]) <= 17000 for i in (0,1))


def track_replays():
    controls = ("service4", "g512")
    records = bycase("feedback_cross.csv")
    closed = bycase("guard_closed.csv")
    assert set(records) == {f"f90-{v}-on-{t}" for v,t in product(controls,repeat=2)}
    assert sum(r["origin"] == "new" for r in records.values()) == 3
    y = {}
    for t,v in product(controls,repeat=2):
        r = records[f"f90-{v}-on-{t}"]
        assert (int(r["fps"]),r["tape"],r["variant"]) == (90,t,v)
        check_totals(r)
        y[t,v] = tiles(r)
        ref = closed[f"closed-f90-original-{t}"]
        eq(r["slots"], ref["slots"])
        if t == v:
            for k in ("npu0_tiles","npu1_tiles","isp_loss","display_loss","grants","min_ipc","worst_100us_ipc",
                      "cpu0_ratio","cpu1_ratio","cpu2_ratio","cpu3_ratio","guard_Overrides"):
                eq(r[k],ref[k])

    a,b = controls
    diagonal = y[b,b] - y[a,a]
    assert diagonal == -822
    # Two valid orders of intervention. Retain the interaction instead of
    # treating the observed diagonal as a charge per override.
    for t,other in ((a,b),(b,a)):
        direct = y[t,b] - y[t,a]
        on_fixed_policy = y[b,other] - y[a,other]
        assert diagonal == direct + on_fixed_policy
        print(f"Fixed {t} track, delta {direct:+d}. Change track with {other} fixed, {on_fixed_policy:+d}.")
    print("Difference between the two direct effects:",(y[b,b]-y[b,a]) - (y[a,b]-y[a,a]))
    diagonal_checks = bycase("feedback_diagonal.csv")
    assert set(diagonal_checks) == {f"f90-{s}-on-{s}" for s in controls}
    assert all((int(r["intervals"]),int(r["fields"]))==(170,58) for r in diagonal_checks.values())
    first, = rows("feedback_firsts.csv")
    mark = {k:int(v) for k,v in first.items()}
    assert mark["core_wait_ratios"] == mark["first_guard_service4_track"] == mark["first_guard_g512_track"]
    assert mark["next_period_cycles"]+1 == mark["period_cycles"]
    events = rows("feedback_chronology.csv")
    times = {(int(r["slice"]),r["live"]):r for r in events}
    assert set(times) == set(product(set(mark.values()),controls)) and len(times)==len(events)
    for (s,name),r in times.items():
        assert (int(r["start_us"]),int(r["end_us"])) == ((s-1)*100,s*100)
        p = int(r["live_period"])
        ratio = float(r["max_wait_ratio"])
        nxt = min(96,p+4) if ratio > 1.12 else max(8,p-4) if ratio < 1.05 else p
        assert int(r["next_period"]) == nxt
        if (s+1,name) in times:
            assert nxt == int(times[s+1,name]["live_period"])
        if s == mark["core_wait_ratios"]:
            assert int(r["guard_on_this_track"]) == 2 and int(r["guard_from_npu"]) == 0
    j = mark["next_period_cycles"]
    assert float(times[j,a]["max_wait_ratio"]) < 1.05 < float(times[j,b]["max_wait_ratio"])
    assert (int(times[j+1,a]["live_period"]),int(times[j+1,b]["live_period"])) == (40,44)
    print("Checked the 84/96/97 interval decisions and both replay diagonals.")


def aligned_controls():
    fixed = bycase("guard_open.csv")
    added = bycase("aligned_rt.csv")
    assert len(added) == 2 and {int(r["fps"]) for r in added.values()} == {75,90}
    comparisons = {}
    for f,ph in product([75,90],["original","align"]):
        rt = (fixed[f"open-f{f}-original-rt"] if ph == "original" else
              next(r for r in added.values() if int(r["fps"]) == f))
        assert rt["variant"] == "rt"
        group = {v: fixed[f"open-f{f}-{ph}-{v}"] for v in ("service4","g512","g1024")}
        group["rt"] = rt
        for r in group.values():
            eq(r["slots"],404955)
            check_totals(r)
        comparisons[f,ph] = group
        g = group["g1024"]
        delta = (tiles(g)-tiles(rt)) if passed(g) and passed(rt) else "not jointly feasible"
        print(f"{f} Hz {ph} RT vs guard 1024 ns, {tiles(rt)} and {tiles(g)} tiles, delta {delta}.")
    return comparisons


def dram_path():
    records = bycase("dram_path.csv")
    ctx = bycase("dram_context.csv")
    first_rows = {r["display_line_id"]:r for r in events()}
    edits = {r["display_line_id"]:r for r in interventions()}
    assert set(records) == set(ctx) == {f"f75-{p}-{t}" for p,t in
                                        product(("slack","slack-npu-rr"),("track75","pulse40"))}
    timeline = ("grant","accept","enqueue","select","column_reserved","ready","controller_pop",
                "xbar_resp","callback")
    durations = ("grant_to_accept","accept_to_enqueue","queue","select_to_reserved_column",
                 "column_to_ready","ready_to_pop","pop_to_xbar","xbar_to_callback")
    for key,r in records.items():
        c = ctx[key]
        line = int(r["line"])
        orig = key.endswith("track75")
        ref = (first_rows if orig else edits)[line]
        assert ref["policy"] in key and int(r["intervals"]) == (48 if line == 381 else 34)
        assert int(r["matched_counter_fields"]) > 0
        assert int(r["requestor"]) == 22 and int(c["physical_base"],0) == 507904
        assert int(c["stride"]) == 5760 and int(c["ring_slot"]) == line % 64
        address = int(c["physical_base"],0) + int(c["ring_slot"]) * int(c["stride"]) + 5696
        assert int(r["addr"],0) == address == {381:0xd32c0,270:0x91140}[line]
        times = [int(r[f"{k}_tick"]) for k in timeline]
        assert times == sorted(times)
        end = int(r["deadline_tick"])
        assert end == 18_495_144_000 + round(ref["elapsed_us"] * 1e6)
        assert int(r["rt_bytes"]) == ref["arrived_at_deadline"] * 64
        for i,name in enumerate(durations):
            eq(r[name+"_ns"], (times[i+1] - times[i])/1000)
        for i,k in [(0,"last_grant_ns"),(1,"last_accept_ns"),(-1,"final_response_ns")]:
            eq((times[i]-end)/1000, ref[k])
        eq(r["deadline_margin_ns"], -ref["final_response_ns"])
        eq(r["accept_to_callback_ns"], sum(float(r[name+"_ns"]) for name in durations[1:]))
        eq(r["accept_to_callback_ns"], ref["last_request_accept_to_response_ns"])

        if c["rank_refresh_due"]:
            due,start,done = [int(c[f"rank_refresh_{k}"]) for k in ("due","start","done")]
            assert due <= start < done
            overlap = max(0,min(times[3],done)-max(times[2],due)) / 1000
            actual = max(0,min(times[3],done)-max(times[2],start)) / 1000
            assert actual <= overlap <= float(r["queue_ns"])
        else:
            actual = overlap = 0
        eq(overlap, c["rank_refresh_due_to_done_overlap_ns"])
        for direction in ("read","write"):
            sources = c[direction+"s_by_requestor"].split("|")
            assert sum(int(q.rsplit(":",1)[1]) for q in sources if q) == int(c[direction+"_selections_ahead"])
        print(f"{key}: {r['queue_ns']} ns waiting, {actual} ns during active refresh, "
              f"{r['accept_to_callback_ns']} ns accepted to callback.")
    for policy in ("slack","slack-npu-rr"):
        a,b = (records[f"f75-{policy}-{t}"] for t in ("track75","pulse40"))
        for k in ("addr","deadline_tick","rank","bank","row","requestor"):
            assert a[k] == b[k]
        shift = (int(a["accept_tick"])-int(b["accept_tick"]))/1000
        shorter = float(a["accept_to_callback_ns"])-float(b["accept_to_callback_ns"])
        eq(shift+shorter,(int(a["callback_tick"])-int(b["callback_tick"]))/1000)


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    track_replays()
    aligned_controls()
    dram_path()


if __name__ == "__main__":
    main()
