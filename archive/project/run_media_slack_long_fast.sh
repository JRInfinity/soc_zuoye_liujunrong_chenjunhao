#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
base=${1:?17-ms CPU-only baseline directory from run_media_slack.sh long}
base=$(cd -- "$base" && pwd)
batch=$(mktemp -d "$project/runs/media-slack-long-fast.XXXXXX")
export FINAL_SCALE_BATCH=$batch PYTHONDONTWRITEBYTECODE=1
printf 'batch=%s\n' "$batch"
track=$(printf '24,28,28,32,32,%.0s' {1..34})
common=(--streams isp,display --stream-fps 90 --progress-stats
        --roi-ticks "$((17 * 1000000000))" --roi-slices 170 --budget-track "${track%,}")

simulate() {
    local label=$1
    shift
    bash "$project/run_scale.sh" "fast-$label" 4 2 performance 24 "${common[@]}" "$@"
    python3 "$project/scale_metrics.py" "$batch/fast-$label" --baseline "$base"
}

simulate rr --dma-policy rr &
rr=$!
simulate 4us --dma-policy slack --dma-service 4us &
slack=$!
wait "$rr"
wait "$slack"
python3 "$project/media_slack_metrics.py" "$batch"
