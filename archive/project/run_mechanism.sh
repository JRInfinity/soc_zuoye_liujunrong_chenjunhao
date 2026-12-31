#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}
gem5=${FINAL_GEM5_BIN:-$scratch/gem5/build/RISCV/gem5.opt}
baseline="$project/runs/multicore-dual.public/base"
reference="$project/runs/controls-feedback.public/heldout-start24/run.json"
phase=${1:?Expected quick, closed-loop, replay, probe, calibration or long}
jobs=${FINAL_MECHANISM_JOBS:-5}
batch=$(mktemp -d "$project/runs/mechanism-$phase.XXXXXX")
printf '%s\n' "$baseline" > "$batch/baseline.txt"
printf 'batch=%s\n' "$batch"

run_case() {
    local name=$1 policy=$2 first=$3 second=$4 mode=$5
    shift 5
    local out="$batch/$name"
    mkdir "$out"
    python3 "$project/matrices.py" "$out/matrices.in.bin"
    python3 "$project/matrices.py" "$out/matrices1.in.bin" --seed 2601213381
    local cmd=("$gem5" "--outdir=$out" "$project/system.py" --gem5-source "$scratch/gem5"
               --binary "$scratch/workload/pointer_chase" --binary-second "$scratch/workload/streaming"
               --mode "$mode" --input "$out/matrices.in.bin" --input-second "$out/matrices1.in.bin"
               --compute-cycles "$first" --compute-cycles-second "$second" --output-ring-tiles 64
               --reserved-pages 17 --max-in-flight 8 --roi-slices 5 --budget-period 24 --dma-policy "$policy"
               --wait-stats "$@")
    printf '%q ' "${cmd[@]}" > "$out/command.txt"
    printf '\n' >> "$out/command.txt"
    local status=0
    PYTHONDONTWRITEBYTECODE=1 "${cmd[@]}" > "$out/simulation.log" 2>&1 || status=$?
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

case "$phase" in
    quick)
        for policy in rr earliest; do
            enqueue "slow-fast-$policy" "$policy" 800 16 performance \
                --feedback-baseline "$baseline/stats.txt" --feedback-max-period 48
        done
        ;;
    closed-loop)
        for spec in hom:16 fast-slow:800; do
            enqueue "${spec%:*}-rr" rr 16 "${spec#*:}" performance --mechanism-stats \
                --feedback-baseline "$baseline/stats.txt" --feedback-max-period 48
        done
        for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
        if (( failed )); then exit "$failed"; fi
        pids=()
        for spec in hom:16 fast-slow:800; do
            mix=${spec%:*}
            for index in 0 1; do
                enqueue "$mix-solo$index" rr 16 "${spec#*:}" performance --mechanism-stats \
                    --replay-budget "$batch/$mix-rr/run.json" --active-npus "$index"
            done
        done
        ;;
    replay)
        for mix in slow-fast fast-slow hom; do
            case "$mix" in
                slow-fast) first=800; second=16; detail=(--mechanism-trace) ;;
                fast-slow) first=16; second=800; detail=() ;;
                hom) first=16; second=16; detail=() ;;
            esac
            for policy in rr earliest; do
                enqueue "$mix-$policy" "$policy" "$first" "$second" performance \
                    --replay-budget "$reference" --mechanism-stats "${detail[@]}"
            done
            for index in 0 1; do
                enqueue "$mix-solo$index" rr "$first" "$second" performance \
                    --replay-budget "$reference" --mechanism-stats --active-npus "$index"
            done
        done
        ;;
    probe)
        for policy in rr earliest; do
            enqueue "slow-fast-$policy" "$policy" 800 16 performance \
                --replay-budget "$reference" --mechanism-stats --mechanism-trace
        done
        ;;
    calibration)
        live_reference=${2:?Expected the adaptive RR run.json path}
        for index in 0 1; do
            enqueue "slow-fast-solo$index" rr 800 16 performance \
                --replay-budget "$live_reference" --mechanism-stats --active-npus "$index"
        done
        ;;
    long)
        long=(--roi-ticks 2000000000 --roi-slices 20)
        printf '%s\n' "$batch/base" > "$batch/baseline.txt"
        enqueue base rr 800 16 cpu-only "${long[@]}"
        for policy in rr earliest; do
            enqueue "slow-fast-$policy" "$policy" 800 16 performance "${long[@]}" \
                --replay-budget "$reference" --mechanism-stats
        done
        for index in 0 1; do
            enqueue "slow-fast-solo$index" rr 800 16 performance "${long[@]}" \
                --replay-budget "$reference" --mechanism-stats --active-npus "$index"
        done
        ;;
    *) printf 'Expected quick, closed-loop, replay, probe, calibration or long\n' >&2; exit 2 ;;
esac

for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
if (( ! failed )) && [[ $phase == closed-loop ]]; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$project/mechanism_metrics.py" "$batch"
fi
exit "$failed"
