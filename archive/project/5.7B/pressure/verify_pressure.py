"""Standalone offline check of one pressure output folder; no gem5 modules."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from fractions import Fraction
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def rows(path):
    op = gzip.open if path.suffix == ".gz" else open
    with op(path, "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def norm(path):
    with path.open(encoding="utf-8", newline="") as f:
        data = list(csv.reader(f))
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\n").writerows(data)
    return len(data) - 1, len(data[0]), hashlib.sha256(out.getvalue().encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    directory = args.folder.resolve()
    assert directory.is_relative_to(HERE), "Only pressure/ result folders are accepted"
    status = json.loads((directory / "status.json").read_text())
    checks = Counter()
    for r in rows(directory / "csv_fingerprints.csv"):
        assert norm(directory / r["file"]) == (int(r["rows"]), int(r["cols"]), r["sha256"]), r["file"]
        checks["normalized_csv_files"] += 1
    coarse = rows(directory / "window_pressure.csv.gz")
    original = rows(directory / "phase_windows.csv.gz")
    original_map = {(r["case"], int(r["slice"])): r for r in original}
    assert len(original_map) == len(original) == status["phase_window_rows"]
    with gzip.open(directory / "phase_windows.csv.gz", "rb") as f:
        assert hashlib.sha256(f.read()).hexdigest() == status["phase_window_decoded_sha256"]
    bycase = defaultdict(list)
    for r in coarse:
        case, j = r["case"], int(r["slice"])
        initial = original_map[case, j]
        assert r["phase"] == initial["cpu0_state"]
        assert r["begin_tick"] == initial["begin_tick"] and r["end_tick"] == initial["end_tick"]
        assert int(r["end_tick"]) - int(r["begin_tick"]) == 100_000_000
        assert r["cpu0_inst"] == initial["cpu0_inst"]
        bycase[case].append(r)
        checks["phase_window_rows"] += 1
    for case, series in bycase.items():
        assert sorted(int(r["slice"]) for r in series) == list(range(1, 401))
        checks["complete_cases"] += 1
    assert len(bycase) == status["cases_checked"]
    source = rows(directory / "source_pressure.csv")
    by_phase = defaultdict(list)
    by_identity = defaultdict(list)
    for r in source:
        by_phase[r["case"], r["phase"]].append(r)
        by_identity[r["case"], r["requestor"], r["direction"]].append(r)
        n, den = int(r["windows"]), int(r["scheduled"])
        assert int(r["duration_us"]) == n * 100
        assert den == int(r["hit"]) + int(r["no_open"]) + int(r["different_open"])
        assert int(r["ingress"]) - int(r["merged_or_forwarded"]) - den == int(r["pending_delta_sum"])
        assert int(r["wait_den_scheduled"]) == den
        for total, avg in (("entry_to_selection", "select_wait_mean_ps"),
                           ("entry_to_column", "command_wait_mean_ps"),
                           ("entry_to_data_end", "data_end_latency_mean_ps"),
                           ("read_q_depth_sum", "selected_read_q_mean"),
                           ("write_q_depth_sum", "selected_write_q_mean")):
            want = str(Fraction(int(r[total]), den)) if den else "NA"
            assert r[avg] == want
        if r["requestor"] == "writebacks":
            assert r["category"] == "shared_writebacks"
        checks["source_denominator_rows"] += 1
    for key, series in by_identity.items():
        full = [r for r in series if r["phase"] == "full"]
        parts = [r for r in series if r["phase"] != "full"]
        assert len(full) == 1
        for field in ("windows", "ingress", "merged_or_forwarded", "rejected", "scheduled", "useful_bytes",
                      "burst_bytes", "hit", "no_open", "different_open", "entry_to_selection", "entry_to_column",
                      "entry_to_data_end", "read_q_depth_sum", "write_q_depth_sum", "pending_start_sum",
                      "pending_end_sum", "pending_delta_sum", "column_tail_windows", "data_tail_windows"):
            assert int(full[0][field]) == sum(int(r[field]) for r in parts), (key, field)
        checks["source_phase_partitions"] += 1
    for c in rows(directory / "compact.csv"):
        case, phase = c["case"], c["phase"]
        selected = [r for r in bycase[case] if phase == "full" or r["phase"] == phase]
        assert len(selected) == int(c["windows"])
        raw_windows = [original_map[case, int(r["slice"])] for r in selected]
        assert int(c["low_slices"]) == sum(int(r["mask"], 16) != 0 for r in raw_windows)
        for field in ("cpu0_inst", "cpu0_loads", "cpu0_stores", "rd_scheduled", "wr_scheduled",
                      "rd_burst_bytes", "wr_burst_bytes", "rd_ingress", "wr_ingress", "rd_merged_or_forwarded",
                      "wr_merged_or_forwarded", "rd_hit", "wr_hit", "rd_no_open", "wr_no_open",
                      "rd_different_open", "wr_different_open", "rd_entry_to_selection", "wr_entry_to_selection",
                      "rd_entry_to_column", "wr_entry_to_column"):
            assert int(c[field]) == sum(int(r[field]) for r in selected), (case, phase, field)
        # Independently aggregate the source/phase table back to compact totals.
        for direction, label in (("R", "rd"), ("W", "wr")):
            sr = [r for r in by_phase[case, phase] if r["direction"] == direction]
            for total, fld in (("scheduled", "scheduled"), ("ingress", "ingress"), ("burst_bytes", "burst_bytes"),
                               ("hit", "hit"), ("no_open", "no_open"), ("different_open", "different_open"),
                               ("entry_to_selection", "entry_to_selection"), ("entry_to_column", "entry_to_column")):
                assert int(c[label + "_" + total]) == sum(int(r[fld]) for r in sr)
        checks["compact_phase_rows"] += 1
    native = rows(directory / "native_checks.csv")
    assert len(native) == len(bycase)
    for r in native:
        assert r["case"] in bycase and int(r["segments"]) == 400
        assert all(int(r[k]) == 1 for k in ("source_export_matches", "native_matches", "nonnegative", "queue_balance"))
        assert int(r["failures"]) == 0
        checks["native_receipts"] += 1
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(), output=str(directory.name),
                  checks=dict(checks), passed=True,
                  scope="offline exported data and normalization; raw native comparisons were performed by pressure.py")
    path = directory / "verification.json"
    if path.exists():
        path = directory / ("verification-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    with path.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
