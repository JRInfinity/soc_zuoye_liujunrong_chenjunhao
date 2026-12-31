#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}
gem5=${FINAL_GEM5_BIN:-$scratch/gem5/build/RISCV/gem5.opt}
baseline=${FINAL_DUAL_BASELINE:-$project/runs/multicore-dual.public/base}
jobs=${FINAL_CONTROL_JOBS:-5}
phase=${1:?Expected scan, borrow, allocation or feedback}
shift
batch=$(mktemp -d "$project/runs/controls-$phase.XXXXXX")
printf '%s\n' "$baseline" > "$batch/baseline.txt"
printf 'batch=%s\n' "$batch"

run_case() {
    local name=$1 period=$2 policy=$3
    shift 3
    local out="$batch/$name"
    mkdir "$out"
    python3 "$project/matrices.py" "$out/matrices.in.bin"
    python3 "$project/matrices.py" "$out/matrices1.in.bin" --seed 2601213381
    local cmd=("$gem5" "--outdir=$out" "$project/system.py" --gem5-source "$scratch/gem5"
               --binary "$scratch/workload/pointer_chase" --binary-second "$scratch/workload/streaming"
               --mode performance --input "$out/matrices.in.bin" --input-second "$out/matrices1.in.bin"
               --compute-cycles 16 --output-ring-tiles 64 --reserved-pages 17 --max-in-flight 8
               --roi-slices 5 --budget-period "$period" --dma-policy "$policy" "$@")
    printf '%q ' "${cmd[@]}" > "$out/command.txt"
    printf '\n' >> "$out/command.txt"
    local status=0
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 "${cmd[@]}" > "$out/simulation.log" 2>&1 || status=$?
    printf 'exit_code=%s\n' "$status" > "$out/status.txt"
    printf '%s: %s\n' "$name" "$status"
    return "$status"
}

pids=()
failed=0
enqueue() {
    run_case "$@" &
    pids+=("$!")
    if (( ${#pids[@]} >= jobs )); then
        wait "${pids[0]}" || failed=1
        pids=("${pids[@]:1}")
    fi
}

compare_homogeneous() {
    local period=$1 policy
    for policy in fixed rr earliest; do
        enqueue "hom-$policy-sim" "$period" "$policy" --wait-stats
        enqueue "hom-$policy-stagger" "$period" "$policy" --wait-stats --stagger-slices 1
    done
}

case "$phase" in
    scan)
        if (( $# == 0 )); then set -- 16 24 32; fi
        for period in "$@"; do
            enqueue "p$period" "$period" earliest
        done
        ;;
    borrow)
        compare_homogeneous "${1:-8}"
        ;;
    allocation)
        period=${1:-16}
        compare_homogeneous "$period"
        for workload in fast-slow slow-fast; do
            first=16 second=800
            if [[ $workload == slow-fast ]]; then first=800; second=16; fi
            compute=(--compute-cycles "$first" --compute-cycles-second "$second")
            for policy in rr earliest; do
                enqueue "$workload-$policy" "$period" "$policy" --wait-stats "${compute[@]}"
            done
            for index in 0 1; do
                enqueue "$workload-solo$index" "$period" rr --wait-stats "${compute[@]}" --active-npus "$index"
            done
        done
        ;;
    feedback)
        feasible=${1:?Pass the fixed-scan period to test}
        max_period=$((feasible > 32 ? feasible + 16 : 48))
        for workload in hom heldout; do
            compute=()
            if [[ $workload == heldout ]]; then compute=(--compute-cycles 800 --compute-cycles-second 16); fi
            enqueue "$workload-fixed$feasible" "$feasible" earliest --wait-stats "${compute[@]}"
            for period in 8 "$feasible"; do
                enqueue "$workload-start$period" "$period" earliest --wait-stats "${compute[@]}" \
                        --feedback-baseline "$baseline/stats.txt" --feedback-max-period "$max_period"
            done
        done
        ;;
    *) printf 'Expected scan, borrow, allocation or feedback\n' >&2; exit 2 ;;
esac
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
if (( failed )); then exit "$failed"; fi
PYTHONDONTWRITEBYTECODE=1 python3 "$project/control_metrics.py" "$batch"
