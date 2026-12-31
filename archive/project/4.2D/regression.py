
"""Gate new runs on frozen p500-c2 equivalence, including counters and timing."""
import sys
from mmap import ACCESS_READ, mmap
from prepare import DIR, PROJECT, digest, source_run, write_csv
from run import latest

sys.path.insert(0, str(PROJECT))
from memctrl_evidence_scan import SCAN
from media_crossover import info
from media_order_cross_metrics import MATCH, snapshots

def capture(run):
    with (run/"stats.txt").open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        stages = []
        for pattern in (SCAN, MATCH):
            points = {}
            for fields in pattern.finditer(data):
                key, value = [v for v in fields.groups() if v is not None]
                number = int(value)
                if key == b"simTicks":
                    row = points.setdefault(number, {})
                assert key not in row or row[key] == number
                row[key] = number
            stages.append(points)
    assert sorted(stages[0]) == [i*100_000_000 for i in range(1,401)]
    assert set(stages[0]) == set(stages[1])
    return stages

def main():
    run, old = latest("regression-p500-c2"), source_run("p500-c2")
    actual, expected = info(run), info(old)
    assert {k:actual[k] for k in expected} == expected
    fresh, frozen = capture(run), capture(old)
    for a, b in zip(fresh, frozen, strict=True):
        for tick in a:
            diff = [key for key in a[tick].keys()|b[tick].keys()
                    if a[tick].get(key,0) != b[tick].get(key,0)]
            assert not diff, (tick, diff)
    assert snapshots(run)==snapshots(old)
    assert digest(run/"switches.tsv")==digest(old/"switches.tsv")
    assert digest(run/"config.ini")==digest(old/"config.ini")
    keys = set().union(*(point.keys() for group in fresh for point in group.values()))
    write_csv(DIR/"regression_audit.csv",[dict(case="regression-p500-c2",source="4.1/p500-c2",
        slices=400,keys=len(keys),feedback_match=1,config_match=1,marker_match=1,npu_endpoints_match=1,
        slots=fresh[1][40_000_000_000][b"system.dma_budget.slots"],
        isp_loss=fresh[1][40_000_000_000][b"system.stream0.overflowLines"],
        display_loss=fresh[1][40_000_000_000][b"system.stream1.underflowLines"])])
    print(f"Exact regression: 400 slices, {len(keys)} counters, matching endpoints/config/markers.")

if __name__=="__main__":
    main()
