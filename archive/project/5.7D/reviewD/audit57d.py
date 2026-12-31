#!/usr/bin/env python3
"""Read-only original-evidence audit for 5.7D. Outputs are isolated in reviewD."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sys
import traceback

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE_C = ROOT.parent / "5.7C"
SOURCE_B = ROOT.parent / "5.7B"
sys.path.insert(0, str(SOURCE_C / "reviewC"))

import activity_audit as prior_activity
import audit57 as legacy
import audit57b as development
import holdout as cohort
import raw_counters as raw
import width_audit

NEW_MODES = {"Zero12": "zero12", "Zero20": "zero20", "P16": "p1640", "P20": "p2040"}
OLD_MODES = cohort.MODES
check = raw.check
load = raw.load


@lru_cache(maxsize=None)
def table(path):
    rows = legacy.csvrows(path)
    result = {row["case"]: row for row in rows}
    check(rows and len(rows) == len(result), "duplicate/empty case table", path)
    return result


@lru_cache(maxsize=None)
def commands(path):
    with path.open(encoding="utf-8") as source:
        rows = [json.loads(line) for line in source if line.strip()]
    result = {row["case"]: row["argv"] for row in rows}
    check(rows and len(rows) == len(result), "duplicate/empty command freeze", path)
    return result


def selected(root, case):
    directory = legacy.findrun(root, case)
    check(directory is not None, root.name, case, "successful immutable evidence not available")
    return directory


def verify_freeze(section, plans, selected_cases, command_path):
    stage = "development" if section == "formal" else "regression"
    manifest = "frozen.sha256" if section == "formal" else "regress.sha256"
    canonical_command = "planned.jsonl" if section == "formal" else "regress.jsonl"
    check(legacy.sha(command_path) == legacy.sha(ROOT / canonical_command), "alternate command freeze differs")
    expected_log = {path: legacy.sha(ROOT / path) for path in (manifest, "external.sha256", "firmware.sha256")}
    verified = []
    for name in expected_log:
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            digest, filename = line.split(None, 1)
            target = ROOT / filename.removeprefix("*")
            check(legacy.sha(target) == digest, name, filename, "frozen file fingerprint mismatch")
            verified.append(dict(stage=stage, manifest=name, filename=filename, sha256=digest))
    min_files = {canonical_command, "cases.csv" if section == "formal" else "regress.csv"}
    check(min_files <= {item["filename"] for item in verified if item["manifest"] == manifest},
          "matrix and command both require a freeze entry", manifest)
    records = (ROOT / "order.jsonl").read_bytes().splitlines(keepends=True)
    events = []
    previous = b""
    for number, line in enumerate(records, 1):
        if not line.endswith(b"\n") and number == len(records):
            # A concurrent append is irrelevant after the dispatch already recorded.
            break
        event = json.loads(line)
        check(event["seq"] == number and event["prev"] == sha256(previous).hexdigest(),
              "frozen ordering chain mismatch", number)
        events.append(event)
        previous = line
    stage_events = [line for line in events if line["stage"] == stage]
    seal, = [line for line in stage_events if line["event"] == "seal"]
    check(seal["sha"] == expected_log[manifest], stage, "pre-dispatch freeze hash")
    if section == "formal":
        success = [v for v in events if v["stage"] == "regression" and v["event"] == "complete"]
        check(any(not event["failed"] and event["remaining"] == 0 and event["seq"] < seal["seq"]
                  for event in success), "eight-case regression must complete before the development seal")
        digest, name = (ROOT / "regress.pass").read_text(encoding="utf-8").split()
        check(legacy.sha(ROOT / name) == digest, "primary eight-case receipt fingerprint")
        fixed = table(SOURCE_C / "cases.csv")
        registered = {row["input"] for row in fixed.values()}
        difficulties = {"V2-H1-75", "V2-H1-90", "I48-H0-XV2-75", "V2-H0-XI48-75", "V2-H0-XI48-90"}
        expected = {f"{i}-{r}" for i in registered for r in ("Zero12", "Zero20")}
        expected |= {f"{i}-{r}" for i in difficulties for r in ("P16", "P20")}
        expected |= {"HEAVY-H0-Zero12", "HEAVY-H1-Zero12"}
        check(len(expected) == 76 and plans.keys() == expected, "frozen development matrix coverage")
    dispatched = set()
    for line in stage_events:
        if line["event"] != "dispatch":
            continue
        checks = {row["file"]: row["sha"] for row in stage_events
                  if row["event"] == "checked" and seal["seq"] < row["seq"] < line["seq"]}
        check(all(checks.get(name) == digest for name, digest in expected_log.items())
              and line["seq"] > seal["seq"] and line["n"] == len(set(line["cases"])),
              stage, "dispatch lacks a preceding verified seal", line["seq"])
        dispatched.update(line["cases"])
    check(set(selected_cases) <= dispatched and dispatched <= plans.keys(),
          "only formally dispatched cases may be audited", set(selected_cases) - dispatched)
    return verified


def verify_plan(plan, reference):
    case, role, code = (plan[key] for key in ("case", "role", "mode"))
    check(case == plan["input"] + "-" + role and code == (NEW_MODES | OLD_MODES)[role] and
          plan["base_case"] == plan["input"] + "-U",
          case, "role, selected branch and U name disagree")
    keys = ["input", "layout", "program", "bank", "seed", "hz", "epoch_ms", "first1_us", "first3_us", "window_us"]
    if plan["program"] != "HEAVY":
        keys += ["cpu2_program", "cpu2_bank", "seed_hex", "cpu0_stage_us", "cpu0_first_us", "cpu0_initial"]
    difference = [key for key in keys if plan.get(key, "") != reference.get(key, "")]
    check(not difference, case, "paired frozen workload fields", difference)


def launch(directory, plan, plan_path):
    case, role, mode = (plan[key] for key in ("case", "role", "mode"))
    args, opts = raw.read_launch(directory)
    meta, notice = (load(directory / filename) for filename in ("run.json", "launch.json"))
    for filename in ("status.json", "receipt.json"):
        receipt = load(directory / filename)
        check(receipt["case"] == case and receipt["attempt"] == directory.name and receipt["exit"] == 0
              and receipt["argv"] == args and receipt["started"] <= receipt["ended"],
              case, "actual launch and exit identity", filename)
    outdir = Path(opts["outdir"])
    check(Path(notice["cwd"]) == outdir and outdir.parts[-4:] == directory.parts[-4:],
          case, "actual runtime output path identity")
    expected = commands(plan_path)[case]
    check(args[:1] == expected[:1] and args[2:] == expected[2:],
          case, "actual argv differs from frozen command", plan_path)
    check(legacy.sha(Path(args[0])) == legacy.SIM, case, "actual simulator fingerprint")
    is_new = role in NEW_MODES
    heavy = plan["program"] == "HEAVY"
    script = ("system_activity_heavy.py" if heavy else "system_activity_d.py") if is_new else (
        "system_activity_c.py" if role in development.NEW_MODES else "system_direction_c.py")
    check(Path(args[2]).name == script and legacy.sha(Path(args[2])) ==
          legacy.sha(directory / "system_used.py") == legacy.sha(ROOT / script),
          case, "active system.py provenance")
    expected_mode = None if role in ("F40", "U") else mode
    check(opts.get("direction-mode") == meta["online_mode"] == expected_mode
          and meta["block_us"] == 4 and not meta["replay_periods"] and not opts.get("pm-windows")
          and int(opts["budget-period"]) == (24 if role == "U" else 40)
          and meta["mapping_layout"] == opts["layout"] == plan["layout"],
          case, "effective mode, period, layout, replay and template")
    if is_new or role in development.NEW_MODES:
        check(meta.get("block_us_is_template_only") is True, case, "dynamic width argv intent")
    first1, first3, hz = [int(plan[key]) for key in ("first1_us", "first3_us", "hz")]
    check((int(opts["dynamic-phase-us"]), int(opts["blind-first-cpu3-us"]), int(opts["stream-fps"]))
          == (500, first3, hz), case, "effective background workload phases and video rate")
    if heavy:
        firmware0 = legacy.sha(SOURCE_B / "firmware" / "HEAVY")
        firmware2 = raw.POINTER_O
        check(not opts.get("map-core2"), case, "old HEAVY has original CPU2 pointer")
    else:
        firmware = cohort.fingerprints()
        p2 = plan["cpu2_program"]
        firmware0 = firmware[plan["program"]]
        firmware2 = raw.POINTER_O if p2 == "pointer-O" else firmware[p2]
        check(bool(opts.get("map-core2")) == (p2 != "pointer-O"), case, "CPU2 remap flag")
    elf = [firmware0, legacy.STREAM, firmware2, legacy.STREAM]
    check(all(Path(filename).is_file() for filename in meta["binaries"]), case, "actual ELF missing")
    raw.hardware(directory, meta, opts, role == "U", end=legacy.END, expected_elf=elf)
    clocks = raw.clocks(directory, 500, first3, end=legacy.END, first1=first1)
    schema = load(directory / "probe_schema.json")
    check((schema["unit"], schema["interval"], schema["startup_tick"]) == ("ps", "(begin,end]", legacy.START),
          case, "actual observation boundary")
    return meta, int(opts["budget-period"]), schema, clocks, elf, hz


def inspect(directory, plan, frozen_commands):
    case, role = (plan[key] for key in ("case", "role"))
    meta, period, schema, clocks, elves, hz = launch(directory, plan, frozen_commands)
    heavy = plan["program"] == "HEAVY"
    mapping = legacy.check_pages(directory, plan["bank"]) if heavy else cohort.check_mapping(directory, plan)
    points, fine, probe = raw.probes(directory, schema, legacy.END)
    check(all(len(point.get("request_state", ())) == 2 for point in points),
          case, "native request endpoints must cover both devices")
    native, stats = raw.stats(directory, schema, legacy.END, work_cpus=(0, 2))
    raw.segments(points, native, hz, role == "U")
    endpoints = raw.endpoints(directory, points, native, schema, legacy.END)
    proof = raw.receipt(directory, stats, probe)
    vectors = legacy.vector_increments(points)
    mapped, other = legacy.verify_binary_service(directory, mapping, vectors)
    for k, source_counts in enumerate(vectors, 1):
        for i in (0, 1):
            check(sum(source_counts[i + 4]) == source_counts[i + 4][i],
                  case, "actual NPU DRAM banks agree with the physical pages", k, i)
    if mapping.get("cpu2_pages"):
        total = sum(sum(w[2]) for w in vectors)
        in_bank = sum(w[2][1] for w in vectors)
        check(total > 0 and 100 * in_bank >= 99 * total,
              case, "CPU2 actual decoded-bank distribution", total, in_bank)
    if role == "U":
        check(all(not point["gate"]["slots"] and not any(device["new"] for device in point["npu"] + point["stream"])
                  for point in points), case, "U is DMA free")
    new = role in NEW_MODES
    activity = role in development.NEW_MODES
    rows = legacy.decisions(directory, role, points, vectors, period, verify_logs=not (new or activity))
    if new:
        width_audit.check_decisions(directory, plan["mode"], points, rows)
        gates, blocks = width_audit.reconstruct(directory, schema, fine, rows, period)
    elif activity:
        prior_activity.check_decisions(directory, plan["mode"], points, rows)
        gates, blocks = prior_activity.reconstruct_gate(directory, schema, fine, rows, period)
    else:
        gates, blocks = legacy.check_gate(directory, role, period, schema, fine, rows)
    triggered = {time // 100 + 1: raw.fields(schema["gate"], after)
                 for time, _, after in legacy.readlog(directory, "first_block")}
    check(len(triggered) == blocks, case, "direct first-block evidence count")
    for row, begin, end in zip(rows, points[:-1], points[1:], strict=True):
        row["isp_loss"] = raw.dvalue(begin["stream"][0], end["stream"][0], "overflow")
        row["display_loss"] = raw.dvalue(begin["stream"][1], end["stream"][1], "underflow")
        event = triggered.get(row["slice"])
        row["first_block_tick"] = event["tick"] if event else ""
        row["first_block_npu"] = event["mask"].bit_length() - 1 if event else ""
    for i, endpoint in enumerate(endpoints):
        check(sum(row[f"npu{i}_tiles"] for row in rows) == endpoint["tiles"],
              case, "NPU end-to-end completed tile count", i)
    if role == "U":
        check(all(not ep["tiles"] and not ep["max_gap_ps"] for ep in endpoints), case, "inactive NPU endpoint")
    else:
        development.check_gap(directory, rows, endpoints)
    if heavy:
        work = legacy.validate_work(directory, "HEAVY", native, rows, clocks)
        for row in rows:
            index = row["slice"]
            start = native.get((index - 1) * raw.STEP, {})
            end = native[index * raw.STEP]
            rd, wr, mul, alu, total = (raw.dvalue(start, end, f"system.cpu2.commitStats0.committedInstType::{key}")
                                       for key in ("MemRead", "MemWrite", "IntMult", "IntAlu", "total"))
            check(rd > 0 and not (wr or mul) and total == row["cpu2_inst"] and abs(total - 3 * rd) < 3,
                  case, index, "CPU2 original pointer-chase instruction mix")
            row.update(cpu2_commit_read=rd, cpu2_commit_write=wr, cpu2_commit_mul=mul, cpu2_commit_alu=alu,
                       cpu2_commit_total=total, cpu0_commit_alu=row["work_IntAlu"],
                       cpu0_commit_total=row["work_total"])
    else:
        work = cohort.native_work(directory, plan, native, rows, clocks)
    signature = dict(case=case, attempt=directory.name, run=directory.relative_to(ROOT).as_posix(),
                     probe_points=len(points), fine_points=len(fine), native_windows=len(native),
                     native_sha256=legacy.native_digest(native), stats_bytes=stats[0], stats_sha256=stats[1],
                     probe_sha256=probe[1], command_sha256=proof["command.txt"][1],
                     mapping_sha256=proof["mapping.json"][1], simulator_sha256=legacy.SIM,
                     gates=gates, blocks=blocks, receipt_fields=len(proof), cpu0_elf=elves[0], cpu2_elf=elves[2],
                     cpu0_mapped_reads=mapped, cpu0_other_reads=other, **work)
    pairing = (mapping, elves, meta["workbegin_ticks"], [[t for t, _ in clocks[i]] for i in (1, 3)],
               meta["roi_start"], meta["roi_end"])
    return dict(rows=rows, proof=proof, signature=signature, pairing=pairing, endpoints=endpoints, clocks=clocks)


@lru_cache(maxsize=4)
def reference(case, heavy=False):
    root = SOURCE_B if heavy else SOURCE_C
    directory = selected(root, case)
    plan = table(root / "cases.csv")[case]
    if not heavy:
        evidence = cohort.inspect(directory, plan)
    elif plan["role"] in development.NEW_MODES:
        evidence = development.read_activity(directory, plan["program"], plan["bank"], plan["role"])
    else:
        evidence = legacy.inspect(directory, plan["program"], plan["bank"], plan["role"], historic=True)
    return directory, evidence


def equal_prefix(plan, measured, fixed):
    ignored = {"width", "matched", "quiet", "dense", "next_width", "first_release_tick",
               "masked_ps0", "masked_ps1", "masked_slots0", "masked_slots1"}
    check(measured["pairing"] == fixed["pairing"], plan["case"], "F40 metadata/ELF/full map pairing")
    for left, right in zip(fixed["rows"][:5], measured["rows"][:5], strict=True):
        names = set(right).intersection(left) - ignored
        delta = [key for key in names if left[key] != right[key]]
        check(not delta, plan["case"], "before first decision matches original F40", left["slice"], sorted(delta))


def scoring(plan, measured, baseline):
    summary, windows = legacy.score(measured, baseline)
    development.extend_scores(summary, windows, plan["role"])
    widths = [row["width"] for row in windows]
    summary.update({f"width{width}_windows": widths.count(width) for width in width_audit.WIDTHS})
    summary.update({key: plan[key] for key in ("input", "program", "bank", "hz", "seed", "mode", "kind")})
    summary.update(mask0_us=sum(widths[k] for k in range(len(widths)) for c in range(5) if (5 * k + c) % 2 == 0),
                   mask1_us=sum(widths[k] for k in range(len(widths)) for c in range(5) if (5 * k + c) % 2 == 1))
    for i in range(4):
        summary[f"low{i}"] = sum(bool(row["mask"] & (1 << i)) for row in windows)
    for label, model in (("isp", "stream0"), ("display", "stream1")):
        summary[label + "_due"] = sum(w[model + ".rasterLines"] for w in windows)
        summary[label + "_delivered"] = sum(w[model + ".deliveredLines"] for w in windows)
    for i, name in enumerate(("npu0", "npu1", "isp", "display")):
        summary[name + "_requests"] = sum(w[f"device{i}_new"] for w in windows)
    summary.update({key: sum(w[key] for w in windows) for key in ("blocked0", "blocked1")})
    for i, endpoint in enumerate(measured["endpoints"]):
        summary.update({f"npu{i}_{key}": value for key, value in endpoint.items()})
    decisions = [dict(case=plan["case"], slice=row["slice"], P=row["P"], S=row["S"], matched=row["matched"],
                      quiet=row["quiet"], dense=row["dense"], width=row["width"], next_width=row["next_width"])
                 for row in windows[4:399] if "matched" in row]
    return summary, windows, decisions


def execute_one(directory, case, section, frozen_commands):
    heavy = case.startswith("HEAVY-")
    source = SOURCE_B if heavy else SOURCE_C
    old_plan = table(source / "cases.csv")
    if section == "historical":
        plan = old_plan[case]
        found, measured = reference(case, heavy)
    else:
        plan = table(ROOT / ("regress.csv" if section == "regression" else "cases.csv"))[case]
        verify_plan(plan, old_plan[plan["base_case"]])
        found = selected(ROOT, case)
        measured = inspect(found, plan, frozen_commands)
    base_path, baseline = reference(plan["base_case"], heavy)
    if section == "formal":
        _, fixed = reference(plan["input"] + "-F40", heavy)
        equal_prefix(plan, measured, fixed)
    summary, windows, decisions = scoring(plan, measured, baseline)
    receipt = dict(measured["signature"], baseline_run=base_path.as_posix(),
                   baseline_stats_sha256=baseline["signature"]["stats_sha256"])
    target = directory / case
    target.mkdir()
    legacy.dump(target, "windows.csv.gz", windows)
    legacy.dump(target, "decisions.csv", decisions)
    (target / "raw_files.json").write_text(json.dumps(measured["proof"], indent=2) + "\n", encoding="utf-8")
    if section == "regression":
        historic_path, historic = reference(case, heavy)
        match, differences = development.compare_baseline(historic_path, found, historic, measured)
        legacy.dump(target, "regression.csv", [match])
        legacy.dump(target, "regression_mismatches.csv", differences)
        check(not differences, case, "5.7C technical regression has mismatches", match["mismatches"])
    print(case, "independent raw audit complete", flush=True)
    return summary, receipt


def run_group(task):
    target, cases, section, frozen_commands = task
    accepted = []
    errors = []
    for case in cases:
        try:
            accepted.append(execute_one(target, case, section, frozen_commands))
        except Exception:
            text = traceback.format_exc()
            errors.append(dict(case=case, error=text))
            print(text, file=sys.stderr, flush=True)
    return accepted, errors


def main():
    selector = argparse.ArgumentParser(description=__doc__)
    selector.add_argument("section", choices=("formal", "regression", "historical"))
    selector.add_argument("--case", action="append", default=[])
    selector.add_argument("--input", action="append", default=[])
    selector.add_argument("--commands", type=Path)
    selector.add_argument("--jobs", type=int, default=2)
    selector.add_argument("--output", required=True)
    args = selector.parse_args()
    target = HERE / args.output
    check(target.resolve().is_relative_to(HERE) and target.resolve() != HERE,
          "output path must be a new reviewD subdirectory")
    if args.section == "historical":
        check(args.case or args.input, "choose a small historical case or input explicitly")
        plans = table(SOURCE_C / "cases.csv") | table(SOURCE_B / "cases.csv")
    else:
        plans = table(ROOT / ("regress.csv" if args.section == "regression" else "cases.csv"))
        if args.commands is None:
            filename = "regress.jsonl" if args.section == "regression" else "planned.jsonl"
            args.commands = ROOT / filename
        commands(args.commands)
    check(set(args.case) <= plans.keys() and set(args.input) <= {row["input"] for row in plans.values()},
          "unknown case or input")
    groups = defaultdict(list)
    for case, plan in plans.items():
        if (not args.case or case in args.case) and (not args.input or plan["input"] in args.input):
            groups[plan["input"]].append(case)
    check(groups and args.jobs > 0, "no selected work or invalid process limit")
    target.mkdir(parents=True, exist_ok=False)
    if args.section != "historical":
        try:
            files = verify_freeze(args.section, plans, [case for group in groups.values() for case in group],
                                  args.commands)
            legacy.dump(target, "freeze_verified.csv", files)
        except Exception:
            (target / "freeze_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            raise
    summary, receipts, errors = [], [], []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        tasks = [(target, cases, args.section, args.commands) for cases in groups.values()]
        for accepted, failures in pool.map(run_group, tasks):
            for row, receipt in accepted:
                summary.append(row)
                receipts.append(receipt)
            errors.extend(failures)
    legacy.dump(target, "summary.csv", development.union_columns(summary))
    legacy.dump(target, "raw_receipts.csv", development.union_columns(receipts))
    legacy.dump(target, "errors.csv", errors)
    requested = sum(map(len, groups.values()))
    legacy.dump(target, "status.csv", [dict(section=args.section, requested=requested,
                                           audited=len(summary), windows=400 * len(summary), errors=len(errors))])
    check(len(summary) == requested and not errors, "independent audit incomplete", target)
    return 0


if __name__ == "__main__":
    sys.exit(main())

