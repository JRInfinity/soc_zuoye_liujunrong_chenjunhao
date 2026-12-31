#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 -Bu assembleC.py --partial
python3 -Bu mechanismC.py --partial
python3 -Bu transferC.py --partial
python3 -B - <<'PY'
import csv
names={r['case'] for r in csv.DictReader(open('prelim/summary.csv'))}
with open('prelim/subset.csv','w') as f:
    w=csv.writer(f,lineterminator='\n');w.writerows(r for r in csv.reader(open('cases.csv')) if r[0]=='case' or r[0] in names)
PY
python3 -Bu statsC/analyze.py --windows prelim/windows.csv.gz --summary prelim/summary.csv --cases prelim/subset.csv --out prelim/stats --label '5.7C 部分输入试核'
