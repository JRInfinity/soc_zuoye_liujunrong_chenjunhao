#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
python3 -Bu assembleF.py
python3 -Bu witnessF.py
python3 -Bu featuresF.py
python3 -Bu compareF.py
python3 -Bu pressureF.py reduce
python3 -Bu reviewF/compare_f.py --output crosscheck-01
python3 -Bu statsF/plot_results.py tables/summary.csv --out statsF/plots
python3 -Bu statsF/dynamic_timeline.py --windows tables/windows.csv.gz --run runs/K44-H0-XT275-H1-75-Multi12/attempt-01 --out statsF/plots/dynamic_first2ms.svg
