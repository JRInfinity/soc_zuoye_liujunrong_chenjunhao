#!/usr/bin/env bash
# Run from this specific batch only. Reads measurement receipts; no gem5 invocation.
set -euo pipefail
cd "$(dirname "$0")"
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
date -Is
test -f ledgers/D_launches.csv && test -s supplemental/bank_signals-D.csv.gz
python3 -B seal.py check
python3 -B raw_ledger.py merge
python3 -Bu reproduce.py
python3 -Bu review/audit56.py --groups ABCD --jobs 4
python3 -Bu latency56.py ABD
python3 -Bu evidence56.py join
python3 -Bu context56.py C D
if ! test -e supplemental/bank_signals.csv.gz; then
 python3 -Bu supplemental/bank_signals.py merge --parts supplemental/bank_signals-{A,B,C,D}.csv.gz --out supplemental/bank_signals.csv.gz --origin-parts supplemental/bank_signals_sources-{A,B,C,D}.csv --origins supplemental/bank_signals_sources.csv
fi
python3 -Bu accept56.py
python3 -Bu transfer56.py index
if ! test -e figures/rendered; then
 python3 -Bu figures/make_figures.py --input summary.csv --b-compare b_compare.csv --output figures/rendered
fi
if ! test -f figures/rendered/timeline.svg; then
 python3 -Bu figures/dynamic_timeline.py --timeline timeline.csv.gz --transitions transitions.csv --case D-g75-B-H0-50-P40 --output figures/rendered/timeline.svg
fi
if ! test -f figures/rendered/zoom.svg; then
 python3 -Bu figures/dynamic_timeline.py --timeline timeline.csv.gz --transitions transitions.csv --case D-g75-B-H0-50-P40 --output figures/rendered/zoom.svg --begin-us 9500 --end-us 11000
fi
date -Is
python3 -I -B -u verify.py
date -Is
