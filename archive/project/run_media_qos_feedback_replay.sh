#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
reference=${1:?90 Hz 17-ms RR feedback run.json}
base="$project/runs/media-slack-long.public/base"
export FINAL_SCALE_BATCH PYTHONDONTWRITEBYTECODE=1
FINAL_SCALE_BATCH=$(mktemp -d "$project/runs/media-qos-feedback-replay.XXXXXX")
printf 'batch=%s\n' "$FINAL_SCALE_BATCH"

compare() {
    local name=$1
    shift
    bash "$project/run_scale.sh" "$name" 4 2 performance 24 --streams isp,display \
        --stream-fps 90 --roi-ticks "$((17 * 1000000000))" --roi-slices 170 --progress-stats \
        --stream-loss-trace --replay-budget "$reference" "$@"
    python3 "$project/scale_metrics.py" "$FINAL_SCALE_BATCH/$name" --baseline "$base"
}

compare fast-rr --dma-policy rr &
rr=$!
compare fast-4us --dma-policy slack --dma-service 4us &
slack=$!
failed=0
wait "$rr" || failed=1
wait "$slack" || failed=1
((failed == 0))
awk 'FNR == 1 && NR != 1 { next } { print }' "$FINAL_SCALE_BATCH"/*/summary.csv > "$FINAL_SCALE_BATCH/results.csv"
