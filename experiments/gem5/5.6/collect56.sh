#!/usr/bin/env bash
# A one-off postprocessor. No simulation commands.
set -euo pipefail
cd "$(dirname "$0")"
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
for s in C D; do
    limit=$((SECONDS+5700))
    while (( SECONDS<limit )); do
        set -- jobs/phase-"$s"-*.exit
        if [[ -e $1 ]]; then
            [[ $(cat "$1") == 0 ]] || { echo "Inspect $1";exit 1; }
            break
        fi
        sleep 20
    done
    test -f stages/"$s"/summary.csv
    date -Is
    python3 -Bu stratify.py "$s"
    bash derive56.sh "$s"
    date -Is
done
