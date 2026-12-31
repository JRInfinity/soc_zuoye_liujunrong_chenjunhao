from difflib import unified_diff
import csv
from hashlib import sha256
import io
import json
from pathlib import Path

from archive_io import digest, write_json
from plan import BATCH, ROOT, C43, BINARY, BINARY_SHA, frozen

def checked_replace(text, before, after):
    assert text.count(before) == 1, before
    return text.replace(before, after)

def install(name, edits):
    old = (C43 / name).read_text()
    new = old
    for before, after in edits:
        new = checked_replace(new, before, after)
    (BATCH / name).write_text(new, newline="\n")
    return "".join(unified_diff(old.splitlines(True), new.splitlines(True),
                 f"a/{name}", f"b/{name}"))

def freeze_thresholds():
    export = C43 / "hybrid_stops.csv"
    with export.open(newline="") as source:
        grid = list(csv.reader(source))
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\n").writerows(grid)
    assert sha256(buf.getvalue().encode()).hexdigest() == "a738c93986193a47d476a4b14c42a9da8c71444b4f58ecd76cd696fb45d5aa76"
    rows = [row for row in grid[1:] if row[0] == "D5-hybrid" and int(row[2]) >= 0]
    data = json.loads((frozen("D5-hybrid") / "control_events.json").read_text())
    native = [(e["t"], e["target_cpu"], e["counts"]["20"], e["counts"]["50"])
              for e in data if e["target_cpu"] >= 0]
    assert native == [tuple(map(int, row[1:5])) for row in rows] and len(native) == 23
    count20, count50 = (sorted(row[i] for row in native) for i in (2, 3))
    rank = (len(native) + 1) // 2
    med20, med50 = count20[rank - 1], count50[rank - 1]
    assert (max(1, med20), med50 + 1) == (138, 346)
    result = [
        ("h96", 96, "registered", "", "", ""),
        ("h1024", 1024, "registered", "", "", ""),
        ("he", max(1, med20), "frozen_D5_count20_lower_median", len(native), rank, med20),
        ("hl", med50 + 1, "frozen_D5_count50_lower_median_plus_one", len(native), rank, med50),
    ]
    text = io.StringIO(newline="")
    csv.writer(text, lineterminator="\n").writerows([
        ("mode", "threshold", "rule", "n", "rank", "source_median"), *result,
    ])
    for path, content in ((BATCH / "thresholds.csv", text.getvalue()),
        (BATCH / "threshold_reference.csv", "t,cpu,count20,count50\n" +
         "".join(",".join(map(str, row)) + "\n" for row in native))):
        if path.exists():
            assert path.read_bytes() == content.encode(), path
        else:
            path.write_bytes(content.encode())
    print(text.getvalue(), end="", flush=True)

def main():
    ROOT.mkdir(exist_ok=True)
    assert digest(BINARY)[1] == BINARY_SHA
    freeze_thresholds()
    diffs = [install("system_online.py", [
        ('    parser.add_argument("--online-mode")\n',
         '    parser.add_argument("--online-mode")\n'
         '    parser.add_argument("--probe-width-us", type=int, choices=(20, 50, 100), default=50)\n'
         '    parser.add_argument("--probe-stop-targets", type=int, default=320)\n'),
        ('    info.update(probe_rows=probe.close(), online_mode=args.online_mode)\n',
         '    info.update(probe_rows=probe.close(), online_mode=args.online_mode,\n'
         '                probe_width_us=args.probe_width_us, probe_stop_targets=args.probe_stop_targets)\n'),
    ]), install("online_driver.py", [
        ("        self.operation=args.online_mode\n",
         "        self.operation=args.online_mode\n"
         "        if self.operation in ('h96', 'h1024', 'he', 'hl'):\n"
         "            self.operation='hybrid'\n"
         "        elif self.operation in ('u20', 'u100'):\n"
         "            self.operation='demand'\n"
         "        elif self.operation and self.operation.startswith('r'):\n"
         "            self.operation='rh'\n"
         "        else:\n"
         "            assert self.operation is None\n"
         "        self.fixed_width=args.probe_width_us\n"
         "        self.stop_targets=args.probe_stop_targets\n"
         "        assert self.stop_targets > 0\n"),
        (' in ("hybrid","rh") else (W,)',' in ("hybrid","rh") else (self.fixed_width,)'),
        ('count>=HYBRID_TARGETS','count>=self.stop_targets'),
        ('t+G+(100 if mode=="hybrid" else W)<=self.window','t+G+100<=self.window'),
        ('self.start_pulse(t,data,cpu)\n','self.start_pulse(t,data,cpu,self.fixed_width)\n'),
    ])]
    (BATCH / "configuration.patch").write_text("".join(diffs), newline="\n")
    (BATCH / "build_root.txt").write_text(str(ROOT) + "\n", newline="\n")

if __name__ == "__main__":
    main()
