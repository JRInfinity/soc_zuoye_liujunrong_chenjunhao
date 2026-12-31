#!/usr/bin/env python3
"""Read finite NPU request evidence without gem5.  Supports .gz simulation logs.

python3 engineering/parse_trace.py CASE/simulation.log --out CASE/trace_audit
Optional --tiles 2 requires complete tiles 0 and 1 per observed NPU.
All checks use observed records.  This does not reconstruct absent events.
"""
from __future__ import annotations
import argparse
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path


def open_text(path):
    return gzip.open(path, "rt", encoding="utf-8", errors="replace") if str(path).endswith(".gz") else open(path, encoding="utf-8", errors="replace")


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def file_sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse(path, tiles=None):
    requests = {}
    tile_events = defaultdict(dict)
    releases = {}
    sequence = defaultdict(int)
    failures = []
    source_records = defaultdict(int)

    def expect(condition, text):
        if not condition:
            failures.append(text)

    with open_text(path) as f:
        for lineno, raw in enumerate(f, 1):
            tag, _, tail = raw.strip().partition(" ")
            if tag not in ("NPU_REQUEST", "NPU_TILE", "NPU_RELEASE"):
                continue
            try:
                row = dict(part.split("=", 1) for part in tail.split())
                source = row["source"]
                for key in row.keys() - {"source", "event", "kind"}:
                    row[key] = int(row[key], 0)
                seq = row["sequence"]
                expect(seq > sequence[source], f"line {lineno}: non-increasing per-device sequence")
                sequence[source] = seq
                source_records[source] += 1
                if tag == "NPU_TILE":
                    tile_events[(source, row["tile"])][row["event"]] = row
                elif tag == "NPU_RELEASE":
                    key = (source, row["tile"])
                    expect(key not in releases, f"line {lineno}: duplicate output release {key}")
                    releases[key] = row
                else:
                    key = (source, row["id"])
                    req = requests.setdefault(key, {"identity": row, "events": []})
                    for field in ("kind", "tile", "slot", "line", "addr", "bytes", "ready", "grant"):
                        expect(req["identity"][field] == row[field], f"line {lineno}: changing request identity {key} {field}")
                    req["events"].append(row)
            except Exception as exc:
                failures.append(f"line {lineno}: invalid evidence: {exc}")

    request_rows = []
    by_tile = defaultdict(list)
    for (source, ident), request in sorted(requests.items()):
        meta = request["identity"]
        events = request["events"]
        names = [e["event"] for e in events]
        counts = {name: names.count(name) for name in ("grant", "attempt", "rejected", "retry", "accepted", "response")}
        prefix = f"{source} request {ident}"
        expect(counts["grant"] == 1 and names[0] == "grant", prefix + ": must start with one grant")
        expect(counts["accepted"] <= 1 and counts["response"] <= 1, prefix + ": duplicate accept/response")
        expect(counts["attempt"] == counts["rejected"] + counts["accepted"], prefix + ": attempts != rejected + accepted")
        if counts["accepted"]:
            expect(counts["retry"] == counts["rejected"], prefix + ": completed reject/retry chain mismatch")
        else:
            expect(counts["retry"] in (counts["rejected"], counts["rejected"] - 1), prefix + ": retained retry chain mismatch")
        last_tick = -1
        state = "new"
        for event in events:
            expect(event["tick"] >= last_tick, prefix + ": event tick reversal")
            last_tick = event["tick"]
            name = event["event"]
            if name == "grant":
                expect(event["ready"] <= event["grant"] == event["tick"], prefix + ": invalid ready/grant ordering")
                state = "granted"
            elif name == "attempt":
                expect(state in ("granted", "retry"), prefix + ": attempt without grant/retry")
                state = "attempt"
            elif name == "rejected":
                expect(state == "attempt", prefix + ": rejection without attempt")
                state = "rejected"
            elif name == "retry":
                expect(state == "rejected", prefix + ": callback without rejected packet")
                state = "retry"
            elif name == "accepted":
                expect(state == "attempt" and event["accept"] == event["tick"], prefix + ": invalid acceptance")
                state = "accepted"
            elif name == "response":
                expect(state == "accepted" and event["tick"] >= event["accept"], prefix + ": invalid response")
                state = "response"
            else:
                failures.append(prefix + ": unknown event " + name)
        at = {e["event"]: e["tick"] for e in events}
        result = {"source": source, "id": ident, **{k: meta[k] for k in ("kind", "tile", "slot", "line", "addr", "bytes", "ready", "grant")},
                  "attempts": counts["attempt"], "rejections": counts["rejected"], "retries": counts["retry"],
                  "first_attempt": next((e["tick"] for e in events if e["event"] == "attempt"), ""),
                  "accepted": at.get("accepted", ""), "response": at.get("response", ""),
                  "ready_to_grant": meta["grant"] - meta["ready"],
                  "grant_to_accept": at["accepted"] - meta["grant"] if "accepted" in at else "",
                  "accept_to_response": at["response"] - at["accepted"] if "response" in at else "",
                  "final_state": state}
        request_rows.append(result)
        if meta["kind"] != "weight":
            by_tile[(source, meta["tile"])].append(result)

    tile_rows = []
    observed_sources = sorted(source_records)
    for key, reqs in sorted(by_tile.items()):
        source, tile = key
        ev = tile_events[key]
        reads = [r for r in reqs if r["kind"] == "input"]
        writes = [r for r in reqs if r["kind"] == "output"]
        released = releases.get(key)
        start = ev.get("compute_start", {}).get("tick", "")
        done = ev.get("compute_done", {}).get("tick", "")
        if start != "" and done != "":
            descriptor = ev["compute_start"]
            expect(done - start == descriptor["compute_cycles"] * descriptor["clock_period"], f"{key}: compute duration differs from model input")
        if released:
            expect(len(reads) == 4 and len(writes) == 16, f"{key}: completed tile must have 4 reads and 16 writes")
            expect(sorted(r["line"] for r in reads) == list(range(4)), f"{key}: incomplete/duplicate input lines")
            expect(sorted(r["line"] for r in writes) == list(range(16)), f"{key}: incomplete/duplicate output lines")
            expect(all(r["response"] != "" for r in reqs), f"{key}: release with unacknowledged requests")
            expect(released["issued"] == released["responses"] == 16, f"{key}: release before 16 responses")
            expect(released["tick"] == max(r["response"] for r in writes), f"{key}: release differs from last response")
        if done != "":
            expect(all(r["ready"] == done and r["grant"] >= done for r in writes), f"{key}: block output not ready at compute_done")
        tile_rows.append({"source": source, "tile": tile, "input_requests": len(reads), "write_requests": len(writes),
            "compute_start": start, "compute_done": done,
            "first_ready": min((r["ready"] for r in writes), default=""),
            "first_grant": min((r["grant"] for r in writes), default=""),
            "last_response": max((r["response"] for r in writes if r["response"] != ""), default=""),
            "release": released["tick"] if released else "", "complete": int(bool(released))})
    for source in observed_sources:
        weights = [r for r in request_rows if r["source"] == source and r["kind"] == "weight"]
        expect(len(weights) == 4 and sorted(r["line"] for r in weights) == list(range(4)), source + ": must observe four weight reads")
        if tiles is not None:
            for tile in range(tiles):
                expect((source, tile) in releases, f"{source}: requested complete tile {tile} not observed")
    expect(bool(request_rows), "no NPU_REQUEST evidence present")
    audit = {"input": str(path), "input_bytes": path.stat().st_size,
             "input_sha256": file_sha(path),
             "sources": observed_sources, "requests": len(request_rows), "tiles": len(tile_rows),
             "released_tiles": sum(r["complete"] for r in tile_rows),
             "request_trace_records": dict(source_records), "errors": len(failures), "failures": failures}
    return request_rows, tile_rows, audit


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("log", type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--tiles", type=int)
    args = p.parse_args()
    if args.out.exists() and any(args.out.iterdir()):
        raise RuntimeError("output directory is not empty; refusing to overwrite prior audit")
    args.out.mkdir(parents=True, exist_ok=True)
    reqs, tiles, audit = parse(args.log, args.tiles)
    write_csv(args.out / "requests.csv", list(reqs[0]) if reqs else ["source", "id"], reqs)
    write_csv(args.out / "tiles.csv", list(tiles[0]) if tiles else ["source", "tile"], tiles)
    (args.out / "trace_audit.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in audit.items() if k != "failures"}, indent=2))
    if audit["errors"]:
        for failure in audit["failures"]:
            print("ERROR " + failure)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
