"""Cross-check rank arithmetic on synthetic cases exclusively; never reads simulations."""
import csv, gzip, io, os, sys, tempfile
from pathlib import Path
import risk57 as check
from audit57 import check_plan,state_at,START,US
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"figures"))
import diagnostics
import test_synthetic

check_plan()
assert state_at(1,[START+US,START+100*US])=="mixed"
assert state_at(2,[START+US,START+100*US])=="stream"
assert state_at(1,[START+US,START+101*US])=="compute"
check.selftest()
with tempfile.TemporaryDirectory(dir=HERE) as tmp:
    scratch=Path(tmp)
    samples=scratch/"fixture.csv.gz"
    with gzip.open(samples,"wt",newline="") as fp:
        test_synthetic.fixture(fp)
    recomputed=list(check.statistics(check.pairs(samples)))
    official=list(diagnostics.breakdown(diagnostics.read_table(samples)))
    result=scratch/"expected.csv"
    check.write(result,official)
    count,mismatch=check.diff(recomputed,result)
    assert not mismatch,mismatch[:5]
    print(f"Verified {len(recomputed)} rows and {count} cells on synthetic data.")
