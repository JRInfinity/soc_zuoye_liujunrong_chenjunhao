#!/usr/bin/env python3
"""Compare the main exports with independently audited simulator originals."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import datetime, timezone
from fractions import Fraction
import csv
import gzip
import json

from activity_audit import action
from audit57 import HERE, ROOT, csvrows, dump, readlog
from raw_counters import check, hash_file, load


def compressed_csv(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        yield from csv.DictReader(f)


def full_window(audit, rows, proof, plan, base_proof):
    def total(field):
        return sum(int(row[field]) for row in rows)

    scope = plan["role"]
    baseline = scope == "U"
    ratios = [Fraction(audit[f"cpu{i}_ratio"]) for i in range(4)]
    shortest = min(Fraction(row[f"cpu{i}_ratio"]) for row in rows for i in range(4))
    case = audit["case"]
    path = ROOT / "runs" / case / proof["attempt"]
    reference = ROOT / "runs" / audit["base_case"] / base_proof["attempt"]
    receipt = load(path / "receipt.json")
    all_tiles = int(audit["tiles"])
    n0, n1 = [int(audit[f"npu{i}_tiles"]) for i in range(2)]
    cpu_ok = min(ratios) >= Fraction(9, 10)
    media_ok = int(audit["isp_loss"]) == int(audit["display_loss"]) == 0
    programs_which_store = {"STREAM", "PHASE"}
    cpu0_work = plan["program"]
    cpu0_phase = csvrows(path / "cpu0_phase.tsv", "\t") if cpu0_work == "PHASE" else []
    starts = readlog(path, "first_block")
    mask_ticks = [0, 0]
    widths = [int(row.get("width") or 4 * int(row["gate"])) for row in rows]
    for j, width in enumerate(widths):
        for cell in range(5):
            mask_ticks[(j * 5 + cell) % 2] += width
    result = dict(
        case=case, program=cpu0_work, role=scope, bank=plan["bank"], input=plan["input"], kind=plan["kind"],
        mode=plan["mode"], hz=plan["hz"], addr=plan["layout"], layout=plan["layout"], phase_us=500,
        initial_period=(24 if baseline else 40),
        block_us={"U": 0, "F40": 0, "P40": 4, "P8": 8, "P12": 12}.get(scope, "vary"),
        run=path.relative_to(ROOT).as_posix(), base_run=reference.relative_to(ROOT).as_posix(),
        base_case=audit["base_case"], segments=len(rows), low_slices=audit["low_slices"],
        low_core_slices=audit["low_core_slices"], longest_low_slices=audit["longest_low"], tiles=all_tiles,
        npu0_tiles=n0, npu1_tiles=n1, tiles_per_s=all_tiles * 25,
        npu0_share=n0 / all_tiles if all_tiles else "", npu1_share=n1 / all_tiles if all_tiles else "",
        share0=n0 / all_tiles if all_tiles else "NA", worst_100us=float(shortest),
        min_ipc=float(min(ratios)), min_core=ratios.index(min(ratios)), cpu_pass=int(cpu_ok),
        media_pass="" if baseline else int(media_ok), max_gap0_us="" if baseline else int(audit["npu0_max_gap_ps"])/1e6,
        max_gap1_us="" if baseline else int(audit["npu1_max_gap_ps"])/1e6, isp_loss=audit["isp_loss"],
        display_loss=audit["display_loss"], same_tick=proof["gates"],
        mask0_us=mask_ticks[0], mask1_us=mask_ticks[1],
        reason="baseline" if baseline else "+".join(
            word for word, ok in [("cpu", cpu_ok), ("video", media_ok), ("low", int(audit["low_slices"])<=40)]
            if not ok) or "pass",
        unit="updates_8B" if cpu0_work in programs_which_store else "pointer_steps",
        useful=total("work_MemWrite" if cpu0_work in programs_which_store else "work_MemRead"),
        work_loads=total("work_MemRead"), work_stores=total("work_MemWrite"), work_IntMult=total("work_IntMult"),
        reads0=total("cpu0_reads"), targets0=total("cpu0_targets"),
        cpu0_target_ticks=total("cpu0_target_ticks"), cpu0_cross_targets=total("cpu0_cross_targets"),
        cpu0_cross_ticks=total("cpu0_cross_ticks"), ipc0=total("cpu0_inst") / total("cpu0_cycles"),
        M0_full=1000 * total("cpu0_reads") / total("cpu0_inst"), reads0_per_100us=total("cpu0_reads") / len(rows),
        mapped_reads=proof["cpu0_mapped_reads"], off_map_reads=proof["cpu0_other_reads"],
        cpu0_marks=len(cpu0_phase), cpu0_max_late_ps=max(
            (int(row["actual_tick"])-int(row["target_tick"]) for row in cpu0_phase), default=""),
        max_error_ps=max(int(row["error_ps"]) for row in csvrows(path / "switches.tsv", "\t")),
        started=receipt["started"], ended=receipt["ended"], windows_blocked=len(starts),
        gate_windows=audit["gate_windows"],
        gate_changes=sum(bool(v) != bool(w) for v, w in zip(widths, widths[1:])),
        width_changes=sum(v != w for v, w in zip(widths, widths[1:])),
    )
    for count in (0, 4, 8, 12):
        result[f"width{count}"] = widths.count(count)
    for limit in (20, 40, 80):
        result[f"pass{limit}"] = "" if baseline else int(cpu_ok and media_ok and int(audit["low_slices"]) <= limit)
    result["pass_unlimited"] = "" if baseline else int(cpu_ok and media_ok)
    for i in range(4):
        result[f"cpu{i}_ratio"] = float(ratios[i])
        result[f"low{i}"] = sum(bool(int(row["mask"]) & 1 << i) for row in rows)
        for column in ("inst", "cycles"):
            key = f"cpu{i}_{column}"
            result[key] = total(key)
            result["base_" + key] = total("u_" + key)
    for k in ("slots", "grants", "natural_idle", "gate_idle", "blocked0", "blocked1"):
        result[k] = total(k)
    for i, side in enumerate(("isp", "display")):
        result[f"{side}_due"] = total(f"stream{i}.rasterLines")
        result[f"{side}_delivered"] = total(f"stream{i}.deliveredLines")
        result[f"{side}_requests"] = total(f"grant_{side}")
        result[f"npu{i}_requests"] = total(f"grant{i}")
        result[f"npu{i}_unfinished_delta"] = result[f"npu{i}_requests"] - 20 * int(result[f"npu{i}_tiles"])
    for s in ("P", "S", "S0"):
        result[f"{s}_valid"] = sum(row[s] != "NA" for row in rows)
    def high_p(row):
        return row["P"] != "NA" and Fraction(row["P"]) > Fraction(17, 20)
    result["P_high"] = sum(map(high_p, rows))
    result["P_high_5_399"] = sum(map(high_p, rows[4:399]))
    blocks = {}
    for t, before, after in starts:
        blocks[1 + t // 100] = (after[0], int(before[1]).bit_length()-1)
    return result, blocks


def expand_window(row, before, plan, witness):
    out = dict(row)
    out.update(program=plan["program"], layout=plan["bank"], role=plan["role"], base_case=plan["base_case"],
               p_mask=row["p_valid"], s_mask=row["s_valid"], mask=format(int(row["mask"]), "x"),
               npu0=row["grant0"], npu1=row["grant1"], isp=row["grant_isp"], display=row["grant_display"],
               tiles0=row["npu0_tiles"], tiles1=row["npu1_tiles"], blocked=row["gate_idle"],
               work_loads=row["work_MemRead"], work_stores=row["work_MemWrite"],
               first_block_tick=witness[0], first_block_npu=witness[1])
    for key in ("s_cpu", "p_cpu", "p_npu"):
        if out[key] == "-1":
            out[key] = "NA"
    for i in range(4):
        for col, original in (("reads", "reads"), ("targets", "targets")):
            out[f"{col}{i}"] = row[f"cpu{i}_{original}"]
        for col in ("inst", "cycles"):
            out[f"base_cpu{i}_{col}"] = row[f"u_cpu{i}_{col}"]
    for k in ("slots", "grants"):
        out[f"dma_budget.{k}"] = row[k]
    matched = quiet = dense = 0
    if before and int(row["slice"]) >= 6:
        for i in range(4):
            for j in range(2):
                value = before[f"R{i}{j}"]
                if value != "NA" and Fraction(value) > Fraction(17, 20):
                    matched |= 1 << i
        samples = [tuple(int(before[f"cpu{i}_{key}"]) for key in ("reads", "targets", "inst")) for i in range(4)]
        quiet, dense, _ = action(plan["mode"], matched, samples, before["P"] != "NA", 0)
    out.update(matched=matched, quiet=quiet, dense=dense)
    return out


def by_case(path):
    rows = csvrows(path)
    items = {v["case"]: v for v in rows}
    check(len(rows) == len(items), path, "duplicate case")
    return items


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--partial", action="store_true")
    cli.add_argument("--review-dir", metavar="NAME", help="alternate existing independently verified child")
    cli.add_argument("--output", metavar="NAME")
    args = cli.parse_args()
    source = ROOT / ("prelim" if args.partial else "tables")
    main_windows = (source if args.partial else ROOT) / "windows.csv.gz"
    independent = HERE / (args.review_dir or ("independent2" if args.partial else "final"))
    out = HERE / (args.output or datetime.now(timezone.utc).strftime("compare-%Y%m%dT%H%M%S.%fZ"))
    check(out.parent == independent.parent == HERE and out != HERE, "use direct review subdirectories")
    out.mkdir(exist_ok=False)
    main_summary = by_case(source / "summary.csv")
    review_summary = by_case(independent / "summary.csv")
    review_proof = by_case(independent / "raw_receipts.csv")
    status = csvrows(independent / "status.csv")
    check(len(status) == 1 and status[0]["mismatches"] == status[0]["errors"] == "0",
          independent, "independent original-data audit must pass before exports can be certified", status)
    check(int(status[0]["roles"]) == len(review_summary) == len(review_proof) and
          int(status[0]["windows"]) == 400 * len(review_summary) and review_summary.keys() == review_proof.keys(),
          independent, "independent result tables must correspond to the passing audit")
    plans = by_case(ROOT / "cases.csv")
    cases = main_summary.keys() & review_summary.keys()
    check(bool(cases) and (args.partial or len(cases) == len(main_summary) == len(review_summary) == 80),
          "cross-implementation coverage", len(cases), len(main_summary), len(review_summary))
    independent_windows = defaultdict(list)
    for row in compressed_csv(independent / "windows.csv.gz"):
        if row["case"] in cases:
            values = independent_windows[row["case"]]
            check(int(row["slice"]) == len(values)+1, row["case"], "source window order", row["slice"])
            values.append(row)
    diffs = []
    total_cells = Counter()
    all_summary = {}
    blocks = {}
    with_open = [(c, review_summary[c], independent_windows[c]) for c in main_summary if c in cases]
    for case, audit, rows in with_open:
        check(len(rows) == 400, case, "independent per-window coverage")
        all_summary[case], blocks[case] = full_window(audit, rows, review_proof[case], plans[case],
                                                     review_proof[audit["base_case"]])

    def compare(case, section, actual, expected):
        for key, value in actual.items():
            total_cells[case, section] += 1
            truth = str(expected.get(key, "<unmapped>"))
            if value != truth:
                diffs.append(dict(case=case, section=section, slice=actual.get("slice", ""), field=key,
                                  main=value, independent=truth))

    seen = set()
    for row in compressed_csv(main_windows):
        case = row["case"]
        if case in cases:
            window = int(row["slice"])
            check(1 <= window <= 400 and (case, window) not in seen, case, "main window duplicate/out of range", window)
            seen.add((case, window))
            values = independent_windows[case]
            expected = expand_window(values[window-1], values[window-2] if window > 1 else None,
                                     plans[case], blocks[case].get(window, ("", "")))
            compare(case, "windows", row, expected)
    check(len(seen) == 400 * len(cases), "main window coverage")
    low_masks = by_case(source / "low_masks.csv")
    for case in main_summary:
        if case in cases:
            compare(case, "summary", main_summary[case], all_summary[case])
            compare(case, "low_masks", low_masks[case],
                    {k: review_summary[case][k] for k in ("case", "base_case", "low_mask")})
    failures = Counter(row["case"] for row in diffs)
    dump(out, "checks.csv", [dict(case=case, windows=400, window_cells=total_cells[case, "windows"],
                                  summary_cells=total_cells[case, "summary"], mask_cells=total_cells[case, "low_masks"],
                                  differences=failures[case]) for case in main_summary if case in cases])
    dump(out, "differences.csv", diffs)
    receipt = dict(cases=len(cases), windows=len(seen), cells=sum(total_cells.values()), differences=len(diffs),
                   main_windows_sha256=hash_file(main_windows)[1],
                   independent_windows_sha256=hash_file(independent / "windows.csv.gz")[1],
                   main_summary_sha256=hash_file(source / "summary.csv")[1],
                   independent_summary_sha256=hash_file(independent / "summary.csv")[1],
                   independent_status_sha256=hash_file(independent / "status.csv")[1])
    dump(out, "receipt.csv", [receipt])
    print(json.dumps(receipt))
    check(not diffs, "compare exports failed", out, diffs[:2])


if __name__ == "__main__":
    main()
