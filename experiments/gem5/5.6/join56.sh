#!/usr/bin/env bash
# One shot join; no recurring jobs.
set -euo pipefail
cd "$(dirname "$0")"
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
for name in holdout joining incremental hash-D collect; do
 end=$((SECONDS+4200))
 while (( SECONDS < end )); do
    a=(jobs/"$name"-*.exit)
    if test -e "${a[0]}"; then break; fi
    sleep 15
 done
 test "$(cat "${a[0]}")" = 0
 echo "$(date -Is) joined $name"
done
bash finish56.sh
