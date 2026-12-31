#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
f=jobs/rest-batch.exit
while ! test -f "$f"; do sleep 10; done
test "$(cat "$f")" = 0
date -Is
python3 -Bu review/audit57.py --jobs 3 & second=$!
(
  set -ex
  python3 -Bu audit.py --jobs 4
  python3 -Bu assemble57.py
  python3 -Bu fresh57.py
  python3 -Bu figures/diagnostics.py
  python3 -Bu figures/impact.py
) & primary=$!
python3 -Bu ledger57.py
wait "$primary"
wait "$second"
python3 -Bu review/compare57.py
python3 -Bu review/risk57.py --compare figures/out/risk_strata.csv
date -Is
