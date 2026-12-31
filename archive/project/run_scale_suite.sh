#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}
stage=${1:?Expected scale, media or policy}
batch=$(mktemp -d "$project/runs/soc-$stage.XXXXXX")
export FINAL_SCALE_BATCH=$batch
export PYTHONDONTWRITEBYTECODE=1
printf 'batch=%s\n' "$batch"

audit() {
    python3 "$project/scale_metrics.py" "$@"
}

simulate() {
    local tag=$1 baseline=$2
    shift 2
    bash "$project/run_scale.sh" "$tag" "$@" --progress-stats
    if [[ $baseline ]]; then
        audit "$batch/$tag" --baseline "$baseline"
    else
        audit "$batch/$tag"
    fi
}

pids=()
enqueue() {
    simulate "$@" &
    pids+=("$!")
    if (( ${#pids[@]} >= ${FINAL_SCALE_JOBS:-5} )); then
        wait "${pids[0]}"
        pids=("${pids[@]:1}")
    fi
}

finish_group() {
    for pid in "${pids[@]}"; do wait "$pid"; done
    pids=()
}

case "$stage" in
    scale)
        base42=${FINAL_BASE42:-$batch/base42}
        base44=${FINAL_BASE44:-$batch/base44}
        base82=${FINAL_BASE82:-$batch/base82}
        for spec in '42 4 2' '44 4 4' '82 8 2'; do
            read -r ident cpu npu <<< "$spec"
            base="base$ident"
            if [[ ${!base} == "$batch/$base" ]]; then
                enqueue "$base" '' "$cpu" "$npu" cpu-only 24
            else
                audit "${!base}"
            fi
        done
        finish_group
        printf '4c2n=%s\n4c4n=%s\n8c2n=%s\n' "$base42" "$base44" "$base82" > "$batch/baselines.txt"
        enqueue 4c2n "$base42" 4 2 performance 24
        enqueue 8c2n "$base82" 8 2 performance 24
        enqueue 4c4n-per-source "$base44" 4 4 performance 12
        enqueue 4c4n-fixed-total "$base44" 4 4 performance 24
        ;;
    media)
        idle=(--binary "$scratch/workload/idle" --binary-second "$scratch/workload/idle")
        for kind in isp display; do
            enqueue "idle-$kind" '' 2 0 performance 4 "${idle[@]}" --streams "$kind"
            enqueue "pressure-$kind" '' 4 2 performance 256 --streams isp,display --stream-active "$kind"
        done
        finish_group
        common=(--streams isp,display)
        simulate base '' 4 2 cpu-only 24 "${common[@]}"
        enqueue mixed-isp "$batch/base" 4 2 performance 24 "${common[@]}" --stream-active isp
        enqueue mixed "$batch/base" 4 2 performance 24 "${common[@]}"
        enqueue matched-paced "$batch/base" 4 2 performance 24 --streams paced-write,paced-read --stream-prefill 0ns
        ;;
    policy)
        baseline=${2:?Expected media base run path}
        baseline=$(cd -- "$baseline" && pwd)
        printf '%s\n' "$baseline" > "$batch/baseline.txt"
        common=(--streams isp,display)
        for policy in rr fixed rt slack; do
            enqueue "replay-$policy" "$baseline" 4 2 performance 24 "${common[@]}" \
                --budget-track 24,28,28,32,32 --dma-policy "$policy"
        done
        finish_group
        for policy in rr fixed rt slack; do
            enqueue "feedback-$policy" "$baseline" 4 2 performance 24 "${common[@]}" \
                --feedback-baseline "$baseline/stats.txt" --feedback-max-period 96 --dma-policy "$policy"
        done
        for policy in rr slack; do
            enqueue "overload-$policy" "$baseline" 4 2 performance 112 "${common[@]}" --dma-policy "$policy"
        done
        ;;
    *) printf 'Expected scale, media or policy\n' >&2; exit 2 ;;
esac
finish_group

python3 - "$batch" <<'PY'
import csv
import sys
from pathlib import Path

batch = Path(sys.argv[1])
rows = []
for child in sorted(batch.glob("*/summary.csv")):
    with child.open(newline="") as f:
        rows.extend(csv.DictReader(f))
if rows:
    with (batch / "results.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
PY
