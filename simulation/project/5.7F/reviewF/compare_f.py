"""Compare independent raw-derived 5.7F results with the separate primary analysis."""

from argparse import ArgumentParser
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from statistics import median
import csv
import gzip

from audit57f import ROOT, HERE, START, US, check, legacy, old, raw, safe_dir
from crosscheck import ALIAS_WINDOWS, DIRECT_WINDOWS
from fresh_checks import phase_response


def rows(path):
    stream = gzip.open if path.suffix == ".gz" else open
    with stream(path, "rt", encoding="utf-8-sig", newline="") as source:
        yield from csv.DictReader(source)


def index(root, waves):
    result = {}
    for name in waves:
        wave = (root / name).resolve()
        check(wave.parent == root, "wave must be a reviewF child", name)
        record, = legacy.csvrows(wave / "status.csv")
        summary = old.table(wave / "summary.csv")
        check(record["section"] == "formal" and int(record["errors"]) == 0
              and int(record["requested"]) == int(record["audited"]) == len(summary)
              and int(record["windows"]) == 400 * len(summary), "incomplete formal wave", name)
        for case, measured in summary.items():
            detail = wave / measured["input"] / case
            proof, = legacy.csvrows(detail / "source.csv")
            check(proof["case"] == measured["case"] == case and proof["attempt"] == measured["attempt"],
                  "original run and case binding", name, case)
            check(case not in result or (measured, proof) == result[case][1:],
                  "conflicting duplicate independent results", case)
            result[case] = (detail, measured, proof)
    return result


def compare(left, right, fields, case, label, k, differences):
    for field, desired in fields.items():
        expected, actual = left[desired], right.get(field, "<missing>")
        if actual != expected and not close(field, expected, actual):
            differences.append(dict(case=case, section=label, slice=k, field=field,
                                    primary=actual, independent=expected))


def close(field, a, b):
    if field not in {f"cpu{i}_ratio" for i in range(4)}:
        return False
    try:
        return abs(Fraction(a) - Fraction(b)) <= Fraction(1, 10**12)
    except (ValueError, ZeroDivisionError):
        return False


def compare_summary(case, independent, primary, mismatch):
    exact = ["case", "base_case", "low_slices", "low_core_slices", "pass20", "pass40", "pass80",
             "pass_unlimited", "isp_loss", "display_loss", "isp_due", "display_due",
             "isp_delivered", "display_delivered", "slots", "grants", "tiles", "natural_idle",
             "gate_idle", "blocked0", "blocked1", "npu0_tiles", "npu1_tiles", "width0", "width4",
             "width12", "width20", "gate_windows", "gate_changes", "width_changes", "windows_blocked",
             "mask0_us", "mask1_us", "unit", "useful", "unit2", "useful2", "work_loads", "work_stores",
             "work_IntMult", "cpu2_mult", "mapped_reads", "off_map_reads", "cpu2_marks", "cpu2_max_late_ps",
             *(f"{src}_requests" for src in ("npu0", "npu1", "isp", "display")),
             *(f"low{i}" for i in range(4)),
             *(f"cpu{i}_{field}" for i in range(4) for field in ("inst", "cycles", "ratio"))]
    wanted = {name: name for name in exact}
    wanted["longest_low_slices"] = "longest_low"
    wanted.update({f"base_cpu{i}_{field}": f"u_cpu{i}_{field}" for i in range(4) for field in ("inst", "cycles")})
    if independent["role"] == "U":
        # All baseline score fields are still recomputed independently. The main
        # result table uses blank instead of a pass or gap for an unused DMA.
        for name in ("pass20", "pass40", "pass80", "pass_unlimited"):
            check(independent[name] == "1" and primary[name] == "", case, "U score convention", name)
            del wanted[name]
    compare(independent, primary, wanted, case, "summary", "", mismatch)
    for i in (0, 1):
        expected = Fraction(int(independent[f"npu{i}_max_gap_ps"]), raw.US)
        name = f"max_gap{i}_us"
        actual = primary.get(name, "")
        if independent["role"] == "U" and not expected and actual == "":
            continue
        try:
            same = abs(expected - Fraction(actual)) <= Fraction(1, 10**12)
        except (ValueError, ZeroDivisionError):
            same = False
        if not same:
            mismatch.append(dict(case=case, section="summary", slice="", field=name,
                                 primary=actual, independent=str(expected)))
    return len(wanted) + 2


def compare_case(case, primary, directory, mismatch):
    peer = list(rows(directory / "windows.csv.gz"))
    check(len(peer) == len(primary) == 400, case, "each window, exactly once")
    checked = 0
    for n, (left, right) in enumerate(zip(peer, primary, strict=True), 1):
        check(left["case"] == right["case"] == case and int(left["slice"]) == int(right["slice"]) == n,
              case, n, "window order")
        exact = {k: k for k in DIRECT_WINDOWS}
        exact.update({k: v for k, v in ALIAS_WINDOWS.items()
                      if v in left and (k in right or not k.startswith(("work_cpu2_", "work_")))})
        check(exact.keys() <= right.keys(), case, n, "original columns absent", sorted(exact.keys() - right.keys()))
        compare(left, right, exact, case, "window", n, mismatch)
        checked += len(exact)
        previous = peer[n - 2] if n > 1 else {}
        for field in ("matched", "quiet", "dense", "active_mask"):
            if field in right:
                expected = (previous.get(field, "") or "0") if n > 5 else "0"
                # These per-window action fields describe the decision that
                # set the applied width, unlike this row's raw-derived decision.
                compare({field: expected}, right, {field: field}, case, "action", n, mismatch)
                checked += 1
        for field in ("p_cpu", "p_npu", "s_cpu"):
            if field in right:
                expected = left[field] if int(left[field]) >= 0 else "NA"
                compare({field: expected}, right, {field: field}, case, "leader", n, mismatch)
                checked += 1
        expected_mask = format(int(left["mask"]), "x")
        if right.get("mask") != expected_mask:
            mismatch.append(dict(case=case, section="window", slice=n, field="mask",
                                 primary=right.get("mask", "<missing>"), independent=expected_mask))
        checked += 1
    return checked


def events_index(path, fields):
    found = {}
    for row in rows(path):
        key = tuple(row[field] for field in fields)
        check(key not in found, path, "duplicate event key", key)
        found[key] = row
    return found


def remade_transitions(case, directory, recorded, corrections):
    """Derive metadata at each left decision edge from saved verified integer windows."""
    def as_int(row, columns):
        return dict(row, **{name: int(row[name] or 0) for name in columns})
    marks = [as_int(row, ("actual_tick", "target_tick", "index", "delay_ps"))
             for row in rows(directory / "switches.csv")]
    windows = [as_int(row, ("slice", "width", "begin_tick", "p_valid", "dense", "active_mask"))
               for row in rows(directory / "windows.csv.gz")]
    ledger = directory / "width_witnesses.csv"
    witness = [as_int(row, ("slice", "first_slot")) for row in rows(ledger)] if ledger.exists() else []
    rebuilt = {str(row["index"]): {name: str(value) if value != 0 or name != "first_real_slot" else ""
                                   for name, value in row.items()}
               for row in phase_response(Path(case) / "attempt", marks, windows, witness)}
    check(rebuilt.keys() == recorded.keys(), case, "each independent dynamic transition rebuilt")
    for event, value in rebuilt.items():
        original = recorded[event]
        for field in ("status", "initial_overlap", "two_active", "dense"):
            if field not in original:
                continue
            if original[field] != value[field]:
                corrections.append(dict(case=case, index=event, field=field,
                                        recorded=original[field], from_previous_window=value[field],
                                        reason="align decision metadata to the preceding completed window"))
    return rebuilt


def check_timed_rows(case, directory, primary, mismatches, corrections):
    specs = [
        ("switches.csv", "cpu2_markers.csv", "index", "idx",
         {k: k for k in ("target_tick", "actual_tick", "state")}),
        ("width_witnesses.csv", "width_witness.csv", "slice", "j",
         {"old": "before_width", "new": "after_width", "first_ps": "first_slot",
          "lag_ps": "decision_to_slot_ps", "unit": "device", "evidence": "local_effect",
          "decision_us": "decision_us", "cell_us": "cell_us"}),
        ("dynamic_response.csv", "transitions.csv", "index", "index",
         {"state": "state", "marker_ps": "mark_tick", "phase_end_ps": "end_tick",
          "target_ps": "target_tick", "jitter_ps": "marker_lag_ps", "before": "observed_width",
          "decision_ps": "decision_tick", "witness_ps": "first_real_slot", "status": "status",
          "decision_lag_ps": "decision_delay_ps", "effect_lag_ps": "actual_effect_delay_ps",
          "decision_to_grant_ps": "decision_to_slot_ps", "opportunities": "full_decision_windows",
          "initial_overlap": "initial_overlap", "dense_decisions": "dense"}),
    ]
    total = 0
    for source, target, our_id, primary_id, fields in specs:
        path = directory / source
        peer = {k[1]: v for k, v in primary[target].items() if k[0] == case}
        independent = {row[our_id]: row for row in rows(path)} if path.is_file() else {}
        if target == "transitions.csv" and independent:
            independent = remade_transitions(case, directory, independent, corrections)
        check(independent.keys() == peer.keys(), case, target, "every marker/action in both analyses", primary_id,
              sorted(independent.keys() ^ peer.keys())[:8])
        for event, wanted in independent.items():
            entry = peer[event]
            if target == "width_witness.csv":
                cell = (int(wanted["first_slot"]) - START - 1) // (4 * US) * 4 if wanted["first_slot"] else ""
                wanted = dict(wanted, local_effect=wanted["local_effect"] or "none",
                              decision_us=str((int(wanted["decision_tick"]) - START) // US),
                              cell_us=str(cell))
            compare(wanted, entry, fields, case, target, event, mismatches)
        total += len(independent) * len(fields)
    return total


def compare_latency(case, events, primary, differences):
    transitions = [v for (key, _), v in events.items() if case == key]
    checks = 0
    for direction in ("chase", "compute"):
        seen = [v for v in transitions if v["state"] == direction]
        if not seen:
            check((case, direction) not in primary, case, direction, "unexpected aggregate")
            continue
        got = primary[case, direction]
        names = ("observed", "already", "dense_first", "missing", "missed", "no_boundary", "no_witness", "after_end")
        wanted = dict(n=str(len(seen)), **{name: str(sum(v["status"] == name for v in seen)) for name in names})
        wanted["max_jitter_ps"] = str(max(int(v["jitter_ps"]) for v in seen))
        for field in ("decision_lag_ps", "effect_lag_ps", "decision_to_grant_ps"):
            values = [int(v[field]) for v in seen if v["status"] == "observed"]
            for label, function in (("min", min), ("med", median), ("max", max)):
                value = function(values) if values else "NA"
                key = label + "_" + field
                # Python's median on an even sample may serialize an integer as 120.0.
                if values and Fraction(got[key]) == Fraction(value):
                    wanted[key] = got[key]
                else:
                    wanted[key] = str(value)
        compare(wanted, got, {k: k for k in wanted}, case, "latency.csv", direction, differences)
        checks += len(wanted)
    return checks


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("waves", nargs="*", help="successful wave directory names, or discover them automatically")
    p.add_argument("--output", required=True)
    p.add_argument("--summary", type=Path, default=ROOT / "tables" / "summary.csv")
    p.add_argument("--windows", type=Path, default=ROOT / "tables" / "windows.csv.gz")
    p.add_argument("--masks", type=Path, default=ROOT / "tables" / "low_masks.csv")
    p.add_argument("--events", type=Path, default=ROOT / "tables")
    p.add_argument("--partial", action="store_true")
    args = p.parse_args()
    target = safe_dir(args.output)
    names = args.waves or [
        path.parent.name for path in sorted(HERE.glob("wave-*/status.csv"))
        if (status := legacy.csvrows(path))[0]["section"] == "formal" and status[0]["errors"] == "0"
    ]
    independent = index(HERE, names)
    check(independent, "no successful independent waves available")
    primary = old.table(args.summary)
    masks = old.table(args.masks)
    check(primary.keys() == masks.keys(), "summary and low-mask cases")
    frozen = old.table(ROOT / "cases.csv")
    check(independent.keys() <= primary.keys() <= frozen.keys(), "independent, primary, frozen case allocation")
    identifiers = {"cpu2_markers.csv": "idx", "width_witness.csv": "j", "transitions.csv": "index"}
    event_paths = {name: args.events / name for name in identifiers}
    event_inputs = {name: events_index(path, ("case", identifiers[name])) for name, path in event_paths.items()}
    latency_path = args.events / "latency.csv"
    latency = events_index(latency_path, ("case", "direction"))
    inputs = dict(summary=args.summary, windows=args.windows, masks=args.masks, **event_paths)
    inputs["latency"] = latency_path
    initial = {name: raw.hash_file(path) for name, path in inputs.items()}
    compared, mismatches, corrections, seen = [], [], [], set()
    for case, data in groupby(rows(args.windows), key=lambda row: row["case"]):
        check(case in primary and case not in seen, case, "primary grouping")
        seen.add(case)
        if case not in independent:
            continue
        directory, measured, proof = independent[case]
        errors_before = len(mismatches)
        summary = compare_summary(case, measured, primary[case], mismatches)
        compare(measured, masks[case], {"base_case": "base_case", "low_mask": "low_mask"},
                case, "low_mask", "", mismatches)
        window = compare_case(case, list(data), directory, mismatches)
        events = check_timed_rows(case, directory, event_inputs, mismatches, corrections)
        events += compare_latency(case, event_inputs["transitions.csv"], latency, mismatches)
        execution = ROOT / "analysis" / case / measured["attempt"] / "execution.csv"
        if execution.is_file():
            action = list(rows(execution))
            check(len(action) == 400, case, "primary execution cadence has 400 windows")
            period = "24" if measured["role"] == "U" else "40"
            for j, row in enumerate(action, 1):
                compare({"pulse": "0", "period": period, "prev_period": period}, row,
                        {k: k for k in ("pulse", "period", "prev_period")}, case, "period", j, mismatches)
            events += 1200
        compared.append(dict(case=case, windows=400, summary_fields=summary, window_fields=window,
                             timed_event_fields=events, mask_fields=2, stats_sha256=proof["stats_sha256"],
                             mismatches=len(mismatches) - errors_before))
    stable = all(raw.hash_file(path) == initial[name] for name, path in inputs.items())
    legacy.dump(target, "checks.csv", compared)
    legacy.dump(target, "differences.csv", mismatches)
    legacy.dump(target, "offline_corrections.csv", corrections)
    legacy.dump(target, "status.csv", [dict(cases=len(compared), windows=len(compared) * 400,
                                           mismatches=len(mismatches), offline_corrections=len(corrections),
                                           stable_input=int(stable),
                                           primary_summary_sha256=initial["summary"][1],
                                           primary_windows_sha256=initial["windows"][1],
                                           primary_masks_sha256=initial["masks"][1])])
    check(compared and stable and not mismatches and len(compared) == len(independent)
          and (args.partial or len(compared) == len(frozen) == len(seen)),
          "primary and independent data incomplete or different", target)


if __name__ == "__main__":
    main()
