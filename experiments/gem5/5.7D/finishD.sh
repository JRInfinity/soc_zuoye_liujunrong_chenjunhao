#!/bin/bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
date -Iseconds
python3 -Bu pressureD.py new
python3 -Bu checkD/reuse_check.py --new --out new-final-01
python3 -Bu assembleD.py
python3 -Bu - <<'PY'
from pathlib import Path
import csv,subprocess as sp,sys
waves=[p.parent.name for p in sorted(Path('reviewD').glob('wave-*/status.csv')) if next(csv.DictReader(p.open()))['errors']=='0']
assert len(waves)==34
sp.run([sys.executable,'-Bu','reviewD/compare_formal.py',*waves,'--output','formal-crosscheck-01'],check=True)
PY
python3 -Bu contrastD.py
python3 -Bu branchD.py
python3 -B statsD/plot_57d.py --summary tables/summary.csv --out statsD/plots_final
python3 -B statsD/verify_plots.py --summary tables/summary.csv --out statsD/plots_final
date -Iseconds
