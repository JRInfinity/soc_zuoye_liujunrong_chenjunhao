#!/usr/bin/env python3
"""Independent 5.7B review from the simulator's original receipts and counters."""

from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import traceback

import audit57 as a
import activity_audit as activity
import raw_counters as raw
from raw_counters import check, load


ROOT = a.ROOT
HERE = a.HERE
REFERENCE = ROOT.parent / "5.7A"
BASE_ROLES = ("U", "F40", "P40")
NEW_MODES = {
    "P8": "p840",
    "P12": "p1240",
    "Relax": "relax40",
    "Boost": "boost40",
    "Joint": "joint40",
}
RAW_COUNTER_STREAMS = (
    "probe.jsonl", "edges.jsonl", "switch_control.jsonl", "switches.tsv",
    "first_block.jsonl", "openings.jsonl", "first_release.jsonl",
    "mapping.json", "chain.tsv", "cpu0_service.bin",
)


def digest(path):
    # Regular inputs and executables may live in read-only project or WSL trees.
    check(path.is_file(), "immutable input unavailable", path)
    return a.sha(path)


def normalize_file(value, directory=None):
    if not value:
        return value
    path = Path(value)
    if not path.is_absolute():
        check(directory is not None, "relative provenance path", path)
        path = directory / path
    return digest(path)


def normalized_command(directory):
    argv, opts = raw.read_launch(directory)
    launch_cwd = Path(load(directory / "launch.json")["cwd"])
    executable = digest(Path(argv[0]))
    positional = []
    # Preserve the order and multiplicity of simulator arguments. The existing
    # launch reader independently checks the verbatim shell command and argv.
    converted = list(argv[1:])
    paths = {"input", "input-second", "binary", "binary-second", "cpu0-binary"}
    for idx, arg in enumerate(converted):
        if arg.startswith("--outdir="):
            wsl_output = Path(arg.partition("=")[2])
            # The archived Windows tree and the live WSL output root are
            # different locations. Match the run identity through both paths.
            check(wsl_output.is_absolute() and wsl_output == launch_cwd and
                  wsl_output.parts[-4:] == directory.parts[-4:], directory,
                  "actual argv output path and process cwd", wsl_output, launch_cwd)
            converted[idx] = "--outdir=<run>"
        elif not arg.startswith("--") and idx + 1 < len(converted) and converted[idx + 1] == "--cpu-count":
            source = Path(arg)
            check(digest(source) == digest(directory / "system_used.py"), directory,
                  "recorded system copy must equal actual invoked source")
            converted[idx] = "<recorded system config>"
        elif arg.removeprefix("--") in paths:
            converted[idx + 1] = normalize_file(converted[idx + 1], directory)
        elif arg.startswith("--"):
            key, equals, value = arg[2:].partition("=")
            if equals and key in paths:
                converted[idx] = "--" + key + "=" + normalize_file(value, directory)
    check("<recorded system config>" in converted, directory, "system source argument not identified")
    for key, value in opts.items():
        if key in paths:
            positional.append((key, normalize_file(value, directory)))
    return executable, tuple(converted), dict(positional)


def config_fields(directory):
    parser = raw.config(directory)
    fields = {}
    launch_cwd = Path(load(directory / "launch.json")["cwd"])
    for section in parser.sections():
        for name, value in parser.items(section):
            if name == "cmd" and section.endswith(".workload"):
                position, sep, remainder = value.partition(" ")
                value = normalize_file(position, directory) + sep + remainder
            elif name == "cwd" and section.endswith(".workload"):
                check(Path(value) == launch_cwd, directory, section, "workload cwd differs from launch", value,
                      launch_cwd)
                value = "<verified launch cwd>"
            elif name == "input_file" and value:
                value = normalize_file(value, directory)
            fields[section + "." + name] = value
    return fields


def run_fields(directory):
    attrs = load(directory / "run.json")
    attrs["binaries"] = [normalize_file(v, directory) for v in attrs["binaries"]]
    return attrs


def compare(case, layer, expected, actual, diffs, old_keys_only=False):
    keys = expected.keys() if old_keys_only else expected.keys() | actual.keys()
    for key in sorted(keys):
        left, right = expected.get(key, "<missing>"), actual.get(key, "<missing>")
        if left != right:
            diffs.append(dict(case=case, layer=layer, field=key, reference=left, actual=right))
    return len(keys)


def compare_baseline(reference_path, new_path, older, newer):
    current = newer["signature"]
    previous = older["signature"]
    case = current["case"]
    changes = []
    checked = 0
    checked += compare(case, "argv", {"normalized": normalized_command(reference_path)},
                       {"normalized": normalized_command(new_path)}, changes)
    checked += compare(case, "config", config_fields(reference_path), config_fields(new_path), changes)
    checked += compare(case, "run", run_fields(reference_path), run_fields(new_path), changes, old_keys_only=True)
    raw_streams = RAW_COUNTER_STREAMS + ("system_used.py",)
    checked += compare(case, "evidence", {k: older["proof"].get(k) for k in raw_streams},
                       {k: newer["proof"].get(k) for k in raw_streams}, changes)
    checked += compare(case, "counters",
                       {k: previous[k] for k in ("native_sha256", "fine_points", "cpu0_mapped_reads",
                                                "cpu0_other_reads", "gates", "blocks")},
                       {k: current[k] for k in ("native_sha256", "fine_points", "cpu0_mapped_reads",
                                               "cpu0_other_reads", "gates", "blocks")}, changes)
    check(len(older["rows"]) == len(newer["rows"]) == 400, case, "window count")
    for idx, (before, after) in enumerate(zip(older["rows"], newer["rows"], strict=True), 1):
        checked += compare(case, f"slice{idx}", before, after, changes, old_keys_only=True)
    checked += compare(case, "endpoints", {str(i): r for i, r in enumerate(older["endpoints"])},
                       {str(i): r for i, r in enumerate(newer["endpoints"])}, changes)
    checked += compare(case, "pairing", {"inputs": older["pairing"], "clocks": older["clocks"]},
                       {"inputs": newer["pairing"], "clocks": newer["clocks"]}, changes)
    return dict(case=case, reference_attempt=reference_path.name, attempt=new_path.name, windows=400,
                fields_checked=checked, mismatches=len(changes), native_sha256=current["native_sha256"],
                probe_sha256=current["probe_sha256"], original_stats_sha256=previous["stats_sha256"],
                stats_sha256=current["stats_sha256"]), changes


@lru_cache(maxsize=10)
def old_firmware_test(program):
    for name in (program, program + ".S"):
        check(digest(ROOT / "firmware" / name) == digest(REFERENCE / "firmware" / name),
              program, name, "5.7A firmware equivalence")


def read_baseline(new, old, program, bank, role):
    old_firmware_test(program)
    # Both roots are required. Historic flag only allows a different script
    # path; normalized argv, source copy, configuration and data are all checked.
    current = a.inspect(new, program, bank, role, historic=True)
    reference = a.inspect(old, program, bank, role, historic=True)
    receipt, mismatches = compare_baseline(old, new, reference, current)
    return current, receipt, mismatches


def check_gap(directory, rows, endpoints):
    for device, end in enumerate(endpoints):
        longest = streak = 0
        for row in rows:
            streak = 0 if row[f"npu{device}_tiles"] else streak + 1
            longest = max(streak, longest)
        gap = end["max_gap_ps"]
        check(longest * raw.STEP <= gap <= min(400, longest + 2) * raw.STEP, directory,
              "native clipped completion gap vs intervals of no tile", device, longest, gap)


def read_activity(directory, program, bank, role):
    old_firmware_test(program)
    mode = NEW_MODES[role]
    case = directory.parent.name
    meta, period, schema, clocks, mapping, elf = a.verify_program(
        directory, case, program, bank, role, direction_name=mode)
    check(meta.get("block_us_is_template_only") is True, directory, "initial block_us describes an argv template")
    normalized_command(directory)
    check(digest(directory / "system_used.py") == digest(ROOT / "system_activity.py"),
          directory, "actual activity configuration differs from current case")
    points, fine, probe = raw.probes(directory, schema, a.END)
    native, stats = raw.stats(directory, schema, a.END)
    raw.segments(points, native, 75, False)
    endpoints = raw.endpoints(directory, points, native, schema, a.END)
    proof = raw.receipt(directory, stats, probe)
    vectors = a.vector_increments(points)
    mapped, other = a.verify_binary_service(directory, mapping, vectors)
    for j, row in enumerate(vectors, 1):
        for i in range(2):
            check(sum(row[i + 4]) == row[i + 4][i], directory, j, "NPU bank mismatch", i)
    rows = a.decisions(directory, role, points, vectors, period, verify_logs=False)
    activity.check_decisions(directory, mode, points, rows)
    gates, blocks = activity.reconstruct_gate(directory, schema, fine, rows, period)
    work = a.validate_work(directory, program, native, rows, clocks)
    for row, begin, end in zip(rows, points[:-1], points[1:], strict=True):
        row["isp_loss"] = raw.dvalue(begin["stream"][0], end["stream"][0], "overflow")
        row["display_loss"] = raw.dvalue(begin["stream"][1], end["stream"][1], "underflow")
    check_gap(directory, rows, endpoints)
    for i, ep in enumerate(endpoints):
        check(sum(row[f"npu{i}_tiles"] for row in rows) == ep["tiles"], directory, "tile total", i)
    signature = dict(
        case=case, stats_sha256=stats[1], probe_sha256=probe[1], native_sha256=a.native_digest(native),
        command_sha256=digest(directory / "command.txt"), mapping_sha256=digest(directory / "mapping.json"),
        gates=gates, blocks=blocks, attempt=directory.name, probe_points=len(points), native_windows=len(native),
        fine_points=len(fine), cpu0_mapped_reads=mapped, cpu0_other_reads=other, simulator_sha256=a.SIM,
        cpu0_elf=elf[0], firmware_checked=4, receipt_fields=len(proof), **work,
    )
    pairing = (mapping, elf, meta["workbegin_ticks"], [[t for t, _ in clocks[i]] for i in (1, 3)],
               meta["roi_start"], meta["roi_end"])
    return dict(rows=rows, proof=proof, signature=signature, pairing=pairing, endpoints=endpoints, clocks=clocks)


def extend_scores(summary, windows, role):
    # Store applied width alongside the legacy binary gate without changing
    # the scored window labels or the independent exact-ratio summary.
    for row in windows:
        row.setdefault("width", 4 * row["gate"])
    widths = [row["width"] for row in windows]
    summary.update({f"width{w}_windows": widths.count(w) for w in (0, 4, 8, 12)})
    summary["width_changes"] = sum(a != b for a, b in zip(widths, widths[1:]))
    summary["gate_changes"] = sum(bool(a) != bool(b) for a, b in zip(widths, widths[1:]))
    summary["mask_device_us"] = sum(widths) * 5
    for field in ("slots", "grants", "gate_idle", "natural_idle", "grant0", "grant1",
                  "grant_isp", "grant_display", "cpu0_commit_read", "cpu0_commit_write", "cpu0_commit_mul"):
        summary[field] = sum(row[field] for row in windows)
    for i in range(4):
        for suffix in ("inst", "cycles"):
            field = f"cpu{i}_{suffix}"
            summary[field] = sum(row[field] for row in windows)
            summary[f"u_{field}"] = sum(row[f"u_{field}"] for row in windows)
    for threshold in (20, 80):
        summary[f"pass{threshold}"] = int(summary["pass_unlimited"] and summary["low_slices"] <= threshold)
    summary["role"] = role


def audit_group(args):
    program, bank, roles, pending = args
    group = f"{program}-{bank}"
    results = []
    base = None
    fixed = None
    errors = []
    for role in roles:
        case = f"{group}-{role}"
        new = a.findrun(ROOT, case)
        if not new:
            if not pending:
                errors.append(dict(case=case, error="No verified new receipt"))
            continue
        try:
            old = a.findrun(REFERENCE, case) if role in BASE_ROLES else None
            if role in BASE_ROLES:
                check(old is not None, case, "missing 5.7A reference")
                audit, receipt, mismatches = read_baseline(new, old, program, bank, role)
            else:
                audit, receipt, mismatches = read_activity(new, program, bank, role), None, []
            if role == "U":
                base = audit
            check(base is not None, case, "matching verified 5.7B CPU-only required")
            if role == "F40":
                fixed = audit
            if role not in ("U", "F40"):
                check(fixed is not None, case, "same-input F40 prior to mechanism audit")
                for j, (state, candidate) in enumerate(zip(fixed["rows"][:5], audit["rows"][:5], strict=True), 1):
                    check(all(value == candidate.get(key) for key, value in state.items()), case,
                          ("first five windows differed from F40", j),
                          {key: (value, candidate.get(key)) for key, value in state.items()
                           if value != candidate.get(key)})
                audit["signature"]["same_five_open_windows"] = 5
            summary, windows = a.score(audit, base)
            extend_scores(summary, windows, role)
            results.append((summary, windows, audit["signature"], receipt, mismatches))
            print(case, "windows", len(windows), "mismatches", len(mismatches), flush=True)
        except Exception:
            errors.append(dict(case=case, error=traceback.format_exc()))
            print(case, "audit error", errors[-1]["error"], flush=True)
    return results, errors


def union_columns(rows):
    names = dict.fromkeys(key for row in rows for key in row)
    return [dict.fromkeys(names, "") | row for row in rows]


def check_plan():
    plan = a.csvrows(ROOT / "cases.csv")
    expected = {f"{p}-{b}-{r}" for p in a.PROGRAMS for b in a.BANKS for r in BASE_ROLES + tuple(NEW_MODES)}
    check(len(plan) == 80 and {r["case"] for r in plan} == expected, "registered cases.csv coverage")
    modes = {"U": "cpu-only", "F40": "fixed40", "P40": "p40"} | NEW_MODES
    for r in plan:
        p, b, role = r["case"].split("-")
        check((r["role"], r["program"], r["bank"], r["layout"], r["base_case"], r["mode"]) ==
              (role, p, b, a.BANKS[b], f"{p}-{b}-U", modes[role]) and
              (r["hz"], r["seed"], r["epoch_ms"], r["first1_us"], r["first3_us"], r["window_us"]) ==
              ("75", "e", "30", "50", "300", "40000"), r["case"], "registered role parameters")


def dispatch(args):
    check(1 <= args.jobs <= 4, "independent workers", args.jobs)
    check_plan()
    roles = BASE_ROLES if args.only == "baseline" else BASE_ROLES + tuple(NEW_MODES)
    selected = [(p, b) for p in a.PROGRAMS for b in a.BANKS
                if not args.input or f"{p}-{b}" in args.input]
    check(len(selected) == (len(args.input) if args.input else 10), "invalid or duplicate input selector")
    out = HERE / args.output
    check(out.parent == HERE and out != HERE, "write under an audit subdirectory only")
    out.mkdir(exist_ok=False)
    results, errors = [], []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for data, failures in pool.map(audit_group, [(p, b, roles, args.pending) for p, b in selected]):
            results.extend(data)
            errors.extend(failures)
    grouped = [[], [], [], [], []]
    for summary, windows, signature, receipt, mismatches in results:
        grouped[0].append(summary)
        grouped[1].extend(windows)
        grouped[2].append(signature)
        if receipt:
            grouped[3].append(receipt)
        grouped[4].extend(mismatches)
    for name, values in zip(("summary.csv", "windows.csv.gz", "raw_receipts.csv",
                             "regression.csv", "regression_differences.csv"), grouped, strict=True):
        a.dump(out, name, union_columns(values))
    a.dump(out, "errors.csv", errors)
    counts = dict(roles=len(results), windows=len(grouped[1]), historical_references=len(grouped[3]),
                  mismatches=len(grouped[4]), errors=len(errors))
    a.dump(out, "status.csv", [counts])
    print(json.dumps(counts))
    check(not errors and not grouped[4], "see audit receipts and differences", out)
    if not args.pending:
        check(len(results) == len(roles) * len(selected), "complete audit coverage", counts)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("baseline", "all"), default="baseline")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--input", action="append", metavar="CHASE-H0")
    parser.add_argument("--pending", action="store_true", help="audit only completed successful copies")
    parser.add_argument("--output", default=datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%S.%fZ"))
    dispatch(parser.parse_args())


if __name__ == "__main__":
    main()
