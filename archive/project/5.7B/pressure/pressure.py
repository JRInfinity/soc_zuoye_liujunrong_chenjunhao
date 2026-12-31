"""Read-only, source/phase DRAM accounting for SOC57B; writes only pressure/.

Run from the batch root: python3 -B pressure/pressure.py [--partial] [--case NAME]
Uses no simulation or batch modules.  Every execution gets a new result folder.
"""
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
import re
import sys
import traceback
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
US = 1_000_000
MEM = ("pending", "column_max", "data_end_max", "ingress", "merged_or_forwarded",
       "rejected", "scheduled", "useful_bytes", "burst_bytes")
BANK = ("scheduled", "hit", "no_open", "different_open", "entry_to_selection",
        "entry_to_column", "entry_to_data_end", "read_q_depth_sum",
        "write_q_depth_sum", "useful_bytes")
SUM_FIELDS = tuple(dict.fromkeys((*MEM[3:], *BANK)))
SIMPLE_NATIVE = {
    "system.mem_ctrl.dram.readBursts", "system.mem_ctrl.dram.writeBursts",
    "system.mem_ctrl.dram.readRowHits", "system.mem_ctrl.dram.writeRowHits",
    "system.mem_ctrl.dram.dramBytesRead", "system.mem_ctrl.dram.dramBytesWritten",
    "system.mem_ctrl.dram.totQLat", "system.mem_ctrl.dram.totMemAccLat",
    "system.mem_ctrl.readBursts", "system.mem_ctrl.writeBursts",
    "system.mem_ctrl.servicedByWrQ", "system.mem_ctrl.mergedWrBursts",
    "system.mem_ctrl.numRdRetry", "system.mem_ctrl.numWrRetry"}
VECTOR_NATIVE = tuple("system.mem_ctrl.requestor" + rw + field + "::"
                      for rw in ("Read", "Write") for field in ("Accesses", "Bytes", "TotalLat"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def stored(path):
    if path.exists():
        return path
    zipped = path.with_suffix(path.suffix + ".gz")
    if zipped.exists():
        return zipped
    raise FileNotFoundError(path)


def raw_open(path):
    return gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb")


def text_open(path):
    return gzip.open(path, "rt", encoding="utf-8", newline="") if path.suffix == ".gz" else path.open(encoding="utf-8", newline="")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest()


def ratio(n, d):
    return str(Fraction(n, d)) if d else "NA"


def category(name):
    if re.fullmatch(r"cpu[0-3]\.data", name):
        return name.replace(".", "_")
    if re.fullmatch(r"cpu[0-3]\.inst", name):
        return name.replace(".", "_")
    return {"writebacks": "shared_writebacks", "stream0": "isp", "stream1": "display",
            "npu0": "npu0", "npu1": "npu1"}.get(name, "other")


def write_csv(path, rows, fields=None):
    rows = list(rows)
    fields = fields or list(dict.fromkeys(k for row in rows for k in row))
    assert fields, path
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def input_record(path, decoded_bytes=None, decoded_sha=None):
    return dict(path=path.relative_to(ROOT).as_posix(), stored_bytes=path.stat().st_size,
                stored_sha256=sha(path), decoded_bytes=decoded_bytes if decoded_bytes is not None else "",
                decoded_sha256=decoded_sha or "")


def parse_native(path):
    points = {}
    current = {}
    h = hashlib.sha256()
    count = 0
    with raw_open(path) as f:
        for line in f:
            count += len(line)
            h.update(line)
            if line.startswith(b"---------- Begin"):
                current = {}
            elif line.startswith(b"---------- End"):
                if "simTicks" in current:
                    points[current["simTicks"]] = current
            elif line.startswith((b"simTicks ", b"system.mem_ctrl.")):
                fields = line.split(None, 2)
                if len(fields) < 2 or not fields[1].isdigit():
                    continue
                key = fields[0].decode("ascii")
                if key == "simTicks" or key in SIMPLE_NATIVE or key.startswith(VECTOR_NATIVE):
                    current[key] = int(fields[1])
    return points, input_record(path, count, h.hexdigest())


def unpack(raw, names):
    data = raw["memory"][4:]
    assert len(data) == len(names) * 2 * len(MEM)
    sources = {}
    for i, name in enumerate(names):
        for d in (0, 1):
            off = (2 * i + d) * len(MEM)
            sources[name, d] = dict(zip(MEM, data[off:off + len(MEM)], strict=True))
    banks = {}
    for row in raw["banks"]:
        assert len(row) == 14
        key = (names[row[0]], *row[1:4])
        assert key not in banks
        banks[key] = dict(zip(BANK, row[4:], strict=True))
    return dict(tick=int(raw["tick"]), sources=sources, banks=banks, raw=raw)


def add_to(acc, vals, pending_start, pending_end, col_tail, data_tail):
    acc["windows"] += 1
    for k in SUM_FIELDS:
        acc[k] += vals.get(k, 0)
    acc["pending_start_sum"] += pending_start
    acc["pending_end_sum"] += pending_end
    acc["pending_delta_sum"] += pending_end - pending_start
    acc["peak_pending_boundary"] = max(acc["peak_pending_boundary"], pending_start, pending_end)
    acc["column_tail_windows"] += int(col_tail > 0)
    acc["data_tail_windows"] += int(data_tail > 0)
    acc["max_column_tail_ps"] = max(acc["max_column_tail_ps"], col_tail)
    acc["max_data_tail_ps"] = max(acc["max_data_tail_ps"], data_tail)


def native_delta(now, prev, key):
    value = now.get(key, 0) - prev.get(key, 0)
    assert value >= 0, (key, value)
    return value


def one_case(case, windows, derived):
    audit = read_json(derived / "audit.json")
    run = ROOT / audit["path"]
    assert run.is_relative_to(ROOT / "runs")
    schema_path = run / "probe_schema.json"
    meta_path = run / "run.json"
    schema = read_json(schema_path)
    meta = read_json(meta_path)
    names = schema["requestors"]
    assert schema["bank"] == list(("requestor", "direction", "rank", "bank", "scheduled", "hit", "no_open", "different_open", "entry_to_selection", "entry_to_column", "entry_to_data_end", "read_q_depth_sum", "write_q_depth_sum", "useful_bytes"))
    assert meta["cause"] == "simulate() limit reached"
    windows = sorted(windows, key=lambda r: int(r["slice"]))
    assert len(windows) == 400 and [int(r["slice"]) for r in windows] == list(range(1, 401))
    assert int(windows[0]["begin_tick"]) == meta["roi_start"]
    assert int(windows[-1]["end_tick"]) == meta["roi_end"]
    src_path = derived / "dram_sources_100us.csv.gz"
    src = {}
    with text_open(src_path) as f:
        for row in csv.DictReader(f):
            j = int(row["slice"])
            key = (j, row["requestor"], int(row["direction"]))
            assert key not in src and row["case"] == case
            src[key] = {k: int(v) for k, v in row.items() if k not in ("case", "slice", "requestor", "direction")}
    native, stats_record = parse_native(stored(run / "stats.txt"))
    assert set(range(100 * US, 40001 * US, 100 * US)) <= set(native)
    probe_path = stored(run / "probe.jsonl")
    accum = defaultdict(Counter)
    phase_windows = defaultdict(list)
    window_rows = []
    checked = Counter()
    h = hashlib.sha256()
    decoded_bytes = 0
    prev = None
    native_prev = {}
    with raw_open(probe_path) as f:
        for line in f:
            h.update(line)
            decoded_bytes += len(line)
            raw = json.loads(line)
            if "banks" not in raw:
                continue
            now = unpack(raw, names)
            if prev is None:
                assert now["tick"] == meta["roi_start"]
                prev = now
                continue
            j = (now["tick"] - meta["roi_start"]) // (100 * US)
            assert now["tick"] - prev["tick"] == 100 * US and 1 <= j <= 400
            w = windows[j - 1]
            assert (int(w["begin_tick"]), int(w["end_tick"])) == (prev["tick"], now["tick"])
            phase = w["cpu0_state"]
            assert phase in ("steady", "compute", "stream", "mixed")
            phase_windows[phase].append(w)
            native_now = native[j * 100 * US]
            bank_sums = defaultdict(Counter)
            for key, current in now["banks"].items():
                old = prev["banks"].get(key, {})
                values = {k: current[k] - old.get(k, 0) for k in BANK}
                assert min(values.values()) >= 0
                assert values["scheduled"] == values["hit"] + values["no_open"] + values["different_open"]
                assert values["entry_to_selection"] <= values["entry_to_column"] <= values["entry_to_data_end"]
                bank_sums[key[:2]].update(values)
            by_direction = defaultdict(Counter)
            for (name, direction), current in now["sources"].items():
                old = prev["sources"][name, direction]
                vals = {k: current[k] - old[k] for k in MEM[3:]}
                assert min(vals.values()) >= 0
                pending_delta = current["pending"] - old["pending"]
                assert vals["ingress"] - vals["merged_or_forwarded"] - vals["scheduled"] == pending_delta
                # Direct comparison to every existing exported row, including zero rows.
                export = dict(pending_start=old["pending"], pending_end=current["pending"],
                              column_at_end=current["column_max"], data_end=current["data_end_max"], **vals)
                assert export == src[j, name, direction], (case, j, name, direction, export, src[j, name, direction])
                checked["source_rows"] += 1
                bvals = bank_sums[name, direction]
                assert vals["scheduled"] == bvals["scheduled"]
                assert vals["useful_bytes"] == bvals["useful_bytes"]
                vals.update({k: bvals[k] for k in BANK if k not in vals})
                stem = "Write" if direction else "Read"
                for tail, field in (("Accesses", "ingress"), ("Bytes", "useful_bytes"), ("TotalLat", "entry_to_data_end")):
                    key = f"system.mem_ctrl.requestor{stem}{tail}::{name}"
                    assert vals[field] == native_delta(native_now, native_prev, key), (case, j, key, vals[field])
                    checked["native_comparisons"] += 1
                for group in (phase, "full"):
                    add_to(accum[group, name, direction], vals, old["pending"], current["pending"],
                           max(0, current["column_max"] - now["tick"]),
                           max(0, current["data_end_max"] - now["tick"]))
                by_direction[direction].update(vals)
            for direction, adjective, noun, forward, retry in (
                    (0, "read", "Read", "servicedByWrQ", "Rd"),
                    (1, "write", "Written", "mergedWrBursts", "Wr")):
                group = by_direction[direction]
                checks = {
                    "system.mem_ctrl.dram." + adjective + "Bursts": group["scheduled"],
                    "system.mem_ctrl.dram." + adjective + "RowHits": group["hit"],
                    "system.mem_ctrl.dram.dramBytes" + noun: group["burst_bytes"],
                    "system.mem_ctrl." + adjective + "Bursts": group["ingress"],
                    "system.mem_ctrl." + forward: group["merged_or_forwarded"],
                    "system.mem_ctrl.num" + retry + "Retry": group["rejected"]}
                if direction == 0:
                    checks["system.mem_ctrl.dram.totQLat"] = group["entry_to_column"]
                    checks["system.mem_ctrl.dram.totMemAccLat"] = group["entry_to_data_end"]
                for key, expected in checks.items():
                    assert native_delta(native_now, native_prev, key) == expected, (case, j, key, expected)
                    checked["native_comparisons"] += 1
            for direction in (0, 1):
                assert sum(q["pending"] for (name, d), q in now["sources"].items() if d == direction) == raw["memory"][direction + 1]
            row = dict(case=case, program=w["program"], layout=w["layout"], role=w["role"],
                       slice=j, phase=phase, begin_tick=prev["tick"], end_tick=now["tick"],
                       cpu0_inst=w["cpu0_inst"], cpu0_loads=w["work_loads"], cpu0_stores=w["work_stores"],
                       read_pending_start=prev["raw"]["memory"][1], read_pending_end=raw["memory"][1],
                       write_pending_start=prev["raw"]["memory"][2], write_pending_end=raw["memory"][2])
            for direction, label in ((0, "rd"), (1, "wr")):
                row.update({label + "_" + key: by_direction[direction][key]
                            for key in ("ingress", "scheduled", "merged_or_forwarded", "rejected", "burst_bytes", "hit", "no_open", "different_open", "entry_to_selection", "entry_to_column", "entry_to_data_end", "read_q_depth_sum", "write_q_depth_sum")})
            for name, label in (("cpu0.data", "cpu0_data"), ("cpu1.data", "cpu1_data"),
                                ("cpu2.data", "cpu2_data"), ("cpu3.data", "cpu3_data"),
                                ("writebacks", "shared_wb"), ("npu0", "npu0"), ("npu1", "npu1")):
                for direction, rw in ((0, "rd"), (1, "wr")):
                    row[label + "_" + rw + "_scheduled"] = bank_sums[name, direction]["scheduled"]
            window_rows.append(row)
            checked["segments"] += 1
            prev = now
            native_prev = native_now
    assert checked["segments"] == 400
    assert len(src) == checked["source_rows"]
    source_rows = []
    compact = []
    all_phases = {**phase_windows, "full": windows}
    first = windows[0]
    for (phase, name, direction), acc in sorted(accum.items()):
        n = len(all_phases[phase])
        assert acc["windows"] == n
        if phase != "full":
            check_phase = phase
        assert acc["ingress"] - acc["merged_or_forwarded"] - acc["scheduled"] == acc["pending_delta_sum"]
        row = dict(case=case, program=first["program"], layout=first["layout"], role=first["role"],
                   phase=phase, windows=n, duration_us=100*n, requestor=name, category=category(name),
                   direction="W" if direction else "R", **{k: acc[k] for k in SUM_FIELDS},
                   **{k: acc[k] for k in ("pending_start_sum", "pending_end_sum", "pending_delta_sum", "peak_pending_boundary", "column_tail_windows", "data_tail_windows", "max_column_tail_ps", "max_data_tail_ps")},
                   wait_den_scheduled=acc["scheduled"],
                   select_wait_mean_ps=ratio(acc["entry_to_selection"], acc["scheduled"]),
                   command_wait_mean_ps=ratio(acc["entry_to_column"], acc["scheduled"]),
                   data_end_latency_mean_ps=ratio(acc["entry_to_data_end"], acc["scheduled"]),
                   hit_fraction=ratio(acc["hit"], acc["scheduled"]),
                   conflict_fraction=ratio(acc["different_open"], acc["scheduled"]),
                   selected_read_q_mean=ratio(acc["read_q_depth_sum"], acc["scheduled"]),
                   selected_write_q_mean=ratio(acc["write_q_depth_sum"], acc["scheduled"]),
                   boundary_pending_end_mean=ratio(acc["pending_end_sum"], n),
                   scheduled_per_us=ratio(acc["scheduled"], 100*n))
        source_rows.append(row)
    for phase, ws in sorted(all_phases.items()):
        phase_rows = [r for r in window_rows if phase == "full" or r["phase"] == phase]
        totals = Counter()
        for row in phase_rows:
            totals.update({k: int(v) for k, v in row.items() if k not in ("case", "program", "layout", "role", "slice", "phase", "begin_tick", "end_tick")})
        compact.append(dict(case=case, program=first["program"], layout=first["layout"], role=first["role"],
            phase=phase, windows=len(ws), duration_us=len(ws)*100,
            cpu0_inst=totals["cpu0_inst"], cpu0_loads=totals["cpu0_loads"], cpu0_stores=totals["cpu0_stores"],
            cpu0_l1d_targets=sum(int(q["cpu0_targets"]) for q in ws),
            cpu0_l1d_wait_ps=sum(int(q["cpu0_target_ticks"]) for q in ws),
            cpu0_strict_early_targets=sum(int(q["cpu0_cross_targets"]) for q in ws),
            cpu0_strict_early_wait_ps=sum(int(q["cpu0_cross_ticks"]) for q in ws),
            low_slices=sum(int(q["mask"], 16) != 0 for q in ws),
            cpu0_data_reads=totals["cpu0_data_rd_scheduled"],
            cpu0_data_reads_per_us=ratio(totals["cpu0_data_rd_scheduled"], len(ws)*100),
            shared_writeback_bursts=totals["shared_wb_wr_scheduled"],
            **{k: totals[k] for k in ("rd_scheduled", "wr_scheduled", "rd_burst_bytes", "wr_burst_bytes", "rd_ingress", "wr_ingress", "rd_merged_or_forwarded", "wr_merged_or_forwarded", "rd_hit", "wr_hit", "rd_no_open", "wr_no_open", "rd_different_open", "wr_different_open", "rd_entry_to_selection", "wr_entry_to_selection", "rd_entry_to_column", "wr_entry_to_column")},
            rd_command_wait_mean_ps=ratio(totals["rd_entry_to_column"], totals["rd_scheduled"]),
            wr_command_wait_mean_ps=ratio(totals["wr_entry_to_column"], totals["wr_scheduled"]),
            npu0_scheduled=totals["npu0_rd_scheduled"]+totals["npu0_wr_scheduled"],
            npu1_scheduled=totals["npu1_rd_scheduled"]+totals["npu1_wr_scheduled"],
            peak_read_pending_boundary=max(max(int(q["read_pending_start"]), int(q["read_pending_end"])) for q in phase_rows),
            peak_write_pending_boundary=max(max(int(q["write_pending_start"]), int(q["write_pending_end"])) for q in phase_rows)))
    inputs = [input_record(src_path), input_record(schema_path), input_record(meta_path), stats_record,
              input_record(probe_path, decoded_bytes, h.hexdigest()), input_record(derived / "audit.json")]
    mapping = [dict(case=case, id=i, requestor=name, category=category(name)) for i, name in enumerate(names)]
    receipt = dict(case=case, run=run.relative_to(ROOT).as_posix(), derived=derived.relative_to(ROOT).as_posix(),
                   segments=checked["segments"], source_rows=checked["source_rows"],
                   native_comparisons=checked["native_comparisons"], phases="|".join(sorted(phase_windows)),
                   source_export_matches=1, native_matches=1, nonnegative=1, queue_balance=1,
                   stats_decoded_bytes=stats_record["decoded_bytes"], stats_decoded_sha256=stats_record["decoded_sha256"],
                   failures=0)
    return dict(source_rows=source_rows, compact=compact, window_rows=window_rows,
                inputs=inputs, mapping=mapping, receipt=receipt)


def source_docs(dest):
    blocks = [("upstream/model/mem/mem_ctrl.cc", 825, 910),
              ("upstream/model/mem/mem_ctrl.cc", 938, 958),
              ("upstream/model/mem/dram_interface.cc", 365, 435)]
    text = ["# 只读源码口径摘录\n\n以下行号取自本批封存源码；完整文件留在upstream。\n"]
    records = []
    for name, lo, hi in blocks:
        p = ROOT / name
        lines = p.read_text(encoding="utf-8").splitlines()
        text += [f"\n## {name}:{lo}\n\n```cpp\n", "\n".join(f"{i}: {lines[i-1]}" for i in range(lo, hi+1)), "\n```\n"]
        records.append(input_record(p))
    (dest / "source_definitions.md").write_text("".join(text), encoding="utf-8")
    return records


def normalized_fingerprints(dest):
    rows = []
    for p in sorted(dest.glob("*.csv")):
        with p.open(encoding="utf-8", newline="") as f:
            data = list(csv.reader(f))
        buffer = io.StringIO(newline="")
        csv.writer(buffer, lineterminator="\n").writerows(data)
        rows.append(dict(file=p.name, rows=len(data)-1, cols=len(data[0]),
                         sha256=hashlib.sha256(buffer.getvalue().encode("utf-8")).hexdigest()))
    write_csv(dest / "csv_fingerprints.csv", rows)


def definitions(dest):
    records = [
        ("scheduled", "bursts", "actual scheduled bursts", "none", "mem_ctrl.cc:833;dram_interface.cc:434", "Recorded at scheduler selection; commands and data can finish after the snapshot."),
        ("ingress", "bursts", "accepted controller burst entries", "none", "mem_ctrl.cc:217,327", "Distinct from scheduled; merged writes and forwarded reads do not require a DRAM burst."),
        ("useful_bytes", "bytes", "scheduled packet payload", "none", "mem_ctrl.cc:845,951,953", "Equals native requestorReadBytes or requestorWriteBytes; not entry bytes."),
        ("burst_bytes", "bytes", "full scheduled DRAM burst bytes", "none", "mem_ctrl.cc:846;dram_interface.cc:434", "Equals native dramBytesRead or dramBytesWritten; may differ from payload."),
        ("entry_to_selection", "ps", "sum(selection tick-entry tick)", "scheduled", "mem_ctrl.cc:855", "Queue wait until this scheduling choice, summed over bursts selected in the window."),
        ("entry_to_column", "ps", "sum(reserved column tick-entry tick)", "scheduled", "mem_ctrl.cc:856", "Includes time reserved after selection; read total matches native DRAM totQLat."),
        ("entry_to_data_end", "ps", "sum(reserved data-end tick-entry tick)", "scheduled", "mem_ctrl.cc:857,948,954", "Not an observed CPU completion or DMA response; native requestor total latency uses the same reservation."),
        ("read_q_depth_sum|write_q_depth_sum", "bursts", "sum(global queue depth at source burst selection)", "scheduled", "mem_ctrl.cc:858,859", "Event-sampled global depth; not time-weighted occupancy and not a source-only queue."),
        ("pending", "bursts", "queued but not yet scheduled", "snapshot count", "mem_ctrl.cc:873-891", "Exact boundary state; sum of deltas is used for disjoint phase windows."),
        ("column_tail|data_tail", "ps", "max(0,latest reserved tail-boundary tick)", "none", "mem_ctrl.cc:847,848,890", "A tail can be inherited from an earlier window or phase; not proof of a newly issued request."),
        ("hit|no_open|different_open", "bursts", "row state before current access changes bank", "scheduled", "dram_interface.cc:370-374", "Different-open is a true different-row state, not every row miss."),
        ("merged_or_forwarded", "bursts", "read forwarded by write queue or merged write burst", "none", "native servicedByWrQ or mergedWrBursts", "Direction retained; these two mechanisms must not be added to DRAM scheduled bursts."),
        ("shared_writebacks", "source category", "requestor named writebacks", "none", "probe_schema.json requestor enumeration", "Shared cache writeback traffic remains public; it is never split among CPU0..3."),
        ("cpu0_state", "phase label", "actual marker interval from windows.csv.gz", "windows", "derive57.py:clocks57,phase", "mixed windows retain boundary transitions and are scored separately; steady is not compute."),
        ("strict_early_targets", "targets", "target.recvTime strictly before left boundary", "L1D targets", "upstream/model/mem/cache/cache.cc", "Does not include targets arriving exactly on the boundary; L1D targets differ from DRAM data-read bursts."),
    ]
    write_csv(dest / "counter_definitions.csv", [dict(zip(("field", "unit", "numerator", "denominator", "source", "meaning"), r)) for r in records])


def short_table(rows):
    for r in rows:
        yield dict(case=r["case"], phase=r["phase"], windows=r["windows"],
                   rd_bursts=r["rd_scheduled"], wr_bursts=r["wr_scheduled"],
                   cpu0_data_reads=r["cpu0_data_reads"], shared_wb=r["shared_writeback_bursts"],
                   npu_bursts=r["npu0_scheduled"]+r["npu1_scheduled"],
                   rd_cmd_mean_ns=format(float(Fraction(r["rd_command_wait_mean_ps"])) / 1000, ".17g") if r["rd_command_wait_mean_ps"] != "NA" else "NA",
                   wr_cmd_mean_ns=format(float(Fraction(r["wr_command_wait_mean_ps"])) / 1000, ".17g") if r["wr_command_wait_mean_ps"] != "NA" else "NA",
                   peak_rd_q=r["peak_read_pending_boundary"], peak_wr_q=r["peak_write_pending_boundary"],
                   low_slices=r["low_slices"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--limit", type=int)
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--output", help="New output subdirectory beneath pressure/; must not already exist")
    args = parser.parse_args()
    dest = (HERE / args.output).resolve() if args.output else HERE / ("results-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6])
    if not dest.is_relative_to(HERE) or dest == HERE:
        parser.error("--output must name a new subdirectory beneath pressure/")
    dest.mkdir(parents=True, exist_ok=False)
    cache_dir = HERE / "cache"
    cache_dir.mkdir(exist_ok=True)
    window_file = ROOT / "windows.csv.gz"
    if not window_file.exists() and args.partial:
        window_file = ROOT / "prelim/windows.csv.gz"
    if not window_file.exists():
        raise FileNotFoundError("windows.csv.gz missing; use --partial for prelim/windows.csv.gz")
    windows = defaultdict(list)
    before = window_file.stat()
    with raw_open(window_file) as f:
        window_content = f.read()
    with io.StringIO(window_content.decode("utf-8"), newline="") as f:
        for row in csv.DictReader(f):
            windows[row["case"]].append(row)
    after = window_file.stat()
    assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns), "Window table changed while being read; repeat with a new output name"
    expected = []
    case_file = ROOT / "cases.csv"
    if case_file.exists():
        with case_file.open(encoding="utf-8", newline="") as f:
            expected = [r["case"] for r in csv.DictReader(f)]
    names = args.case or expected or sorted(windows)
    if args.limit:
        names = names[:args.limit]
    all_sources, all_compact, all_windows, receipts, inputs, mappings, failures = ([] for _ in range(7))
    inputs.append(input_record(window_file, len(window_content), hashlib.sha256(window_content).hexdigest()))
    inputs.append(input_record(Path(__file__)))
    if case_file.exists():
        inputs.append(input_record(case_file))
    inputs.extend(source_docs(dest))
    for case in names:
        candidates = sorted((ROOT / "analysis" / case).glob("attempt-*/dram_sources_100us.csv.gz"))
        if case not in windows or not candidates:
            failures.append(dict(case=case, status="pending" if args.partial else "missing", reason="window rows or audited dram_sources unavailable"))
            continue
        derived = candidates[-1].parent
        try:
            audit = read_json(derived / "audit.json")
            run = ROOT / audit["path"]
            paths = [derived / "audit.json", candidates[-1], run / "probe_schema.json", run / "run.json", stored(run / "probe.jsonl"), stored(run / "stats.txt")]
            key_data = dict(windows=windows[case], inputs=[(p.relative_to(ROOT).as_posix(), p.stat().st_size, p.stat().st_mtime_ns) for p in paths], script=sha(Path(__file__)))
            cache_key = hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()
            cached = cache_dir / (case + ".json")
            data = read_json(cached) if cached.exists() and not args.no_cache else {}
            hit = data.get("key") == cache_key
            if hit:
                result = data["result"]
            else:
                result = one_case(case, windows[case], derived)
                cached.write_text(json.dumps(dict(key=cache_key, result=result), separators=(",", ":")), encoding="utf-8")
            all_sources.extend(result["source_rows"])
            all_compact.extend(result["compact"])
            all_windows.extend(result["window_rows"])
            receipts.append(dict(**result["receipt"], cache_hit=int(hit)))
            inputs.extend(result["inputs"])
            mappings.extend(result["mapping"])
            print(f"pressure {case}: 400 segments checked ({'cache' if hit else 'raw'})", flush=True)
        except Exception as exc:
            failures.append(dict(case=case, status="error", reason=f"{type(exc).__name__}: {exc}"))
            with (dest / "exceptions.log").open("a", encoding="utf-8") as f:
                f.write(case + "\n" + traceback.format_exc() + "\n")
            print(f"pressure {case}: ERROR {type(exc).__name__}: {exc}", flush=True)
    write_csv(dest / "source_pressure.csv", all_sources, list(all_sources[0]) if all_sources else ["case"])
    write_csv(dest / "compact.csv", all_compact, list(all_compact[0]) if all_compact else ["case"])
    write_csv(dest / "compact_short.csv", short_table(all_compact), ["case", "phase", "windows", "rd_bursts", "wr_bursts", "cpu0_data_reads", "shared_wb", "npu_bursts", "rd_cmd_mean_ns", "wr_cmd_mean_ns", "peak_rd_q", "peak_wr_q", "low_slices"])
    write_csv(dest / "native_checks.csv", receipts, list(receipts[0]) if receipts else ["case"])
    write_csv(dest / "requestors.csv", mappings, ["case", "id", "requestor", "category"])
    write_csv(dest / "inputs.csv", inputs)
    write_csv(dest / "failures.csv", failures, ["case", "status", "reason"])
    with gzip.open(dest / "window_pressure.csv.gz", "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(all_windows[0]) if all_windows else ["case"], lineterminator="\n")
        w.writeheader()
        w.writerows(all_windows)
    checked_cases = {r["case"] for r in receipts}
    saved_windows = [row for case in names if case in checked_cases for row in windows[case]]
    snapshot = io.StringIO(newline="")
    writer = csv.DictWriter(snapshot, fieldnames=list(saved_windows[0]) if saved_windows else ["case"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(saved_windows)
    snapshot_bytes = snapshot.getvalue().encode("utf-8")
    with gzip.open(dest / "phase_windows.csv.gz", "wb") as f:
        f.write(snapshot_bytes)
    summary = dict(started_by="pressure.py", completed=datetime.now(timezone.utc).isoformat(),
                   partial=args.partial, windows_source=window_file.relative_to(ROOT).as_posix(),
                   cases_requested=len(names), cases_checked=len(receipts),
                   errors=sum(f["status"] == "error" for f in failures), pending=sum(f["status"] == "pending" for f in failures),
                   total_segments=sum(r["segments"] for r in receipts), output=dest.relative_to(ROOT).as_posix(),
                   phase_window_snapshot="phase_windows.csv.gz", phase_window_rows=len(saved_windows),
                   phase_window_decoded_sha256=hashlib.sha256(snapshot_bytes).hexdigest(),
                   cache_validation="source file size and mtime plus exact case window strings and script SHA; --no-cache forces raw reread")
    (dest / "status.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    definitions(dest)
    normalized_fingerprints(dest)
    (HERE / "latest.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    return int(summary["errors"] > 0 or (not args.partial and len(receipts) != len(names)))


if __name__ == "__main__":
    sys.exit(main())
