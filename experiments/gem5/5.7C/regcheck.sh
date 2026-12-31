#!/bin/bash
set -euo pipefail
f=jobs/regretry-batch.exit
for i in {1..120};do [ ! -e "$f" ] || break; sleep 4;done
test "$(cat "$f")" = 0
python3 -Bu audit.py --jobs 3 $(tail -n+2 regress.csv|cut -d, -f1)
python3 -Bu regression_score.py
