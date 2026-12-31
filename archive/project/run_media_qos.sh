#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
stage=${1:?Expected short, long, roles, solo, phase, swap-long or fair}
short_base="$project/runs/soc-media.public/base"
long_base="$project/runs/media-slack-long.public/base"
export FINAL_SCALE_BATCH PYTHONDONTWRITEBYTECODE=1
FINAL_SCALE_BATCH=$(mktemp -d "$project/runs/media-qos-$stage.XXXXXX")
printf 'batch=%s\n' "$FINAL_SCALE_BATCH"

common=(--streams isp,display --progress-stats)
fast=(--stream-fps 90)
short_track=(--budget-track 24,28,28,32,32)
long_track=$(printf '24,28,28,32,32,%.0s' {1..34})
long=(--roi-ticks "$((17 * 1000000000))" --roi-slices 170)
swapped=(--compute-cycles 16 --compute-cycles-second 800)
rr=(--dma-policy rr)
slack=(--dma-policy slack --dma-service 4us)
fair=(--dma-policy slack-npu-rr --dma-service 4us)
pids=()

run() {
    local label=$1 baseline=$2
    shift 2
    bash "$project/run_scale.sh" "$label" 4 2 performance 24 "${common[@]}" "$@"
    python3 "$project/scale_metrics.py" "$FINAL_SCALE_BATCH/$label" --baseline "$baseline"
}

queue() {
    run "$@" &
    pids+=("$!")
}

join_runs() {
    local pid failed=0
    for pid in "${pids[@]}"; do
        wait "$pid" || failed=1
    done
    pids=()
    return "$failed"
}

case "$stage" in
    short|long)
        baseline=$short_base
        window=()
        if [[ $stage == long ]]; then
            baseline=$long_base
            window=("${long[@]}")
        fi
        feedback=(--feedback-baseline "$baseline/stats.txt" --feedback-max-period 96)
        queue fast-rr "$baseline" "${fast[@]}" "${window[@]}" "${feedback[@]}" "${rr[@]}"
        queue fast-4us "$baseline" "${fast[@]}" "${window[@]}" "${feedback[@]}" "${slack[@]}"
        ;;
    roles)
        for i in 0 1; do
            queue "fast-solo$i" "$short_base" "${fast[@]}" "${short_track[@]}" "${rr[@]}" --active-npus "$i"
            queue "aligned-solo$i" "$short_base" "${short_track[@]}" "${rr[@]}" --active-npus "$i"
        done
        join_runs
        queue fast-swapped-rr "$short_base" "${fast[@]}" "${swapped[@]}" "${short_track[@]}" "${rr[@]}"
        queue fast-swapped-4us "$short_base" "${fast[@]}" "${swapped[@]}" "${short_track[@]}" "${slack[@]}"
        ;;
    solo)
        for i in 0 1; do
            queue "fast-solo$i" "$long_base" "${fast[@]}" "${long[@]}" --budget-track "${long_track%,}" "${rr[@]}" --active-npus "$i"
            queue "aligned-solo$i" "$long_base" --budget-period 28 --roi-ticks "$((17 * 1000000000))" "${rr[@]}" --active-npus "$i"
        done
        ;;
    phase)
        window=("${fast[@]}" "${long[@]}" --budget-track "${long_track%,}" --stream-loss-trace)
        queue fast-original-rr "$long_base" "${window[@]}" "${rr[@]}"
        queue fast-shifted-rr "$long_base" "${window[@]}" "${rr[@]}" --isp-phase 3us --display-phase 7us
        queue fast-shifted-4us "$long_base" "${window[@]}" "${slack[@]}" --isp-phase 3us --display-phase 7us
        ;;
    swap-long)
        queue fast-swapped-4us "$long_base" "${fast[@]}" "${long[@]}" "${swapped[@]}" "${slack[@]}" \
            --budget-track "${long_track%,}" --stream-loss-trace
        ;;
    fair)
        queue fast-fair-replay "$short_base" "${fast[@]}" "${short_track[@]}" "${fair[@]}"
        queue fast-fair-swap "$short_base" "${fast[@]}" "${short_track[@]}" "${swapped[@]}" "${fair[@]}"
        queue aligned-fair-replay "$short_base" "${short_track[@]}" "${fair[@]}"
        join_runs
        queue fast-fair-feedback "$long_base" "${fast[@]}" "${long[@]}" "${fair[@]}" --stream-loss-trace \
            --feedback-baseline "$long_base/stats.txt" --feedback-max-period 96
        queue fast-fair-long-replay "$long_base" "${fast[@]}" "${long[@]}" "${fair[@]}" --stream-loss-trace \
            --budget-track "${long_track%,}"
        ;;
    *) exit 2 ;;
esac
join_runs
awk 'FNR == 1 && NR != 1 { next } { print }' "$FINAL_SCALE_BATCH"/*/summary.csv > "$FINAL_SCALE_BATCH/results.csv"
