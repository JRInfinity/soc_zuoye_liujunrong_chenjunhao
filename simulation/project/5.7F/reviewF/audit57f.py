"""Read-only independent audit of the 5.7F gem5 records."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json
import sys
import traceback

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
E = ROOT.parent / "5.7E"
C = ROOT.parent / "5.7C"
sys.path[0:0] = [str(E / "reviewE"), str(C / "reviewC")]

import activity_audit
import audit57 as legacy
import audit57b as regress
import audit57e as old
import holdout as cohort
import raw_counters as raw
import width_audit

check = raw.check
US = raw.US
START, END = legacy.START, legacy.END
ROLES = {"U": "cpu-only", "F40": "fixed40", "P40": "p40", "P12": "p1240",
         "Zero20": "zero20", "Multi12": "multi12"}
CONTROLLERS = (
    "bank_control.py", "direction_driver.py", "activity_driver.py",
    "activity_driver_d.py", "activity_driver_e.py", "activity_control.py",
    "activity_control_d.py", "activity_control_e.py",
)
E_PACKAGE = E / "delivery/test-batch/SOC57E-repro.zip"
E_PACKAGE_SHA256 = "3120dc9426a73a320988855945dff0edc7496951238349f8e9a78dbd3975a870"
PROGRAM_FIELDS = ("input", "layout", "program", "bank", "cpu2_program", "cpu2_bank", "seed",
                  "seed_hex", "cpu2_seed_hex", "hz", "epoch_ms", "first1_us", "first3_us", "window_us",
                  "cpu0_ops", "cpu0_line_stride", "cpu0_stage_us", "cpu0_first_us", "cpu0_initial",
                  "cpu2_ops", "cpu2_line_stride", "cpu2_stage_us", "cpu2_first_us", "cpu2_initial")


@lru_cache(maxsize=None)
def sha(path):
    return raw.hash_file(Path(path))[1]


def safe_dir(name):
    output = (HERE / name).resolve()
    check(output.parent == HERE, "output must be a fresh direct child of reviewF")
    output.mkdir()
    return output


def freeze(section, selected):
    formal = section == "formal"
    stage = "validation" if formal else "regression"
    names = ("frozen.sha256", "external.sha256", "firmware.sha256") if formal else (
        "regress.sha256", "external.sha256", "firmware.sha256")
    plan_name = "cases.csv" if formal else "regress.csv"
    argv_name = "planned.jsonl" if formal else "regress.jsonl"
    plans = old.table(ROOT / plan_name)
    check(set(old.commands(ROOT / argv_name)) == plans.keys(), "argv and frozen case sets")
    check(not formal or len(plans) == 144, "formal matrix must have 144 distinct roles")
    check(formal or len(plans) == 8, "regression matrix must have eight distinct roles")
    stage_inputs = defaultdict(set)
    for plan in plans.values():
        stage_inputs[plan["input"]].add(plan["role"])
    if formal:
        check(len(stage_inputs) == 24 and all(roles == ROLES.keys() for roles in stage_inputs.values()),
              "24 input groups of six roles")
        by_rate = defaultdict(set)
        for group in stage_inputs:
            plan = plans[group + "-U"]
            key = tuple(plan.get(k, "") for k in PROGRAM_FIELDS if k not in ("input", "hz"))
            by_rate[key].add(plan["hz"])
        check(len(by_rate) == 12 and all(hz == {"75", "90"} for hz in by_rate.values()),
              "12 exact 75/90Hz stimulus pairs")
    verified = []
    for name in names:
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            expected, filename = line.split(None, 1)
            filename = filename.removeprefix("*")
            check(raw.hash_file(ROOT / filename)[1] == expected, "frozen bytes", name, filename)
            verified.append(dict(stage=stage, manifest=name, filename=filename, sha256=expected))
    registered = {row["filename"] for row in verified if row["manifest"] == names[0]}
    check({plan_name, argv_name} <= registered, "the seal must itself cover plan and commands")
    if formal:
        check("PROTOCOL.md" in registered, "protocol freeze")
    for file in CONTROLLERS:
        check(sha(ROOT / file) == sha(E / file), "frozen online sources differ", file)
    check(sha(E_PACKAGE) == E_PACKAGE_SHA256, "5.7E selected archive matches the registered original")

    records = []
    previous = b""
    for number, line in enumerate((ROOT / "order.jsonl").read_bytes().splitlines(keepends=True), 1):
        if not line.endswith(b"\n"):
            break
        event = json.loads(line)
        check(event["seq"] == number and event["prev"] == sha256(previous).hexdigest(), "ordering chain", number)
        records.append(event)
        previous = line
    seals = [v for v in records if v["stage"] == stage and v["event"] == "seal"]
    check(len(seals) == 1 and seals[0]["sha"] == sha(ROOT / names[0]), "one correct seal", stage)
    seal = seals[0]
    if formal:
        digest, filename = (ROOT / "regress.pass").read_text().split()
        check(sha(ROOT / filename) == digest, "regression receipt hash")
        completed = {row["case"] for row in records if row["stage"] == "regression"
                     and row["event"] == "done" and row["ok"] and row["seq"] < seal["seq"]}
        check(completed == old.table(ROOT / "regress.csv").keys(), "all eight known cases preceded formal seal")
    dispatched = set()
    for row in records:
        if row["stage"] != stage or row["event"] != "dispatch":
            continue
        checked = {r["file"]: r["sha"] for r in records if r["stage"] == stage and r["event"] == "checked"
                   and seal["seq"] < r["seq"] < row["seq"]}
        check(all(checked.get(name) == sha(ROOT / name) for name in names)
              and row["n"] == len(set(row["cases"])), "dispatch without verified freeze", row["seq"])
        dispatched.update(row["cases"])
    check(set(selected) <= dispatched <= plans.keys(), "analysis outside authorized dispatch")
    return plans, ROOT / argv_name, verified


def regression(target, case, plan, frozen_commands):
    run = old.selected(ROOT, case)
    reference = old.selected(E, case)
    registry = E / ("planned.jsonl" if plan["role"] == "Multi12" else "regress.jsonl")
    original_plan = old.table(E / ("cases.csv" if plan["role"] == "Multi12" else "regress.csv"))[case]
    old.verify_plan(plan, original_plan)
    historic = old.inspect(reference, original_plan, registry, root=E)
    new = old.inspect(run, plan, frozen_commands, root=ROOT)
    result, differences = regress.compare_baseline(reference, run, historic, new)
    names = ("bank_decisions.jsonl", "activity_edges.jsonl", "edges.jsonl", "switch_control.jsonl",
             "first_block.jsonl", "first_release.jsonl", "openings.jsonl", "release_witness.jsonl")
    result["fields_checked"] += regress.compare(
        case, "control",
        {name: historic["proof"].get(name) for name in names},
        {name: new["proof"].get(name) for name in names}, differences)
    result.update(run=run.as_posix(), reference_run=reference.as_posix(), mismatches=len(differences))
    folder = target / case
    folder.mkdir()
    legacy.dump(folder, "regression.csv", [result])
    legacy.dump(folder, "differences.csv", differences)
    check(not differences, case, "5.7E raw regression differed")
    return result


def group(task):
    target, section, plans, frozen_commands = task
    results, errors = [], []
    if section == "regression":
        for case, plan in plans.items():
            try:
                results.append(regression(target, case, plan, frozen_commands))
                print(case, "independent original-data regression passed", flush=True)
            except Exception:
                errors.append(dict(case=case, traceback=traceback.format_exc()))
    else:
        from fresh_checks import inspect_group
        try:
            results = inspect_group(target, plans, frozen_commands)
        except Exception:
            errors.append(dict(case=next(iter(plans.values()))["input"], traceback=traceback.format_exc()))
    return results, errors


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("section", choices=("formal", "regression"))
    parser.add_argument("--output", required=True)
    parser.add_argument("--input", action="append", default=[])
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    matrix = ROOT / ("cases.csv" if args.section == "formal" else "regress.csv")
    all_plans = old.table(matrix)
    selected = {case: plan for case, plan in all_plans.items()
                if (not args.input or plan["input"] in args.input) and (not args.case or case in args.case)}
    check(selected and set(args.input) <= {v["input"] for v in selected.values()}
          and set(args.case) <= selected.keys() and args.jobs > 0, "valid selection")
    _, commands, manifest = freeze(args.section, selected)
    target = safe_dir(args.output)
    legacy.dump(target, "freeze.csv", manifest)
    groups = defaultdict(dict)
    for case, plan in selected.items():
        groups[plan["input"]][case] = plan
    if args.section == "formal":
        check(all({v["role"] for v in plans.values()} == ROLES.keys() for plans in groups.values()),
              "audit of a validation input requires all roles and its own U")
    tasks = [(target, args.section, plans, commands) for plans in groups.values()]
    results, failures = [], []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for rows, errors in pool.map(group, tasks):
            results.extend(rows)
            failures.extend(errors)
            for item in errors:
                print(item["traceback"], file=sys.stderr, flush=True)
    legacy.dump(target, "regression.csv" if args.section == "regression" else "summary.csv",
                regress.union_columns(results))
    legacy.dump(target, "errors.csv", failures)
    legacy.dump(target, "status.csv", [dict(section=args.section, requested=len(selected), audited=len(results),
                                           windows=400 * len(results), errors=len(failures))])
    check(len(selected) == len(results) and not failures, "incomplete batch audit", target)


if __name__ == "__main__":
    sys.exit(main())
