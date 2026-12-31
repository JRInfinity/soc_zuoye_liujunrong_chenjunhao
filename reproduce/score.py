"""Extract and score fresh gem5 probe data. No reference results are imported."""
import csv
import json
from collections import Counter
from itertools import groupby

ROLES = ("U", "F40", "P40", "P12", "Zero20", "Multi12")
EPOCH = 30_000_000_000  # ps
STEP = 100_000_000
N = 400
COLUMNS = ("i0", "i1", "i2", "i3", "low", "run", "by_cpu", "g0", "g1",
           "n0", "n1", "tiles", "isp", "display", "pass20", "pass40", "pass80",
           "pass_unlimited")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def write_csv(file, rows):
    if not rows:
        raise ValueError(f"No data for {file}")
    temp = file.with_suffix(".csv.part")
    with temp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(file)


def read_csv(file):
    with file.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def witness_counts(folder, widths):
    """First observed DMA effect after each actual CPU2 phase transition."""
    with (folder / "cpu2_phase.tsv").open() as stream:
        phases = list(csv.DictReader(stream, delimiter="\t"))
    events = {}
    with (folder / "width_witness.jsonl").open() as stream:
        for row in stream:
            t, before, after, left, right = json.loads(row)
            k = t // 100
            require(0 < k < N and k * 100 == t and k not in events, "witness timestamp")
            require((before, after) == (widths[k-1], widths[k]), "witness width")
            who = ((right[0] - EPOCH - 1) // 20_000_000) % 2
            index = (14 if after > before else 18) + who
            require(left[4] == right[0] and right[index] == left[index] + 1, "witness counter")
            events[k] = right[0]
    require(len(phases) > 1 and phases[0]["state"] == "compute", "CPU2 markers")
    counts = {}
    for i in range(1, len(phases)):
        start = int(phases[i]["actual_tick"])
        end = int(phases[i+1]["actual_tick"]) if i+1 < len(phases) else EPOCH + N * STEP
        state = phases[i]["state"]
        require(EPOCH < start < end <= EPOCH + N * STEP, "phase timing")
        rec = counts.setdefault(state, dict(n=0, observed=0))
        rec["n"] += 1
        start_idx = (start - EPOCH + STEP - 1) // STEP
        target = state == "chase"
        if (widths[start_idx-1] == 12) == target:
            continue
        for k in range(start_idx, N):
            if EPOCH + k * STEP >= end:
                break
            if (widths[k] == 12) == target:
                if k in events and start <= events[k] < end:
                    rec["observed"] += 1
                break
    return counts


def extract(folder, case):
    """Read 401 cumulative snapshots and retain just the counters needed for scoring."""
    meta = json.loads((folder / "run.json").read_bytes())
    schema = json.loads((folder / "probe_schema.json").read_bytes())
    require((meta["roi_start"], meta["roi_end"], meta["probe_rows"]) ==
            (EPOCH, EPOCH + STEP * N, N+1), f"{case}: incomplete ROI")
    role = case.rsplit("-", 1)[1]
    require(meta["mode"] == ("cpu-only" if role == "U" else "performance"), "run mode")
    require(meta["cpu_count"] == 4 and meta["npu_count"] == 2, "device counts")
    def value(record, kind, i, field):
        return int(record[kind][i][schema[kind].index(field)])

    windows = []
    widths = []
    prev = first = None
    with (folder / "probe.jsonl").open() as stream:
        for k, line in enumerate(stream):
            cur = json.loads(line)
            require(cur["tick"] == EPOCH + k * STEP, f"{case}: invalid boundary {k}")
            if k < N and role == "Multi12":
                widths.append(int(cur["activity_width"]))
            if prev is None:
                first = cur
            else:
                delta = [[a[j] - b[j] for j in (0, 1)]
                         for a, b in zip(cur["cpu"], prev["cpu"], strict=True)]
                require(len(delta) == 4 and all(x >= 0 and y == 100000 for x, y in delta),
                        f"{case}: invalid CPU window {k}")
                windows.append([v[0] for v in delta])
            prev = cur
    require(len(windows) == N, f"{case}: invalid probe count")
    def diff(kind, i, field):
        n = value(prev, kind, i, field) - value(first, kind, i, field)
        require(n >= 0, f"{case}: counter reset")
        return n
    tiles = [diff("npu", i, "complete_lifetime") for i in range(2)]
    grants = [diff("npu", i, "new") for i in range(2)]
    if role == "U":
        require(sum(tiles + grants) == 0, f"{case}: U issued DMA")
    else:
        hz = int(case.split("-")[-2])
        require(sum(tiles) > 0 and all(diff("stream", i, "raster") == hz*1080*40//1000
                                      for i in range(2)), f"{case}: incomplete devices")
    if role == "Multi12":
        require(widths[:5] == [0]*5 and set(widths) <= {0, 4, 12, 20}, "invalid control")
    markers = witness_counts(folder, widths) if role == "Multi12" and "-XT" in case else {}
    return dict(case=case, windows=windows, tiles=tiles, grants=grants,
                isp=diff("stream", 0, "overflow"), display=diff("stream", 1, "underflow"),
                widths=widths, markers=markers, mapping=json.loads((folder / "mapping.json").read_bytes()))


def grade(data, baseline):
    case = data["case"]
    require(baseline["case"] == case.rsplit("-", 1)[0] + "-U", f"{case}: wrong baseline")
    require(data["mapping"] == baseline["mapping"], f"{case}: unmatched address map")
    windows, base = data["windows"], baseline["windows"]
    require(len(windows) == len(base) == N, f"{case}: missing windows")
    # Exactly 100,000 cycles per core per window, checked at extraction.
    masks = []
    for current, paired in zip(windows, base):
        require(len(current) == len(paired) == 4 and min(paired) > 0, "invalid denominator")
        masks.append(sum(1 << i for i in range(4) if 10*current[i] < 9*paired[i]))
    lo = sum(bool(x) for x in masks)
    streak = max((sum(1 for _ in run) for bad, run in groupby(masks, bool) if bad), default=0)
    per_core = "|".join(str(sum(bool(m & (1 << i)) for m in masks)) for i in range(4))
    inst, ref = (list(map(sum, zip(*rows))) for rows in (windows, base))
    ok = all(10*x >= 9*y for x, y in zip(inst, ref)) and not (data["isp"] or data["display"])
    row = dict(case=case, **{f"i{i}": n for i, n in enumerate(inst)}, low=lo, run=streak,
               by_cpu=per_core, g0=data["grants"][0], g1=data["grants"][1],
               n0=data["tiles"][0], n1=data["tiles"][1], tiles=sum(data["tiles"]),
               isp=data["isp"], display=data["display"])
    for cap in (20, 40, 80, "unlimited"):
        field = "pass_unlimited" if cap == "unlimited" else f"pass{cap}"
        row[field] = "" if case.endswith("-U") else int(ok and (cap == "unlimited" or lo <= cap))
    return row, masks


def summarize(records, out):
    by_case = {r["case"]: r for r in records}
    require(len(by_case) == len(records), "duplicate case")
    groups = sorted({k.rsplit("-", 1)[0] for k in by_case})
    rows, windows, latency, widths = [], [], [], []
    for group in groups:
        u = by_case[group+"-U"]
        for role in ROLES:
            r = by_case[group+"-"+role]
            row, masks = grade(r, u)
            rows.append(row)
            for k, values in enumerate(r["windows"]):
                windows.append(dict(case=r["case"], window=k+1, low_mask=masks[k],
                                    **{f"i{i}": count for i, count in enumerate(values)}))
            if r["widths"]:
                counts = Counter(r["widths"])
                widths.append(dict(case=r["case"], **{f"width{w}": counts[w] for w in (0,4,12,20)}))
            for direction, stats in r["markers"].items():
                latency.append(dict(case=r["case"], direction=direction, **stats))
    write_csv(out/"summary.csv", rows)
    write_csv(out/"windows.csv", windows)
    write_csv(out/"widths.csv", widths)
    if latency:
        write_csv(out/"latency.csv", latency)
    passed = {role: {r["case"].rsplit("-", 1)[0] for r in rows
                     if r["case"].endswith("-"+role) and r["pass40"] == 1} for role in ROLES[1:]}
    for role, keys in passed.items():
        print(f"{role:10} {len(keys)}/{len(groups)}")
    for role in ("P12", "Zero20"):
        common = passed[role] & passed["Multi12"]
        a, b = (sum(sum(by_case[k+"-"+name]["tiles"]) for k in sorted(common))
                for name in (role, "Multi12"))
        if a:
            print(f"{role} -> Multi12: {len(common)} common; {a} -> {b} tiles ({(b-a)/a:+.2%})")
    failed = set(groups)-passed["Multi12"]
    print("Multi12 failures:", sorted(failed))
    if latency:
        print("Observed grant effects:", sum(x["observed"] for x in latency),
              "/", sum(x["n"] for x in latency))


def compare(out, reference, cases):
    """Only invoked after measurement and scoring, never to select a command."""
    spec = [("summary", ("case",), COLUMNS),
            ("widths", ("case",), ("width0", "width4", "width12", "width20")),
            ("latency", ("case", "direction"), ("n", "observed"))]
    errors = []
    for name, keys, fields in spec:
        def select(r):
            return r["case"] in cases and (name != "widths" or r["case"].endswith("-Multi12"))
        def load(folder):
            path = folder/(name+".csv")
            entries = [x for x in read_csv(path) if select(x)] if path.is_file() else []
            result = {tuple(r[k] for k in keys):r for r in entries}
            require(len(result) == len(entries), f"duplicate rows: {path}")
            return result
        actual, expected = load(out), load(reference)
        if name == "summary":
            require(set(expected) == {(c,) for c in cases}, "incomplete reference")
        for key in sorted(set(actual) | set(expected)):
            for f in fields:
                a, b = actual.get(key, {}).get(f), expected.get(key, {}).get(f)
                if a != b:
                    errors.append(dict(table=name, key="/".join(key), field=f, new=a, published=b))
    if errors:
        write_csv(out/"differences.csv", errors)
        raise ValueError(f"{len(errors)} differences; see {out/'differences.csv'}")
    print(f"PASS: {len(cases)} fresh runs agree with the published metrics.")
