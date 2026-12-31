#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 -Bu assembleC.py --partial
python3 -Bu mechanismC.py --partial
python3 -Bu transferC.py --partial
python3 -Bu statsC/analyze.py --windows prelim/windows.csv.gz --summary prelim/summary.csv --cases cases.csv --out prelim/stats --label '5.7C 部分输入试核'
