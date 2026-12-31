
"""Verify frozen inputs and generate the new configuration in this batch."""
import csv
import difflib
import hashlib
import json
import platform
import shlex
import subprocess
from pathlib import Path

DIR = Path(__file__).resolve().parent
PROJECT = DIR.parent
SOURCE = PROJECT / "4.1"
EPOCH_NS = 25_000_000
T = 5.349676061813812
EXPECTED = "87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e"
OLD = PROJECT / "runs/phase-reversal-stage3.public/cases/confirm1-original-rt/attempt-02"

def digest(path):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def source_run(case):
    return max(p.parent for p in (SOURCE/"runs"/case).glob("*/receipt.json")
               if json.loads(p.read_text())["exit_code"] == 0)

def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))

def write_csv(path, rows, fields=None):
    if fields is None:
        fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

def preregister():
    samples = []
    for phase in (5000, 500, 100):
        rows = read_csv(source_run(f"p{phase}-c2")/"segments_100us.csv")
        assert len(rows) == 400
        for row in rows[:-1]:
            if row["max_wait"] and float(row["max_wait"]) > 1.12:
                samples.append((phase, row, float(row["max_wait"])))
    ranked = sorted(ratio for _, _, ratio in samples)
    assert len(ranked) == 434 and ranked[390] == T and sum(x > T for x in ranked) == 43
    records = []
    for phase, row, ratio in samples:
        if ratio <= T:
            continue
        strong = any(int(row[f"cpu{i}_misses"]) >= 32 and float(row[f"cpu{i}_wait_ratio"]) > T
                     for i in range(4))
        records.append(dict(case=f"p{phase}-c2", idx=int(row["slice"]), state=row["state"],
                            max_wait=ratio, core=row["dominant"],
                            dominant_misses=row[f"cpu{row['dominant']}_misses"], strong32=int(strong)))
    assert len(records) == 43
    need_guard = any(not row["strong32"] for row in records)
    write_csv(DIR/"frozen_tail_events.csv", records)
    write_csv(DIR/"preregistration.csv", [dict(high=len(samples), rank=391, threshold=T, strict_gt=len(records),
                                                unsupported_32=sum(not r["strong32"] for r in records),
                                                guard_required=int(need_guard))])
    return need_guard

def configure():
    original = (SOURCE/"system_dynamic.py").read_text()
    modified = original
    def replace(a, b):
        nonlocal modified
        if modified.count(a) != 1:
            raise ValueError(f"Unmatched config anchor: {a}")
        modified = modified.replace(a, b)
    replace("    args = parser.parse_args()", '''    parser.add_argument("--feedback-sample-us", type=int, choices=(50, 100, 200))
    parser.add_argument("--feedback-severe-threshold", type=float)
    parser.add_argument("--feedback-severe-step", type=int, choices=(4, 8))
    parser.add_argument("--feedback-severe-min-misses", type=int, default=0)
    args = parser.parse_args()
    snapshot_ticks = args.roi_ticks // args.roi_slices
    sample_ticks = args.feedback_sample_us * 1_000_000 if args.feedback_sample_us else snapshot_ticks
    if sample_ticks % snapshot_ticks or args.roi_ticks % sample_ticks:
        parser.error("Sampling must coincide with snapshot boundaries and divide the ROI")
    if (args.feedback_severe_threshold is None) != (args.feedback_severe_step is None):
        parser.error("Specify both severe ratio and step or neither")
    if args.feedback_severe_threshold is not None and (
        not args.feedback_baseline or args.feedback_up_confirm != 2 or not args.feedback_severe_threshold > 1.12
    ):
        parser.error("The severe branch requires C2 and a threshold above 1.12")
    sample_stride = sample_ticks // snapshot_ticks''')
    replace('            if args.feedback_baseline:\n                stats = read_stats', 
            '            if args.feedback_baseline and (index + 1) % sample_stride == 0:\n                stats = read_stats')
    replace('                previous = current\n                max_wait', '''                misses = [now[1] - prior[1] for now, prior in zip(current, previous)]
                previous = current
                max_wait''')
    replace('                if high_wait_streak >= args.feedback_up_confirm:', '''                required = args.feedback_severe_min_misses
                threshold = args.feedback_severe_threshold
                severe = threshold is not None and (max_wait is not None and max_wait > threshold)
                eligible = severe and (
                    required == 0 or any(value is not None and value > threshold and count >= required
                                         for value, count in zip(ratios, misses))
                )
                if eligible:
                    next_period = min(period + args.feedback_severe_step, args.feedback_max_period)
                elif high_wait_streak >= args.feedback_up_confirm:''')
    replace('    (out / "run.json").write_text', '''    info.update(feedback_sample_us=sample_ticks // 1_000_000,
                snapshot_us=snapshot_ticks // 1_000_000,
                feedback_confirmation=args.feedback_up_confirm,
                feedback_severe_threshold=args.feedback_severe_threshold,
                feedback_severe_step=args.feedback_severe_step,
                feedback_severe_min_misses=args.feedback_severe_min_misses)
    (out / "run.json").write_text''')
    (DIR/"reference_config.py").write_text(original)
    (DIR/"system_sample.py").write_text(modified)
    (DIR/"controller.diff").write_text("".join(difflib.unified_diff(
        original.splitlines(True), modified.splitlines(True),
        fromfile="4.1/system_dynamic.py", tofile="4.2D/system_sample.py")))

def setup():
    preregister()
    configure()
    local = Path('build-work').resolve()/DIR.name
    local.mkdir(exist_ok=True)
    (DIR/"build_root.txt").write_text(str(local)+"\n")
    original = shlex.split((source_run("p500-c2")/"command.txt").read_text())
    simulator = Path(original[0])
    assert digest(simulator) == EXPECTED
    (DIR/"4.1_workload.S").write_bytes((SOURCE/"dynamic.S").read_bytes())
    for name in ("versions.txt", "build_commands.txt"):
        (DIR/("4.1_"+name)).write_bytes((SOURCE/name).read_bytes())
    files = [simulator, Path(original[original.index("--gem5-source")+1])/"configs/learning_gem5/part1/caches.py"]
    files.extend(simulator.parent.parent/"workload"/name for name in
                 ("pointer_chase", "streaming", "phase5000", "phase500", "phase100"))
    files.extend(Path(original[original.index(flag)+1]) for flag in
                 ("--input", "--input-second", "--feedback-baseline"))
    files.extend(DIR/name for name in ("4.1_workload.S", "reference_config.py", "system_sample.py", "controller.diff"))
    write_csv(DIR/"inputs.csv", [dict(path=str(p), bytes=p.stat().st_size, sha256=digest(p)) for p in files])
    DIR / 'environment.txt'.write_text("Build metadata omitted.\n", encoding="utf-8")
    print((DIR/"preregistration.csv").read_text(), end="")
    print(f"gem5 {EXPECTED}\nLinux results {local}", flush=True)

if __name__ == "__main__":
    setup()
