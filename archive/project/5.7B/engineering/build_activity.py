"""Read A sources and generate the isolated 5.7B system copy and review diff."""
import csv
import difflib
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
A = ROOT.parent / "5.7A"


def lf(path):
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


text = lf(A / "system_direction.py")
replacements = (
    ("from direction_driver import DirectionDriver", "from activity_driver import ActivityDriver"),
    ('parser.add_argument("--direction-mode", choices=("p40","ps40","rr40","once40","replay40"))',
     'parser.add_argument("--direction-mode", required=True, choices=("p840","p1240","relax40","boost40","joint40"))'),
    ("probe = DirectionDriver(m5, simulate_for, system, cpus, npus, streams, budget, args, out)",
     "probe = ActivityDriver(m5, simulate_for, system, cpus, npus, streams, budget, args, out)"),
    ("    info.update(online_mode=args.direction_mode, block_us=args.block_us, probe_rows=probe.close())",
     "    info.update(online_mode=args.direction_mode, block_us=args.block_us, probe_rows=probe.close(),\n"
     "                block_us_is_template_only=True, gate_width_source=\"activity_control.Observer.width\",\n"
     "                gate_widths_us=[0, 4, 8, 12], gate_cell_us=20, gate_boundaries_us=[4, 8, 12, 20],\n"
     "                gate_control_sample_us=100, gate_initial_open_us=500, gate_borrow=False,\n"
     "                gate_fixed_period_cycles=40, gate_interval=\"(begin,end]; post-event setter\")"),
)
for old, new in replacements:
    assert text.count(old) == 1, old
    text = text.replace(old, new)
(HERE / "system_activity.py").write_text(text, encoding="utf-8", newline="\n")

parts = []
for oldname, newname in (("system_direction.py", "system_activity.py"),
                         ("direction_driver.py", "activity_driver.py")):
    parts.extend(difflib.unified_diff(
        lf(A / oldname).splitlines(keepends=True),
        lf(HERE / newname).splitlines(keepends=True),
        fromfile="5.7A/" + oldname, tofile="5.7B/" + newname, n=3))
(HERE / "activity_changes.diff").write_text("".join(parts), encoding="utf-8", newline="\n")

with (HERE / "file_receipts.csv").open("w", encoding="utf-8", newline="") as out:
    w = csv.writer(out, lineterminator="\n")
    w.writerow(("scope", "path", "raw_bytes", "raw_sha256", "lf_bytes", "lf_sha256"))
    for scope, path in (("source", A / "system_direction.py"),
                        ("source", A / "direction_driver.py"),
                        ("generated", HERE / "system_activity.py"),
                        ("generated", HERE / "activity_driver.py"),
                        ("generated", HERE / "activity_changes.diff")):
        raw = path.read_bytes()
        normalized = lf(path).encode("utf-8")
        w.writerow((scope, path.name, len(raw), hashlib.sha256(raw).hexdigest(),
                    len(normalized), hashlib.sha256(normalized).hexdigest()))
print("system_activity.py generated; activity_changes.diff and file_receipts.csv written")
