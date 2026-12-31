#!/usr/bin/env bash
# This process reads completed outputs only, no simulator commands.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
for pair in C:45 C:85 D:42 D:84; do
 g=${pair%:*}
 n=${pair#*:}
 limit=$((SECONDS+4500))
 while (( SECONDS<limit )); do
    cnt=$(find analysis -mindepth 3 -maxdepth 3 -path "analysis/$g-*/attempt-*/audit.json" | wc -l)
    if (( cnt >= n )); then break; fi
    sleep 45
 done
 (( cnt>=n )) || exit 4
 echo "$(date -Is) $pair at $cnt"
 f="jobs/subreview-$g-$n-$(date +%Y%m%d-%H%M%S)-$$.log"
 flock ~/$(basename "$PWD")/review.lock python3 -Bu review/audit56.py --groups "$g" --jobs 3 --allow-pending > "$f" 2>&1 || { tail -8 "$f";exit 1; }
 tail -1 "$f"
done
