#!/bin/bash
# Run once from the batch directory after raw acquisition. Does not create simulations.
set -euo pipefail
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
stamp() { date -Is; printf '%q ' "$@"; echo; "$@"; }
cd "$(dirname "$0")"
stamp sha256sum -c mechanism.sha256
stamp python3 -Bu audit.py --jobs 3
stamp python3 -Bu assemble57.py
stamp python3 -Bu pressure/pressure.py --no-cache --output delivery-full > "logs/pressure-$$.log" 2>&1 &
pressurepid=$!
stamp python3 -Bu ledger57.py > "logs/ledger-$$.log" 2>&1 &
ledgerpid=$!
stamp python3 -Bu chain57.py
stamp python3 -Bu mechanism_tables.py
stamp python3 -Bu incremental/increment.py
stamp python3 -IB verify_incremental.py
stamp python3 -Bu figures/classroom.py
stamp python3 -Bu fresh57.py
wait "$ledgerpid"
wait "$pressurepid"
stamp python3 -Bu pressure/verify_pressure.py pressure/delivery-full
test -e review/final/status.csv
stamp python3 -Bu review/compare57b.py --output compare-final
stamp python3 -B transfer57.py
date -Is
