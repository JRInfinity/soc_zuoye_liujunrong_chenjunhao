#!/usr/bin/env python3
"""Cross-check independently audited 5.7D originals against the primary CSVs."""

from argparse import ArgumentParser
from collections import Counter
import csv
from fractions import Fraction
import gzip
from itertools import groupby
from pathlib import Path

from audit57d import HERE, ROOT, check, legacy, raw, table
from crosscheck import ALIAS_WINDOWS, DIRECT_WINDOWS
from merge_audit import compare_summary


def stream(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as source:
        yield from csv.DictReader(source)


def wave_index(waves):
    result = {}
    for name in waves:
        candidate = (HERE / name).resolve()
        check(candidate.parent == HERE, "use a direct reviewD wave name", name)
        status, = legacy.csvrows(candidate / "status.csv")
        summaries = table(candidate / "summary.csv")
        receipts = table(candidate / "raw_receipts.csv")
        check(status["section"] == "formal" and status["errors"] == "0" and summaries.keys() == receipts.keys()
              and int(status["audited"]) == int(status["requested"]) == len(summaries)
              and int(status["windows"]) == 400 * len(summaries),
              name, "formal independent wave did not cover its requested originals")
        for case in summaries:
            current = (candidate / case, summaries[case], receipts[case])
            if case in result:
                check(current[1:] == result[case][1:], case, "duplicate waves disagree")
            else:
                result[case] = current
    return result


def compare_value(changes, context, field, want, seen, *, tolerance=None):
    want = str(want)
    if tolerance is not None and seen is not None and seen not in ("", "NA") and want not in ("", "NA"):
        same = abs(Fraction(want) - Fraction(seen)) <= tolerance
    else:
        same = want == seen
    if not same:
        changes.append(dict(context, field=field, primary=seen if seen is not None else "<missing>", independent=want))


def compare_windows(case, primary, directory, plan):
    peer = list(stream(directory / "windows.csv.gz"))
    choices = {int(r["slice"]): r for r in legacy.csvrows(directory / "decisions.csv")}
    check(len(peer) == len(primary) == 400 and set(choices) == set(range(5, 400)),
          case, "all original windows and decisions are present")
    changes = []
    checked = Counter()
    for k, (row, other) in enumerate(zip(primary, peer, strict=True), 1):
        check(row["case"] == other["case"] == case and int(row["slice"]) == int(other["slice"]) == k,
              case, "window order", k)
        context = dict(case=case, slice=k, section="windows")
        desired = {field: other[field] for field in DIRECT_WINDOWS}
        desired.update({field: other[source] for field, source in ALIAS_WINDOWS.items()
                        if source in other and (field in row or not field.startswith("work_cpu2_"))})
        desired.update(program=plan["program"], role=plan["role"], layout=plan["bank"],
                       base_case=plan["base_case"], mask=format(int(other["mask"]), "x"),
                       first_block_tick=other["first_block_tick"], first_block_npu=other["first_block_npu"])
        if "cpu0_phase" in other:
            desired["cpu0_state"] = (other["cpu0_phase"] if plan["program"] in ("D200", "D375", "D800", "R375")
                                     else "steady")
        for key in ("s_cpu", "p_cpu", "p_npu"):
            desired[key] = "NA" if int(other[key]) < 0 else other[key]
        previous = choices.get(k - 1)
        for key in ("matched", "quiet", "dense"):
            desired[key] = previous[key] if previous else "0"
        if previous:
            check(previous["next_width"] == other["width"], case, "applied width after decision", k)
        for key, value in desired.items():
            compare_value(changes, context, key, value, row.get(key))
            checked["windows"] += 1
    return checked, changes


def compare_summaries(case, independent, primary):
    checked, differences = compare_summary(case, independent, primary)
    changes = [dict(case=case, slice="", section="summary", field=item["column"],
                    primary=item["main_summary"], independent=item["independently_checked"])
               for item in differences]
    context = dict(case=case, slice="", section="summary")
    for width in (16, 20):
        compare_value(changes, context, f"width{width}", independent[f"width{width}_windows"],
                      primary.get(f"width{width}"))
        checked += 1
    for field in ("mask0_us", "mask1_us", "low0", "low1", "low2", "low3", "blocked0", "blocked1",
                  "npu0_requests", "npu1_requests", "isp_requests", "display_requests"):
        compare_value(changes, context, field, independent[field], primary.get(field))
        checked += 1
    for i in (0, 1):
        source = f"npu{i}_unfinished_credit_delta"
        compare_value(changes, context, f"npu{i}_unfinished_delta", independent[source],
                      primary.get(f"npu{i}_unfinished_delta"))
        field = f"max_gap{i}_us"
        want = Fraction(int(independent[f"npu{i}_max_gap_ps"]), raw.US)
        compare_value(changes, context, field, want, primary.get(field), tolerance=Fraction(1, 10**12))
        checked += 2
    return checked, changes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("waves", nargs="+", help="names of successful audit directories under reviewD")
    parser.add_argument("--output", required=True, help="new reviewD subdirectory")
    parser.add_argument("--main", type=Path, default=ROOT / "tables" / "windows.csv.gz")
    parser.add_argument("--summary", type=Path, default=ROOT / "tables" / "summary.csv")
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    plan = table(ROOT / "cases.csv")
    independent = wave_index(args.waves)
    check(independent.keys() <= plan.keys(), "audit included a case outside the frozen allocation")
    primary_summary = table(args.summary)
    check(independent.keys() <= primary_summary.keys(), "missing primary summary")
    initial = {path: raw.hash_file(path) for path in (args.main, args.summary)}
    output = (HERE / args.output).resolve()
    check(output.parent == HERE, "output must be a new reviewD subdirectory")
    output.mkdir(exist_ok=False)
    comparisons, errors = [], []
    seen = set()
    compared = set()
    for case, rows in groupby(stream(args.main), key=lambda row: row["case"]):
        check(case in plan and case not in seen, case, "primary data contains an undeclared/noncontiguous case")
        seen.add(case)
        if case not in independent:
            continue
        folder, summary, _ = independent[case]
        values, differences = compare_windows(case, list(rows), folder, plan[case])
        checked, summary_differences = compare_summaries(case, summary, primary_summary[case])
        differences.extend(summary_differences)
        comparisons.append(dict(case=case, windows=400, decisions=395, fields_windows=values["windows"],
                                fields_summary=checked, mismatches=len(differences)))
        errors.extend(differences)
        compared.add(case)
        print(case, "originals versus primary mismatches", len(differences), flush=True)
    stable = all(raw.hash_file(path) == digest for path, digest in initial.items())
    legacy.dump(output, "checks.csv", comparisons)
    legacy.dump(output, "differences.csv", errors)
    legacy.dump(output, "status.csv", [dict(expected=len(plan), primary=len(seen), audited=len(independent),
                                            compared=len(compared), windows=400 * len(compared),
                                            decisions=395 * len(compared), mismatches=len(errors),
                                            stable_input=int(stable), windows_sha256=initial[args.main][1],
                                            summary_sha256=initial[args.summary][1])])
    check(stable and compared and not errors and
          (args.partial or plan.keys() == seen == compared == independent.keys()),
          "formal cross-check did not agree or was incomplete", output)


if __name__ == "__main__":
    main()

