"""Independent verification of 5.7F launch, counters, work and decisions."""

from bisect import bisect_right
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json
import struct

from audit57f import (ROOT, US, START, END, PROGRAM_FIELDS, ROLES, E, check, sha,
                      old, legacy, raw, cohort, regress, width_audit, activity_audit)

ROW = 131072
PAGE = 4096
VA = 0x60000000
CHASERS = {"K20": 5, "K44": 11, "K56": 14, "L36": 9, "pointer-O": 0}
DYNAMIC = {"T275": (275, 135), "T725": (725, 315)}
MAPPED = set(CHASERS) | set(DYNAMIC) | {"V5"}
SCRIPTS = {"P12": "system_activity_c_f.py", "Zero20": "system_activity_d_f.py",
           "Multi12": "system_activity_e_f.py"}
DECISION_ROLES = {"P40", "P12", "Zero20", "Multi12"}
MEDIA_PAYLOAD = {
    "input": "d812d9daf661bd1d41a0f964b5598d649c04f84108f7cf23f1043e4d4aad792d",
    "input-second": "bbe369628a3a8673151e4c201e32b98148709fa42199ef4ec8bb1b16c9395630",
}


@lru_cache(maxsize=1)
def firmware():
    directory = ROOT / "firmwareF"
    variants = raw.load(directory / "manifest.json")
    specs = {run["name"]: run for run in variants}
    check(len(specs) == len(variants) == 7 and specs.keys() == MAPPED - {"pointer-O"},
          "complete new firmware manifest")
    registry = raw.load(directory / "seed_registry.json")
    new_seeds = registry["seeds"]
    check(len(set(new_seeds.values())) == 2 and not set(new_seeds.values()) & set(registry["prior"]),
          "distinct new shuffle seeds")
    seed_evidence = {r["seed"]: r for r in legacy.csvrows(directory / "order_checks.csv")}
    check(seed_evidence.keys() == new_seeds.keys(), "actual RV64 order evidence for both seeds")
    for name, run in specs.items():
        exe = directory / name
        source = directory / (name + ".S")
        check(sha(exe) == run["sha256"] and exe.stat().st_size == run["bytes"]
              and sha(source) == run["source_sha256"], "actual guest file bytes", name)
        check(run["seed_hex"] == new_seeds[run["seed"]] and run["seed_hex"] in source.read_text()
              and int(run["nodes_va"], 0) == VA and int(run["order_va"], 0) == 0x411200
              and run["node_count"] == 65536 and run["node_bytes"] == 64,
              "guest seed, 4MiB and virtual layout", name)
        if name in CHASERS:
            check(run["extra_ops"] == 4 * CHASERS[name] and run["loop_instructions"] == 3 + run["extra_ops"],
                  "fixed per-node arithmetic", name)
        elif name in DYNAMIC:
            check((run["period_us"], run["first_us"]) == DYNAMIC[name] and run["extra_ops"] == 36
                  and run["marker_base"] == 9000 and run["epoch_ns"] == START // 1000,
                  "time and marker policy frozen in guest", name)
        else:
            check(run["stride_lines"] == 5 and run["full_sweep_lines"] == 65536, "stream guest stride")
    for seed, hex_value in new_seeds.items():
        computed = cohort.chain_order(int(hex_value, 0))
        binary_order = struct.pack("<65536I", *computed)
        evidence = seed_evidence[seed]
        check(len(set(computed)) == 65536 and (directory / f"order_{seed}.u32le").read_bytes() == binary_order
              and (directory / f"first256_{seed}.u32le").read_bytes() == binary_order[:1024],
              seed, "independent Fisher–Yates and RV64 observed order agree")
        check(evidence["seed_hex"] == hex_value and evidence["match"] == evidence["ring_closure"] == "1"
              and int(evidence["first_node"]) == computed[0] and int(evidence["unique_nodes"]) == 65536
              and evidence["main_sha256"] == specs[evidence["emulated_elf"]]["sha256"]
              and evidence["observed_chain_sha256"] == sha256(binary_order).hexdigest()
              and evidence["observed_first256_sha256"] == sha256(binary_order[:1024]).hexdigest(),
              seed, "exact executed seed, ring closure and raw-order receipt")
    v5_order = struct.pack("<65536I", *(5 * i % 65536 for i in range(65536)))
    check((directory / "V5_lines.u32le").read_bytes() == v5_order, "actual V5 RV64 stride sequence")
    functional = {r["name"]: r for r in legacy.csvrows(directory / "functional_checks.csv")}
    check(functional.keys() == specs.keys() and all(r["passed"] == "1" for r in functional.values()),
          "RV64 runtime checks cover every unique firmware ELF")
    return specs


def launch(directory, plan, command_file):
    case, role, mode = (plan[key] for key in ("case", "role", "mode"))
    check(case == plan["input"] + "-" + role and mode == ROLES[role] and
          plan["base_case"] == plan["input"] + "-U", case, "consistent role and exact U")
    argv, opts = raw.read_launch(directory)
    launch_data, meta = [raw.load(directory / name) for name in ("launch.json", "run.json")]
    for name in ("status.json", "receipt.json"):
        entry = raw.load(directory / name)
        check(entry["case"] == case and entry["attempt"] == directory.name and entry["exit"] == 0
              and entry["argv"] == argv and entry["started"] <= entry["ended"], case, name, "actual launch")
    frozen = old.commands(command_file)[case]
    check(argv[0] == frozen[0] and argv[2:] == frozen[2:], case, "actual frozen command except output")
    outdir = Path(opts["outdir"])
    check(outdir == Path(launch_data["cwd"]) and outdir.parts[-4:] == directory.parts[-4:],
          case, "captured WSL cwd and archived attempt")
    check(sha(Path(argv[0])) == legacy.SIM, case, "unchanged instrumented gem5 binary")
    expected_script = ROOT / SCRIPTS.get(role, "system_direction_c_f.py")
    check(Path(argv[2]).resolve() == expected_script.resolve()
          and sha(Path(argv[2])) == sha(directory / "system_used.py"), case, "actual isolated driver")
    for key, wanted in MEDIA_PAYLOAD.items():
        check(sha(Path(opts[key])) == wanted, case, key, "frozen NPU input bytes")
    period = 24 if role == "U" else 40
    control = mode if role in DECISION_ROLES else None
    check(opts.get("direction-mode") == meta["online_mode"] == control
          and opts["layout"] == meta["mapping_layout"] == plan["layout"]
          and not opts.get("pm-windows") and not meta["replay_periods"] and meta["block_us"] == 4
          and int(opts["budget-period"]) == period,
          case, "actual control and no replay")
    if role in SCRIPTS:
        check(meta["block_us_is_template_only"] is True, case, "dynamic width and old template do not conflict")
    first1, first3, hz = [int(plan[key]) for key in ("first1_us", "first3_us", "hz")]
    check((first1, first3, int(opts["dynamic-phase-us"]), int(opts["blind-first-cpu3-us"]),
           int(opts["stream-fps"])) == (50, 300, 500, 300, hz),
          case, "fixed background phases and actual video Hz")
    cpu0, cpu2 = plan["program"], plan["cpu2_program"]
    has_map = cpu2 != "pointer-O"
    check(cpu0 in MAPPED and cpu2 in MAPPED and bool(opts.get("map-core2")) == has_map, case, "distinct program roles")
    if has_map:
        check(str(opts.get("second-bank")) == plan["cpu2_bank"][-1], case, "actual explicit CPU2 bank option")
    spec = firmware()
    check(plan["seed_hex"] == spec[cpu0]["seed_hex"], case, "CPU0 seed and firmware")
    if has_map and plan.get("cpu2_seed_hex"):
        check(plan["cpu2_seed_hex"] == spec[cpu2]["seed_hex"], case, "CPU2 seed and firmware")
    elves = [spec[cpu0]["sha256"], legacy.STREAM,
             spec[cpu2]["sha256"] if has_map else raw.POINTER_O, legacy.STREAM]
    check(all(Path(p).is_file() for p in meta["binaries"]), case, "actual guest ELF files")
    cfg, _ = raw.hardware(directory, meta, opts, role == "U", end=END, expected_elf=elves)
    check(len({cfg[f"system.cpu{i}.workload"]["pid"] for i in range(4)}) == 4,
          case, "distinct simulated guest process addresses")
    clocks = raw.clocks(directory, 500, first3, end=END, first1=first1)
    schema = raw.load(directory / "probe_schema.json")
    check((schema["unit"], schema["interval"], schema["startup_tick"]) == ("ps", "(begin,end]", START),
          case, "event-after, same-tick scope")
    return meta, period, schema, clocks, elves, hz


def page_plan(directory, plan):
    observed = raw.load(directory / "mapping.json")
    case = plan["case"]
    cpu0, cpu2 = observed["cpu_pages"], observed.get("cpu2_pages", [])
    npu0, npu1 = observed["npu_pages"]
    base = observed["pool_base"]
    check(observed["layout"] == plan["layout"] and observed["pool_pages"] == 40960
          and observed["npu_pool_pages"] == 2048 and observed["cached"] and observed["cpu_va"] == VA,
          case, "actual pool parameters")
    start = (base + ROW - 1) // ROW * ROW
    nodes = (base + 2048 * PAGE + ROW - 1) // ROW * ROW
    def page_list(label, offset):
        bank = lambda j: j % 8 if label == "SP" else int(label[-1])
        return [nodes + ROW * (j // 2 + offset) + 8192 * bank(j // 2) + PAGE * (j % 2)
                for j in range(1024)]
    check(cpu0 == page_list(plan["bank"], 0), case, "all CPU0 VA-to-PA edges")
    check(npu0 == [start + ROW * j for j in range(17)]
          and npu1 == [start + ROW * (17 + j) + 12288 for j in range(17)], case, "all NPU pages")
    groups = (cpu0, cpu2, npu0, npu1)
    addresses = sum(groups, [])
    check(len(addresses) == len(set(addresses)) and
          all(p % PAGE == 0 and base <= p and p + PAGE <= base + 40960 * PAGE <= 2**29 for p in addresses),
          case, "no physical alias and within configured memory")
    regions = [{p // 8192 for p in pages} for pages in groups]
    check(all(not a & b for i, a in enumerate(regions) for b in regions[i + 1:]),
          case, "row isolation, including same-bank CPU0 and CPU2")
    check(observed["cpu_map_sha256"] == sha256(struct.pack("<1024Q", *cpu0)).hexdigest(),
          case, "CPU0 map fingerprint")
    if plan["cpu2_program"] == "pointer-O":
        check(not cpu2, case, "CPU2 historical unpinned program")
    else:
        check(cpu2 == page_list(plan["cpu2_bank"], 512)
              and observed["cpu2_cached"] and observed["cpu2_va"] == VA
              and observed["cpu2_map_sha256"] == sha256(struct.pack("<1024Q", *cpu2)).hexdigest(),
              case, "separate cacheable CPU2 page table")
        cohort.check_regions(directory, cpu2)
    return observed


def program_marks(directory, cpu, name):
    path = directory / f"cpu{cpu}_phase.tsv"
    if name not in DYNAMIC:
        check(not path.exists() or not legacy.csvrows(path, "\t"), directory, cpu, "unexpected phase markers")
        return []
    every, first = DYNAMIC[name]
    theoretical = [0, *range(first, 40000, every)]
    measured = legacy.csvrows(path, "\t")
    check(len(measured) == len(theoretical), directory, cpu, "all CPU2 switch markers")
    result = []
    for i, (row, us) in enumerate(zip(measured, theoretical, strict=True)):
        target, observed = int(row["target_tick"]), int(row["actual_tick"])
        state = "chase" if i % 2 else "compute"
        check((int(row["idx"]), target, row["state"]) == (i, START + us * US, state)
              and target <= observed < target + min(first, every) * US and observed % 1000 == 0
              and (not result or result[-1]["actual_tick"] < observed),
              directory, cpu, "actual guest time and marker", i, row)
        result.append(dict(case=directory.parent.name, cpu=cpu, index=i, target_tick=target,
                           actual_tick=observed, state=state, delay_ps=observed - target))
    return result


def program_work(directory, plan, native, rows, clocks):
    case = plan["case"]
    grouped = []
    totals = Counter()
    for cpu, name in ((0, plan["program"]), (2, plan["cpu2_program"])):
        marks = program_marks(directory, cpu, name)
        grouped.extend(marks)
        switches = marks[1:]
        ticks = [m["actual_tick"] for m in switches]
        for row in rows:
            j = row["slice"]
            observed = native[j * raw.STEP]
            prior = native.get((j - 1) * raw.STEP, {})
            prefix = f"system.cpu{cpu}.commitStats0.committedInstType::"
            counts = [raw.dvalue(prior, observed, prefix + field)
                      for field in ("MemRead", "MemWrite", "IntMult", "IntAlu", "total")]
            read, write, multiply, alu, inst = counts
            check(min(counts) >= 0 and inst == row[f"cpu{cpu}_inst"], case, cpu, j, "retired instruction types")
            if name in DYNAMIC:
                begin, end = [bisect_right(ticks, row[k]) for k in ("begin_tick", "end_tick")]
                state = "mixed" if begin != end else switches[begin - 1]["state"] if begin else "compute"
            else:
                state = "stream" if name == "V5" else "chase"
            if state == "chase":
                n = 9 if name in DYNAMIC else CHASERS[name]
                work_edge = 15 if name in DYNAMIC else n
                check(read > 0 and write == 0 and abs(multiply - n * read) <= work_edge,
                      case, cpu, j, "guest dependent-load loop and committed arithmetic", counts)
                if name not in DYNAMIC:
                    loop = 3 + 4 * n
                    check(abs(inst - loop * read) < loop, case, cpu, j, "exact known static loop", counts)
            elif state == "stream":
                check(read > 0 and write > 0 and abs(read - write) <= 1 and multiply == 0,
                      case, cpu, j, "named stride loop does actual reads and writes", counts)
            elif state == "compute":
                check(read <= 1 and write == 0 and multiply > 0,
                      case, cpu, j, "register-phase work and at most one boundary load", counts)
            else:
                check(write == 0 and multiply > 0, case, cpu, j, "dynamic mixed phase", counts)
            totals[f"cpu{cpu}_{state}_windows"] += 1
            row.update({f"cpu{cpu}_commit_{field}": value for field, value in
                        zip(("read", "write", "mul", "alu", "total"), counts, strict=True)})
            row[f"cpu{cpu}_phase"] = state
    for row in rows:
        for cpu in (1, 3):
            row[f"cpu{cpu}_state"] = legacy.state_at(row["slice"], [v for _, v in clocks[cpu]])
    return grouped, dict(totals)


def width_witnesses(directory, fine, schema, rows):
    """Locate a local real candidate in the first changed 4us cell, then verify its slot."""
    actual = {}
    for sample in legacy.readlog(directory, "width_witness"):
        t, old_width, new_width, raw_before, raw_after = sample
        transition = int(t) // 100
        check(transition not in actual and t == transition * 100, directory, t, "witness identity")
        actual[transition] = (old_width, new_width, raw.fields(schema["gate"], raw_before),
                              raw.fields(schema["gate"], raw_after))
    output = []
    consumed = set()
    positions = {point["tick"]: point for point in fine}
    for previous, window in zip(rows, rows[1:]):
        old_width, new_width = previous["width"], window["width"]
        if old_width == new_width:
            continue
        decision_tick = window["begin_tick"]
        t = (decision_tick - START) // US
        expected = None
        for cell in range(t, t + 100, 4):
            if not min(old_width, new_width) <= cell % 20 < max(old_width, new_width):
                continue
            device = (cell // 20) % 2
            lo_tick = START + cell * US
            hi_tick = lo_tick + 4 * US
            left, right = positions[lo_tick], positions[hi_tick]
            increments = raw.gate_interval(left, right)
            key = f"candidate{device}"
            if increments[key] > 0:
                expected = (left, right, device, key)
                break
        tick = ""
        device = ""
        transition = t // 100
        if expected is None:
            check(transition not in actual, directory, t, "no native candidate but unexpected witness")
        else:
            left, right, device, candidate = expected
            check(transition in actual, directory, t, "missing first affected native candidate")
            wanted_old, wanted_new, a, b = actual[transition]
            consumed.add(transition)
            tick = b["tick"]
            mask = 1 << device if new_width > old_width else 0
            changed = {candidate, "slots"}
            if mask:
                changed |= {f"blocked{device}", "gate_idle"}
            else:
                changed |= {f"grant{device}", "grants"}
            check((wanted_old, wanted_new) == (old_width, new_width)
                  and left["tick"] <= a["tick"] < tick <= right["tick"]
                  and tick == a["next_slot"] == a["tick"] + 40000
                  and b["next_slot"] == tick + 40000 and (tick - START) % 40000 == 0
                  and a["mask"] == b["mask"] == mask and a["period"] == b["period"] == 40
                  and (not a["borrow"] and not b["borrow"])
                  and all((b[k] - a[k]) == (k in changed) for k in raw.GATE),
                  directory, t, "one real selected/blocked candidate on scheduled slot")
            # The candidate is the first in the affected part of this window,
            # not merely a later candidate with the desired source.
            for key in raw.GATE:
                lo, hi = left["gate"][key], right["gate"][key]
                check(lo <= a[key] <= b[key] <= hi, directory, t, key, "witness fits hard counters")
            check(a[candidate] == left["gate"][candidate], directory, t, "earliest candidate within its 4us cell")
        output.append(dict(case=directory.parent.name, slice=window["slice"], decision_tick=decision_tick,
                           before_width=old_width, after_width=new_width, first_slot=tick, device=device,
                           local_effect=("blocked" if new_width > old_width else "released") if tick else "",
                           decision_to_slot_ps=tick - decision_tick if tick else "", no_witness=int(not tick)))
    check(consumed == actual.keys(), directory, "unmatched width-witness rows", actual.keys() - consumed)
    return output


def phase_response(directory, marks, rows, witness):
    """Associate decisions/events with actual CPU2 markers, keeping no-effect cases."""
    records = []
    witness = {r["slice"]: r for r in witness}
    for j, mark in enumerate(marks[1:], 1):
        t = mark["actual_tick"]
        until = marks[j+1]["actual_tick"] if j + 1 < len(marks) else END
        k = (t - START - 1) // raw.STEP if t > START else 0
        should_enter = mark["state"] == "chase"
        span = [row for row in rows[k:] if t <= row["begin_tick"] < until]
        prevailing = rows[k]["width"]
        target = lambda width: (width == 12) if should_enter else (width != 12)
        first_change = None if target(prevailing) else next((row for row in span if target(row["width"])), None)
        evidence = witness.get(first_change["slice"]) if first_change else None
        # Width is indexed by its action window. Activity masks and validity
        # on our detailed rows describe the decision just after that row.
        decisions = [rows[row["slice"] - 2] if row["slice"] >= 6 else {} for row in span]
        active = sum(int(row.get("active_mask", 0)).bit_count() >= 2 for row in decisions)
        dense = sum(bool(row.get("dense", 0)) for row in decisions)
        # State at each hard edge is the next width; span begins after the marker.
        decision = first_change["begin_tick"] if first_change else ""
        observed = evidence["first_slot"] if evidence else ""
        in_phase = bool(observed and observed < until)
        status = ("already" if target(prevailing) else "no_boundary" if not span else
                  "dense_first" if not decision and should_enter and dense else
                  "missing" if not decision and all(not row.get("p_valid", 0) for row in decisions) else
                  "missed" if not decision else "no_witness" if not observed else
                  "observed" if in_phase else "after_end")
        records.append(dict(case=directory.parent.name, index=mark["index"], mark_tick=t, end_tick=until,
                            target_tick=mark["target_tick"], marker_lag_ps=mark["delay_ps"],
                            state=mark["state"], observed_width=prevailing, expected_mid=int(should_enter),
                            full_decision_windows=len(span), two_active=active, dense=dense,
                            alignment=("already_target" if target(prevailing) else "decision_observed" if decision
                                       else "no_matching_decision"),
                            decision_tick=decision, decision_delay_ps=decision - t if decision else "",
                            first_real_slot=observed, actual_effect_delay_ps=observed - t if observed else "",
                            decision_to_slot_ps=observed - decision if observed else "",
                            only_decision=int(bool(decision and not in_phase)),
                            initial_overlap=int(t < START + 500 * US), status=status))
    return records


def inspect(directory, plan, command_file):
    case, role = (plan[key] for key in ("case", "role"))
    meta, period, schema, clocks, elves, hz = launch(directory, plan, command_file)
    mapping = page_plan(directory, plan)
    points, fine, probe = raw.probes(directory, schema, END)
    check(len(points) == 401 and all(len(q.get("request_state", ())) == 2 for q in points),
          case, "both NPU states and all boundary counts")
    native, stats = raw.stats(directory, schema, END, work_cpus=(0, 2))
    raw.segments(points, native, hz, role == "U")
    endpoints = raw.endpoints(directory, points, native, schema, END)
    vectors = legacy.vector_increments(points)
    mapped, unmapped = legacy.verify_binary_service(directory, mapping, vectors)
    for j, source in enumerate(vectors, 1):
        check(all(sum(source[4 + i]) == source[4 + i][i] for i in range(2)), case, j, "NPU banks")
    cpu2_total = sum(sum(q[2]) for q in vectors)
    cpu2_on_bank = sum(q[2][int(plan["cpu2_bank"][-1])] for q in vectors) if mapping.get("cpu2_pages") else ""
    if mapping.get("cpu2_pages"):
        check(cpu2_total > 0 and 100 * cpu2_on_bank >= 99 * cpu2_total,
              case, "CPU2 observed native read service locality", cpu2_on_bank, cpu2_total)
    if role == "U":
        check(not any(p["gate"]["slots"] or any(q["new"] for q in p["npu"] + p["stream"]) for p in points),
              case, "U has no activity from the four devices")
    rows = legacy.decisions(directory, role, points, vectors, period, verify_logs=role == "P40")
    if role in ("Multi12", "Zero20"):
        width_audit.check_decisions(directory, plan["mode"], points, rows)
        actions, blocks = width_audit.reconstruct(directory, schema, fine, rows, period)
    elif role == "P12":
        activity_audit.check_decisions(directory, plan["mode"], points, rows)
        actions, blocks = activity_audit.reconstruct_gate(directory, schema, fine, rows, period)
    else:
        actions, blocks = legacy.check_gate(directory, role, period, schema, fine, rows)
        for row in rows:
            row["width"] = 4 * row["gate"]
    first = {t // 100 + 1: raw.fields(schema["gate"], after)
             for t, _, after in legacy.readlog(directory, "first_block")}
    check(blocks == len(first), case, "real first blocked slot per affected window")
    for row, a, b in zip(rows, points[:-1], points[1:], strict=True):
        row["isp_loss"] = raw.dvalue(a["stream"][0], b["stream"][0], "overflow")
        row["display_loss"] = raw.dvalue(a["stream"][1], b["stream"][1], "underflow")
        slot = first.get(row["slice"])
        row["first_block_tick"] = slot["tick"] if slot else ""
        row["first_block_npu"] = slot["mask"].bit_length() - 1 if slot else ""
    for i, endpoint in enumerate(endpoints):
        check(sum(row[f"npu{i}_tiles"] for row in rows) == endpoint["tiles"], case, "NPU per-window increment", i)
    if role == "U":
        check(all(not q["tiles"] and not q["max_gap_ps"] for q in endpoints), case, "no progress on unused devices")
    else:
        regress.check_gap(directory, rows, endpoints)
    marks, work = program_work(directory, plan, native, rows, clocks)
    proof = raw.receipt(directory, stats, probe)
    if role == "Multi12":
        check("width_witness.jsonl" in proof, directory, "changed-width witness file is part of the raw receipt")
    witness = width_witnesses(directory, fine, schema, rows) if role == "Multi12" else []
    response = phase_response(directory, marks, rows, witness) if role == "Multi12" else []
    signature = dict(case=case, attempt=directory.name, run=directory.relative_to(ROOT).as_posix(),
                     native_windows=len(native), probe_points=len(points), fine_points=len(fine),
                     native_sha256=legacy.native_digest(native), stats_bytes=stats[0], stats_sha256=stats[1],
                     command_sha256=proof["command.txt"][1], probe_sha256=probe[1],
                     mapping_sha256=proof["mapping.json"][1], simulator_sha256=legacy.SIM,
                     cpu0_elf=elves[0], cpu2_elf=elves[2],
                     cpu0_mapped_reads=mapped, cpu0_other_reads=unmapped, cpu2_reads=cpu2_total,
                     cpu2_reads_at_configured_bank=cpu2_on_bank, gates=actions, blocks=blocks,
                     cpu2_marks=len(marks), width_witness_present=int("width_witness.jsonl" in proof),
                     width_changes_with_candidate=sum(bool(r["first_slot"]) for r in witness),
                     width_changes_without_candidate=sum(not r["first_slot"] for r in witness), **work)
    # The scheduled targets match between roles. Their *actual* times are verified
    # separately because memory interference may shift guest execution timing.
    pairing = (mapping, elves, meta["workbegin_ticks"], [[t for t, _ in clocks[i]] for i in (1, 3)],
               [(m["target_tick"], m["state"]) for m in marks], meta["roi_start"], meta["roi_end"])
    return dict(rows=rows, signature=signature, pairing=pairing, endpoints=endpoints, proof=proof,
                marks=marks, witness=witness, phase_response=response)


def inspect_group(target, plans, command_file):
    specimen = next(iter(plans.values()))
    label = specimen["input"]
    key = lambda row: tuple(row.get(field, "") for field in PROGRAM_FIELDS)
    check(all(key(row) == key(specimen) for row in plans.values()), label, "same guest input frozen for all six roles")
    folder = target / label
    folder.mkdir()
    measured = {}
    scores = []
    for role in ROLES:
        name = label + "-" + role
        plan = plans[name]
        directory = old.selected(ROOT, name)
        current = inspect(directory, plan, command_file)
        measured[role] = current
        result, windows = legacy.score(current, measured["U"])
        result.update({k: plan.get(k, "") for k in ("input", "program", "bank", "cpu2_program",
                                                    "cpu2_bank", "hz", "seed", "role", "mode")})
        valid = result["pass_unlimited"]
        result.update(pass20=int(valid and result["low_slices"] <= 20),
                      pass80=int(valid and result["low_slices"] <= 80))
        widths = Counter(row["width"] for row in windows)
        result.update({f"width{w}": widths[w] for w in (0, 4, 12, 20)})
        result.update(width_changes=sum(a["width"] != b["width"] for a, b in zip(windows, windows[1:])),
                      gate_changes=sum(a["gate"] != b["gate"] for a, b in zip(windows, windows[1:])),
                      masked_cells=sum(5 for row in windows if row["width"]),
                      mask0_us=sum(row["width"] * (3 if j % 2 == 0 else 2) for j, row in enumerate(windows)),
                      mask1_us=sum(row["width"] * (2 if j % 2 == 0 else 3) for j, row in enumerate(windows)))
        result.update(period_pulses=0, windows_blocked=sum(row["gate_idle"] > 0 for row in windows),
                      width_changes_with_candidate=current["signature"]["width_changes_with_candidate"],
                      width_changes_without_candidate=current["signature"]["width_changes_without_candidate"])
        for i, guest in ((0, plan["program"]), (2, plan["cpu2_program"])):
            aggregate = {k: sum(row[f"cpu{i}_commit_{k}"] for row in windows) for k in ("read", "write", "mul")}
            active = "write" if guest == "V5" else "read"
            postfix = "" if i == 0 else "2"
            result[f"unit{postfix}"] = "updates_8B" if active == "write" else "pointer_steps"
            result[f"useful{postfix}"] = aggregate[active]
            if i == 0:
                result.update(work_loads=aggregate["read"], work_stores=aggregate["write"],
                              work_IntMult=aggregate["mul"])
            else:
                result["cpu2_mult"] = aggregate["mul"]
        result.update(cpu2_marks=len(current["marks"]),
                      cpu2_max_late_ps=max((m["delay_ps"] for m in current["marks"]), default=""),
                      mapped_reads=current["signature"]["cpu0_mapped_reads"],
                      off_map_reads=current["signature"]["cpu0_other_reads"])
        for i, source in enumerate(("npu0", "npu1", "isp", "display")):
            result[f"{source}_requests"] = sum(row[f"device{i}_new"] for row in windows)
        for i in range(4):
            result[f"low{i}"] = sum(bool(row["mask"] & (1 << i)) for row in windows)
            for field in ("inst", "cycles"):
                for prefix in ("", "u_"):
                    k = f"{prefix}cpu{i}_{field}"
                    result[k] = sum(row[k] for row in windows)
        result["slots"] = sum(row["slots"] for row in windows)
        result["grants"] = sum(row["grants"] for row in windows)
        for field in ("natural_idle", "gate_idle", "blocked0", "blocked1"):
            result[field] = sum(row[field] for row in windows)
        for i, prefix in enumerate(("isp", "display")):
            result[prefix + "_due"] = sum(row[f"stream{i}.rasterLines"] for row in windows)
            result[prefix + "_delivered"] = sum(row[f"stream{i}.deliveredLines"] for row in windows)
        result.update(raw_receipt=current["signature"]["run"], attempt=current["signature"]["attempt"])
        detail = folder / name
        detail.mkdir()
        legacy.dump(detail, "windows.csv.gz", regress.union_columns(windows))
        legacy.dump(detail, "summary.csv", [result])
        legacy.dump(detail, "source.csv", [current["signature"]])
        legacy.dump(detail, "switches.csv", current["marks"])
        legacy.dump(detail, "width_witnesses.csv", current["witness"])
        legacy.dump(detail, "dynamic_response.csv", current["phase_response"])
        (detail / "raw_receipts.json").write_text(json.dumps(current["proof"], indent=2) + "\n", encoding="utf-8")
        scores.append(result)
        print(name, "independent raw 400-window audit passed", flush=True)

    pairs = []
    ignored = {"width", "gate", "matched", "active_mask", "quiet", "dense", "next_width",
               "first_release_tick", "masked_ps0", "masked_ps1", "masked_slots0", "masked_slots1"}
    for a, b in (("F40", "P40"), ("F40", "P12"), ("F40", "Zero20"),
                 ("F40", "Multi12"), ("Zero20", "Multi12")):
        lhs, rhs = measured[a], measured[b]
        pair = list(zip(lhs["rows"], rhs["rows"], strict=True))
        index = next((i for i, (x, y) in enumerate(pair) if x["width"] != y["width"]), 400)
        checked = 0
        for j, (x, y) in enumerate(pair[:index], 1):
            keys = (x.keys() & y.keys()) - ignored
            difference = [k for k in sorted(keys) if x[k] != y[k]]
            check(not difference, label, a, b, j, "same effective schedule prefix", difference)
            checked += len(keys)
        pairs.append(dict(input=label, reference=a, candidate=b, equal_windows=index, fields_checked=checked,
                          first_different_width_window=index + 1 if index < 400 else "",
                          first_measured_device_divergence=next((i for i, (x, y) in enumerate(pair, 1)
                                                                if any(x[f"device{k}_new"] != y[f"device{k}_new"]
                                                                       for k in range(4))), "")))
    legacy.dump(folder, "prefix.csv", pairs)
    return scores
