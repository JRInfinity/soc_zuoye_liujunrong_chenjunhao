"""Independent boundary checks of the actual root activity_control module.

No simulator is imported.  Synthetic cumulative service/CPU counters verify
Observer's integration and exact thresholds, not measured performance.
"""
import csv
from fractions import Fraction as F
from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from activity_control import Observer, choose

MODES = ("p840", "p1240", "relax40", "boost40", "joint40")


def independent(mode, p, r_values, recent, old):
    active = []
    quiet = []
    dense = []
    for i in range(4):
        values = r_values[i]
        if not values or max(F(x) for x in values) <= F(85, 100):
            continue
        active.append(i)
        reads, targets, inst = recent[i]
        if inst > 0:
            quiet_case = (reads == targets == 0)
            quiet_case |= (reads >= 32 and reads < 800 and targets >= 32
                           and targets < 1024 and reads * 1000 <= inst * 24)
            if quiet_case:
                quiet.append(i)
            if reads >= 1024 or (reads >= 256 and targets >= 1536):
                dense.append(i)
    if p is None:
        value = old
    elif p <= F(85, 100):
        value = 0
    elif mode == "p840":
        value = 8
    elif mode == "p1240":
        value = 12
    elif mode in ("boost40", "joint40") and dense:
        value = 12
    elif mode in ("relax40", "joint40") and active and active == quiet:
        value = 0
    else:
        value = 4
    masks = [sum(1 << i for i in group) for group in (active, quiet, dense)]
    return value, masks


checks = []
r_values = [["1", "0"], [], [], []]
trial = 0
for mode, old, p, reads, targets, inst in product(
        MODES, (0, 4, 8, 12), (None, F(85, 100), F(850001, 1000000), F(1)),
        (0, 31, 32, 255, 256, 799, 800, 1023, 1024),
        (0, 31, 32, 1023, 1024, 1535, 1536),
        (0, 1000, 1333, 1334, 20000, 50000)):
    recent = [[reads, targets, inst], [0, 0, 1000], [0, 0, 1000], [0, 0, 1000]]
    expected, masks = independent(mode, p, r_values, recent, old)
    result = choose(mode, p, r_values, recent, old)
    assert result["width"] == expected
    assert [result[name] for name in ("matched", "quiet", "dense")] == masks
    trial += 1
checks.append(("independent_exact_boundary_grid", trial, 0, 1))

# Mixed high-P cores: every matched core must be quiet for relaxation; a dense
# second core must take precedence in joint40.  Arbitrary maximum-P ties cannot
# hide activity in another high-overlap core.
for mode in MODES:
    rs = [["1", "0"], ["0", "1"], [], []]
    recent = [[500, 500, 30000], [1200, 50, 30000], [0, 0, 1000], [0, 0, 1000]]
    expected, masks = independent(mode, F(1), rs, recent, 4)
    got = choose(mode, F(1), rs, recent, 4)
    assert got["width"] == expected
    assert got["matched"] == 3 and got["quiet"] == 1 and got["dense"] == 2
checks.append(("all_matched_cores_precedence", len(MODES), 0, 1))

sources = ["npu0", "npu1", "isp", "display", "writebacks", "unknown",
           "cpu0.data", "cpu1.data", "cpu2.data", "cpu3.data"]


def raw(rows):
    return [[sources.index(name), rw, 0, bank, count]
            for name, rw, bank, count in rows]


for mode in MODES:
    observer = Observer(mode, 40, None)
    assert observer.period == 40 and observer.on == observer.width == 0
    bank_totals = [0] * 6
    cpu = [[0] * 8 for _ in range(4)]
    logs = []
    for k in range(401):
        # First interval and remaining intervals have identical counts.  Core0
        # is low-demand but bank-overlapping; other data reads avoid both NPUs.
        if k:
            add = (500, 100, 100, 100, 2000, 2000)
            bank_totals = [a + b for a, b in zip(bank_totals, add)]
            for i in range(4):
                cpu[i][0] += 30000
                cpu[i][1] += 100000
                cpu[i][2] += 500
                cpu[i][3] += 1000000
        bank = raw([
            ("cpu0.data", 0, 0, bank_totals[0]),
            ("cpu1.data", 0, 2, bank_totals[1]),
            ("cpu2.data", 0, 3, bank_totals[2]),
            ("cpu3.data", 0, 4, bank_totals[3]),
            ("npu0", 0, 0, bank_totals[4]),
            ("npu1", 1, 1, bank_totals[5]),
        ])
        result = observer.sample(k * 100, bank, sources, cpu, k < 400)
        if result is not None:
            logs.append(result)
            assert result["k"] == k and result["j"] == k + 1
            assert result["P"] == "1" and result["matched"] == 1
            assert result["quiet"] == 1 and result["dense"] == 0
            expected = {"p840": 8, "p1240": 12, "relax40": 0,
                        "boost40": 4, "joint40": 0}[mode]
            assert observer.width == result["width"] == expected
            assert observer.on == result["on"] == int(bool(expected))
            assert result["period"] == observer.period == 40
            assert result["recent"][0] == [500, 500, 30000]
            assert result["observations"][0] == [500, 1000000]
        else:
            assert k < 5 or k == 400
    assert len(logs) == 395
    assert [row["k"] for row in logs] == list(range(5, 400))
checks.append(("real_observer_400_window_interface", 5 * 401, 0, 1))

with (HERE / "controller_checks.csv").open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(("check", "cases", "differences", "passed"))
    w.writerows(checks)
print("controller_checks.csv: actual Observer integration and independent exact rules passed")
