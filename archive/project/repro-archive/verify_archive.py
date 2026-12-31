"""Read-only verification of an extracted local package and its optional ZIP."""

import argparse
import csv
import hashlib
import json
import re
import subprocess
import zipfile
from collections import Counter
from itertools import accumulate
from pathlib import Path, PurePosixPath


def check(condition, message):
    if not condition:
        raise SystemExit(f"FAIL: {message}")


def sha(stream):
    hasher = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024*1024), b""):
        hasher.update(chunk)
    return hasher.hexdigest()


def data_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def lf_bytes(data):
    return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")


def manifest(root):
    rows = data_rows(root/"MANIFEST.sha256.csv")
    expected = {r["path"]: r for r in rows}
    check(len(expected) == len(rows) and len(rows) > 100, "manifest count or uniqueness")
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
    check(actual == (expected.keys() | {"MANIFEST.sha256.csv"}), "extracted files differ from manifest")
    for name, record in expected.items():
        path = root/name
        parts = PurePosixPath(name).parts
        check(parts and ".." not in parts and not name.startswith("/") and not path.is_symlink() and
              path.resolve().is_relative_to(root) and path.stat().st_size == int(record["bytes"]), f"member type/size: {name}")
        with path.open("rb") as stream:
            check(sha(stream) == record["sha256"], f"member SHA256: {name}")
    print(f"PASS files SHA256: {len(expected)}")
    return expected


def verify_zip(root, archive, catalog):
    with zipfile.ZipFile(archive) as zipped:
        check(len(zipped.infolist()) == len(catalog)+1 and set(zipped.namelist()) == (catalog.keys() | {"MANIFEST.sha256.csv"}),
              "ZIP membership")
        check(zipped.testzip() is None, "ZIP CRC check")
        for name, row in catalog.items():
            with zipped.open(name) as stream:
                check(sha(stream) == row["sha256"] and zipped.getinfo(name).file_size == int(row["bytes"]), f"ZIP member SHA256: {name}")
        check(zipped.read("MANIFEST.sha256.csv") == (root/"MANIFEST.sha256.csv").read_bytes(), "ZIP manifest content")
    with archive.open("rb") as stream:
        digest = sha(stream)
    sidecar = archive.with_name("zip.sha256")
    if sidecar.is_file():
        check(sidecar.read_text().strip().split() == [digest, archive.name], "ZIP SHA256 sidecar")
    print(f"PASS ZIP CRC and SHA256 of {len(catalog)+1} members; archive SHA256 {digest}")


def check_source(root):
    proj = root/"FinalProject"
    core = data_rows(root/"index/source_sha256.csv")
    check(len(core) == 6, "core source count")
    for row in core:
        data = (proj/row["path"]).read_bytes()
        check(len(data) == int(row["bytes"]) and hashlib.sha256(data).hexdigest() == row["sha256_raw"] and
              hashlib.sha256(lf_bytes(data)).hexdigest() == row["sha256_utf8_lf"], f"core source hashes: {row['path']}")
    python = shell = 0
    for row in data_rows(root/"index/script_inventory.csv"):
        path = root/row["path"]
        with path.open("rb") as content:
            check(sha(content) == row["sha256"], f"script inventory: {row['path']}")
        if path.suffix == ".py" or path.name == "SConscript":
            compile(path.read_bytes(), row["path"], "exec")
            python += 1
        elif path.suffix == ".sh":
            check(subprocess.run(["bash", "-n"], input=lf_bytes(path.read_bytes()), cwd=root).returncode == 0,
                  f"Bash syntax: {row['path']}")
            shell += 1
    for row in data_rows(root/"index/hardcoded_batch_refs.csv"):
        check((root/row["script"]).is_file() and (root/row["referenced_batch"]).is_dir(), f"historical batch pointer: {row}")
    for row in data_rows(root/"index/batch_index.csv"):
        if row["main_table"]:
            check((root/row["main_table"]).is_file() and (root/row["report"]).is_file(), f"indexed evidence: {row['batch']}")
    print(f"PASS six source hash pairs, {python} Python/SConscript and {shell} Bash syntax checks")


def check_order(runs):
    batch = runs/"media-order-cross.public"
    for name, count in (("replay_17ms", 16), ("replay_34ms", 16), ("replay_75hz_256", 4), ("request_conservation", 36),
                        ("fixed_track_accounting", 18), ("decomposition", 9), ("diagonals_34ms", 8), ("diagonals_75hz_256", 2)):
        rows = data_rows(batch/f"{name}.csv")
        check(len(rows) == count, f"cross replay {name} count")
        for r in rows:
            number = lambda k: int(r[k])
            if name.startswith("replay_"):
                check(number("grants") == sum(number(k) for k in ("isp_requests", "display_requests", "npu0_requests", "npu1_requests")) <=
                      number("slots"), f"cross replay grants: {r['case']}")
            if name == "fixed_track_accounting":
                check(number("delta_grants") == -number("delta_idle") and
                      number("delta_grants") - sum(number(k) for k in ("delta_isp_requests", "delta_display_requests",
                          "delta_net_unfinished_credits")) == 20*number("delta_tiles"), "fixed-track conservation")
            if name == "decomposition":
                check(number("direct_rt_track")+number("track_under_guard") == number("diagonal_delta") ==
                      number("track_under_rt")+number("direct_guard_track"), "two decomposition paths")
    print("PASS order-cross: 36 evaluated rows, 10 diagonals, 18 fixed-track identities")


def check_capacity(runs):
    cap = runs/"media-feedback-cap.public"
    phase = runs/"media-phase-generalization.public"
    bounds = {(r["fps"], r["policy"], r["cap"]): r for r in data_rows(phase/"capacity_lower_bound.csv")}
    event_counts = Counter((r["case"], int(r["interval"])) for r in data_rows(cap/"loss_events.csv"))
    summaries = {r["case"]: r for r in data_rows(cap/"results.csv")}
    check(len(summaries) == len(bounds) == 30 and len(data_rows(cap/"precap_pair_audit.csv")) == 15, "capacity outcome counts")
    checked = 0
    for fps in (60, 75, 90, 105, 120):
        group = data_rows(cap/f"raster_slots_f{fps}.csv")
        check(len(group) == 6, "capacity series count")
        for row in group:
            case = f"f{fps}-c16-{row['policy']}-cap{row['cap']}"
            columns = [list(map(int, row["slot_counts"].split("|"))), [int(v, 16) for v in row["isp_raster_deltas"]],
                       [int(v, 16) for v in row["display_raster_deltas"]]]
            raw = data_rows(cap/"intervals"/f"{case}_increments.csv")
            check(all(len(values) == len(raw) == 340 for values in columns), f"capacity series length: {case}")
            losses = []
            for i, stats in enumerate(raw, 1):
                check((columns[0][i-1], columns[1][i-1], columns[2][i-1]) == tuple(int(stats[k]) for k in
                      ("slots", "stream0.rasterLines", "stream1.rasterLines")), f"capacity encoded snapshot: {case}, {i}")
                lost = int(stats["stream0.overflowLines"])+int(stats["stream1.underflowLines"])
                check(lost == event_counts[case, i], f"capacity loss trace: {case}, {i}")
                losses.append(lost)
            check(sum(columns[0]) == int(summaries[case]["slots"]) and sum(losses) ==
                  int(summaries[case]["isp_loss"])+int(summaries[case]["display_loss"]), f"capacity window totals: {case}")
            tokens, isp, display, miss = (list(accumulate(series, initial=0)) for series in (*columns, losses))
            peak, winner = -1, ()
            for span in range(1, 341):
                for begin in range(341-span):
                    end = begin+span
                    limit = max(0, max(0, isp[end]-isp[begin]-3)+max(0, display[end]-display[begin]-3)-(tokens[end]-tokens[begin])//90)
                    observed = miss[end]-miss[begin]
                    check(limit <= observed, f"capacity bound: {case}, {begin}–{end}")
                    if limit > peak:
                        peak, winner = limit, (begin*100, end*100, observed)
                    checked += 1
            expected = bounds[str(fps), row["policy"], row["cap"]]
            check(tuple(int(expected[k]) for k in ("best_lower_bound", "begin_us", "end_us", "actual_loss_in_interval")) ==
                  (peak, *winner) and expected["violations"] == "0" and expected["intervals_checked"] == "57970",
                  f"archived capacity witness: {case}")
    check(checked == 1_739_100, "capacity totals")
    print(f"PASS capacity: 30 groups, {checked} continuous intervals, 0 violations")


def check_phase(runs):
    phase = runs/"media-phase-generalization.public"
    refresh = runs/"display-refresh.public"
    results = data_rows(phase/"results.csv")
    check(len(results) == 24 and sum(r["passes"] == "1" for r in results) == 24 and len(data_rows(phase/"pairs.csv")) == 12,
          "phase matrix results")
    for name, count in (("halves.csv", 48), ("media_state.csv", 48), ("archive_17ms_prefix.csv", 2)):
        check(len(data_rows(phase/name)) == count, f"phase {name} count")
    for row in results:
        case = row["case"]
        raw = data_rows(phase/"intervals"/f"{case}_increments.csv")
        check(len(raw) == 340 and sum(int(seg["slots"]) for seg in raw) == int(row["slots"]), f"phase slices: {case}")
    endpoints = {r["case"]: r for r in data_rows(phase/"endpoints.csv")}
    phase_export = data_rows(refresh/"phase_cpu_compact.csv")
    check(len(phase_export) == 24 and set(endpoints) == {r["case"] for r in phase_export}, "phase CPU export matrix")
    feedback = data_rows(refresh/"phase_75c256_feedback.csv")
    check(len(feedback) == 4, "phase feedback export count")
    for r in feedback:
        path = endpoints[r["case"]]["run"].split("/FinalProject/", 1)[1]
        job = json.loads((runs.parent/path/"run.json").read_text(encoding="utf-8"))
        control = job["feedback"]
        check(len(control) == 340 and [int(p) for p in r["periods"].split("|")] == [c["period_cycles"] for c in control], f"feedback periods: {r['case']}")
        cores, decisions = [], []
        for c in control:
            ratios = c["core_wait_ratios"]
            idx = max(range(4), key=ratios.__getitem__)
            cores.append(str(idx))
            decisions.append("U" if ratios[idx] > 1.12 else "D" if ratios[idx] < 1.05 else "H")
        check("".join(cores) == r["worst_cores"] and "".join(decisions) == r["feedback"], f"feedback dominance: {r['case']}")
    print("PASS phase: 24 × 340 interval rows, 12 pairs, two 17 ms prefix summaries, four feedback tracks")


def check_refresh(runs):
    folder = runs/"display-refresh.public"
    summaries = data_rows(folder/"summary.csv")
    strata = data_rows(folder/"strata.csv")
    fragments = data_rows(folder/"late_fragments.csv")
    check(len(summaries) == 3 and len(strata) == 36, "Display archive summary shape")
    for result in summaries:
        label = result["case"]
        item = folder/"cases"/label/"attempt-01"
        rows = data_rows(item/"display_lines.csv")
        counts = Counter(r["category"] for r in rows)
        check(len(rows) == 1377 and counts["on_time"] == int(result["on_time"]) and
              1377-counts["on_time"] == int(result["underflows"]) and
              all(counts[k] == int(result[k]) for k in ("grant_incomplete", "accept_incomplete", "accepted_late")),
              f"Display deadline counts: {label}")
        for phase in ("due", "refreshing"):
            active = {f["line"] for f in fragments if f["case"] == label and f[f"{phase}_overlap"] == "1"}
            check(len(active) == int(result[f"all_losses_any_late_{phase}_overlap"]), f"Display unique overlap rows: {label}")
        for r in strata:
            if r["case"] != label:
                continue
            ends = r["margin_ns"].split("-<")
            lo = int(ends[0].rstrip("+"))*1000
            hi = int(ends[1])*1000 if len(ends) == 2 else float("inf")
            cohort = [x for x in rows if x["all_accepted"] == "1" and x["last_due_at_accept"] == r["due_at_accept"] and
                      lo <= int(x["last_accepted_margin_ticks"]) < hi]
            check(len(cohort) == int(r["lines"]) and sum(int(x["underflow"]) for x in cohort) == int(r["underflows"]) and
                  all(sum(int(x[k]) for x in cohort) == int(r[k]) for k in ("last_late", "earlier_only_late",
                      "any_late_due_overlap", "any_late_refreshing_overlap")), f"Display strata evidence: {label} {r['margin_ns']}")
        start = json.loads((item/"run.json").read_text())["roi_start"]
        end = json.loads((item/"run.json").read_text())["roi_end"]
        intervals = Counter(r["rank"] for r in data_rows(item/"refresh_intervals.csv") if start <= int(r["due_tick"]) <= end and r["done_tick"])
        check(intervals == {"0": 2183, "1": 2183}, f"complete observed refresh intervals: {label}")
    print("PASS refresh: 4,131 deadlines, 36 bins, per-line overlap deduplication, 13,098 observed in-ROI refresh windows")


def verify(root, archive):
    catalog = manifest(root)
    if archive:
        verify_zip(root, archive, catalog)
    check_source(root)
    runs = root/"FinalProject"/"runs"
    check_order(runs)
    check_capacity(runs)
    check_phase(runs)
    check_refresh(runs)
    print("OK: all checks were read-only; no gem5 was invoked")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--zip", type=Path)
    args = parser.parse_args()
    verify(args.root.resolve(), args.zip.resolve() if args.zip else None)
