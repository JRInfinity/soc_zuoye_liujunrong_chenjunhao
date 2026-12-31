#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
g=$1
[[ $g == C || $g == D ]]
python3 -Bu evidence56.py "$g"
python3 -B -c "import verify;verify.transport('stages/$g')"
python3 -Bu supplemental/bank_signals.py export --groups "$g" --out "supplemental/bank_signals-$g.csv.gz" --origins "supplemental/bank_signals_sources-$g.csv"
python3 -B supplemental/bank_signals.py verify --evidence "supplemental/bank_signals-$g.csv.gz" --origins "supplemental/bank_signals_sources-$g.csv" --timeline "stages/$g/timeline.csv.gz" --calibration upstream/calibration.csv
