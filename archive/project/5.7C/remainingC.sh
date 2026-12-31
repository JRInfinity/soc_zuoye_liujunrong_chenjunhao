#!/bin/bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
python3 -Bu freshC.py
python3 -Bu combineC.py
python3 -Bu reviewC/crosscheck.py
python3 -Bu statsC/analyze.py --windows tables/windows.csv.gz --summary tables/summary.csv --cases cases.csv --out statsC/final --label '5.7C 独立验证'
python3 -IB offlineC/check_tables.py --quiet
python3 -Bu receiptsC.py
python3 -B chartC.py
