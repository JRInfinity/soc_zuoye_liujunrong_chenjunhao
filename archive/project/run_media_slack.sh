#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
stage=${1:?Expected train, holdout, feedback or long}
batch=$(mktemp -d "$project/runs/media-slack-$stage.XXXXXX")
export FINAL_SCALE_BATCH=$batch PYTHONDONTWRITEBYTECODE=1
short_base="$project/runs/soc-media.public/base"
printf 'batch=%s\n' "$batch"

common=(--streams isp,display --progress-stats)
track=(--budget-track 24,28,28,32,32)
phase=(--isp-phase 3us --display-phase 7us)
fast=(--stream-fps 90)
pids=()

run_case() {
    local tag=$1 baseline=$2 mode=$3 period=$4
    shift 4
    bash "$project/run_scale.sh" "$tag" 4 2 "$mode" "$period" "${common[@]}" "$@"
    if [[ -n $baseline ]]; then
        python3 "$project/scale_metrics.py" "$batch/$tag" --baseline "$baseline"
    else
        python3 "$project/scale_metrics.py" "$batch/$tag"
    fi
}

group_end() {
    local pid failed=0
    for pid in "${pids[@]}"; do
        wait "$pid" || failed=1
    done
    pids=()
    return "$failed"
}

enqueue() {
    run_case "$@" &
    pids+=("$!")
    if (( ${#pids[@]} >= ${FINAL_SCALE_JOBS:-4} )); then
        group_end
    fi
}

run_policies() {
    local scenario=$1 baseline=$2 period=$3
    shift 3
    enqueue "$scenario-rr" "$baseline" performance "$period" "$@" --dma-policy rr
    enqueue "$scenario-80ns" "$baseline" performance "$period" "$@" --dma-policy slack --dma-service 80ns
    enqueue "$scenario-4us" "$baseline" performance "$period" "$@" --dma-policy slack --dma-service 4us
    enqueue "$scenario-online" "$baseline" performance "$period" "$@" --dma-policy online --dma-service 80ns
}

case "$stage" in
    train)
        run_policies aligned "$short_base" 24 "${track[@]}" --stream-trace-count 12
        ;;
    holdout)
        run_policies phase "$short_base" 24 "${track[@]}" "${phase[@]}"
        run_policies fast "$short_base" 24 "${track[@]}" "${fast[@]}"
        ;;
    feedback)
        feedback=(--feedback-baseline "$short_base/stats.txt" --feedback-max-period 96)
        run_policies aligned "$short_base" 24 "${feedback[@]}"
        run_policies phase "$short_base" 24 "${feedback[@]}" "${phase[@]}"
        ;;
    long)
        long=(--roi-ticks "$((17 * 1000000000))")
        run_case base '' cpu-only 28 "${long[@]}"
        enqueue long-rr "$batch/base" performance 28 "${long[@]}" --dma-policy rr
        if [[ ${2:-online} == online ]]; then
            enqueue long-online "$batch/base" performance 28 "${long[@]}" --dma-policy online --dma-service 80ns
        elif [[ $2 == 4us ]]; then
            enqueue long-4us "$batch/base" performance 28 "${long[@]}" --dma-policy slack --dma-service 4us
        else
            printf 'Long comparison candidate must be online or 4us\n' >&2
            exit 2
        fi
        ;;
    *) printf 'Expected train, holdout, feedback or long\n' >&2; exit 2 ;;
esac
group_end
python3 "$project/media_slack_metrics.py" "$batch"
