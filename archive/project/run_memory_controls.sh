#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export FINAL_SCALE_BATCH
FINAL_SCALE_BATCH=$(mktemp -d "$project/runs/soc-memory.XXXXXX")
export PYTHONDONTWRITEBYTECODE=1
printf 'batch=%s\n' "$FINAL_SCALE_BATCH"

compare() {
    local tag=$1 base perf
    shift
    base="$FINAL_SCALE_BATCH/$tag-base"
    perf="$FINAL_SCALE_BATCH/$tag"
    bash "$project/run_scale.sh" "$tag-base" 4 2 cpu-only 24 "$@" --progress-stats &
    local base_pid=$!
    bash "$project/run_scale.sh" "$tag" 4 2 performance 24 "$@" --progress-stats &
    local perf_pid=$!
    wait "$base_pid"
    wait "$perf_pid"
    python3 "$project/scale_metrics.py" "$base"
    python3 "$project/scale_metrics.py" "$perf" --baseline "$base"
}

compare bank-map --dram-mapping RoCoRaBaCh
compare dual-channel --memory-channels 2 --channel-stripe 64
awk 'FNR == 1 && NR != 1 { next } { print }' "$FINAL_SCALE_BATCH"/*/summary.csv > "$FINAL_SCALE_BATCH/results.csv"
