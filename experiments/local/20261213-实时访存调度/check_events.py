"""Verify the two recorded first underflows and recreate the local timing table."""
from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
FRAGMENT = 64
LINE_BYTES = 5760
TICKS_PER_NS = 1000
NAMES = {381: "slack", 270: "slack-npu-rr"}


def events():
    grouped = {n: [] for n in NAMES}
    for row in (DATA / "first_deadlines.log").read_text().splitlines():
        values = dict(x.split("=") for x in row.split()[1:])
        assert values["source"] == "system.stream1"
        rec = {k: v if k in ("event", "source") else int(v) for k, v in values.items()}
        if rec not in grouped[rec["line"]]:
            grouped[rec["line"]].append(rec)
    for idx, items in grouped.items():
        items.sort(key=lambda v: v["tick"])
        def one(event, offset=None):
            found = [e for e in items if e["event"] == event and (offset is None or e["offset"] == offset)]
            if len(found) != 1:
                raise ValueError(f"{idx=} {event=} {offset=} found={len(found)}")
            return found[0]
        loss = one("underflow")
        deadline = loss["deadline"]
        last = LINE_BYTES - FRAGMENT
        grant, accept, response = (one(k, last)["tick"] for k in ("grant", "accept", "response"))
        assert grant <= accept < deadline < response
        assert loss["tick"] == deadline and loss["issued"] == LINE_BYTES
        assert loss["received"] < LINE_BYTES and loss["received"] % FRAGMENT == 0
        assert one("release_expired")["tick"] == response
        late = [x for x in items if x["event"] == "response" and x["tick"] > deadline]
        assert len(late) == len({v["offset"] for v in late}) == (LINE_BYTES-loss["received"]) // FRAGMENT
        assert [x["received"] for x in late] == list(range(loss["received"] + FRAGMENT, LINE_BYTES + 1, FRAGMENT))
        # Display epoch = measurement start for these baseline runs. Validate against the line clock.
        delta = ((idx + 1) * 10**12 + 81000 - 1) // 81000
        assert deadline - delta == 18_495_144_000, (deadline - delta)
        yield dict(policy=NAMES[idx], actual_fps=75, track_fps=75, display_line_id=idx,
                   elapsed_us=delta / 1e6, issued_at_deadline=loss["issued"] // FRAGMENT,
                   arrived_at_deadline=loss["received"] // FRAGMENT,
                   last_grant_ns=(grant-deadline) / TICKS_PER_NS,
                   last_accept_ns=(accept-deadline) / TICKS_PER_NS,
                   final_response_ns=(response-deadline) / TICKS_PER_NS,
                   last_request_accept_to_response_ns=(response-accept) / TICKS_PER_NS,
                   late_responses_ns="/".join(str((x["tick"]-deadline)/TICKS_PER_NS) for x in late))


def interventions():
    first = list(events())
    lines = (DATA / "intervention_deadlines.log").read_text().splitlines()
    items = [dict(x.split("=") for x in line.split()[1:]) for line in lines]
    for base in first:
        idx = base["display_line_id"]
        data = [x for x in items if int(x["line"]) == idx]
        assert all(x["source"] == "system.stream1" for x in data)
        def one(event, offset=None):
            match = [x for x in data if x["event"] == event and (offset is None or int(x["offset"]) == offset)]
            assert len(match) == 1
            return match[0]
        final = one("consume")
        deadline = int(final["deadline"])
        assert deadline == int(final["tick"]) == round(base["elapsed_us"]*1e6) + 18_495_144_000
        assert int(final["received"]) == int(final["issued"]) == LINE_BYTES
        last = LINE_BYTES - FRAGMENT
        grant, accept, response = (int(one(k, last)["tick"]) for k in ("grant", "accept", "response"))
        assert grant <= accept <= response < deadline
        assert int(one("response", last)["received"]) == LINE_BYTES
        yield dict(policy=base["policy"], actual_fps=75, track_fps=75, display_line_id=idx,
                   elapsed_us=base["elapsed_us"], issued_at_deadline=90, arrived_at_deadline=90,
                   last_grant_ns=(grant-deadline) / TICKS_PER_NS,
                   last_accept_ns=(accept-deadline) / TICKS_PER_NS,
                   final_response_ns=(response-deadline) / TICKS_PER_NS,
                   last_request_accept_to_response_ns=(response-accept) / TICKS_PER_NS,
                   earlier_return_ns=round(base["final_response_ns"] - (response-deadline)/TICKS_PER_NS, 3))


def export(data, name):
    rows = list(data)
    with (DATA / name).open("w", newline="", encoding="utf-8") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)
    for row in rows:
        print(row)


def main():
    export(events(), "first_deadlines.csv")
    export(interventions(), "intervention_deadlines.csv")


if __name__ == "__main__":
    main()
