#!/bin/bash
# Bounded join for the three existing one-shot jobs, never starts another simulator.
set -euo pipefail
limit=$((SECONDS+4200))
for job in mainretry-batch watcher-batch inventory-batch; do
  until [[ -f jobs/$job.exit ]]; do
     ((SECONDS<limit)) || exit 124
     sleep 8
  done
  printf '%s %s exit=%s\n' "$(date -Iseconds)" "$job" "$(cat jobs/$job.exit)"
  [[ "$(cat jobs/$job.exit)" == 0 ]]
done
[[ ! -e tables/windows.csv.gz ]]
bash finishD.sh
python3 -Bu receiptsD.py
python3 -Bu transferD.py
date -Is
