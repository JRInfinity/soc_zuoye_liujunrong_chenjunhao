#!/bin/bash
# One explicit invocation, after all three readers have closed. No simulation.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
python3 -B - <<'PY'
from pathlib import Path
import json,csv
r=[json.loads(x) for x in Path("order.jsonl").read_text().splitlines()]
assert len(set(z['case'] for z in r if z['event']=='done' and z['stage']=='holdout' and z['ok']))==192
assert len(list(csv.DictReader(open("tables/trace_checks.csv"))))==199
PY
sha256sum --quiet -c validation.sha256
sha256sum --quiet -c external.sha256
python3 -Bu assembleC.py
python3 -Bu mechanismC.py
python3 -Bu hardware56.py
python3 -Bu freshC.py
python3 -Bu combineC.py
python3 -Bu reviewC/crosscheck.py
python3 -Bu statsC/analyze.py --windows tables/windows.csv.gz --summary tables/summary.csv --cases cases.csv --out statsC/final --label '5.7C 独立验证'
python3 -IB offlineC/check_tables.py
