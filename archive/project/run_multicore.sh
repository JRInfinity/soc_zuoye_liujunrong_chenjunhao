#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}
gem5=${FINAL_GEM5_BIN:-$scratch/gem5/build/RISCV/gem5.opt}
stage=${1:-single}
case "$stage" in
    single) cases=(base light cap8 cap4 cap2 swap-base swap-light swap-cap8 swap-cap4 swap-cap2) ;;
    dual) cases=(functional-fixed functional-earliest-delayed base fixed-sim earliest-sim
                 fixed-stagger earliest-stagger feedback-sim feedback-stagger) ;;
    dual-functional) cases=(functional-fixed functional-rr functional-earliest-delayed) ;;
    *) printf 'Unknown multicore stage %s\n' "$stage" >&2; exit 2 ;;
esac
batch=$(mktemp -d "$project/runs/multicore-$stage.XXXXXX")
printf 'batch=%s\n' "$batch"

for case_name in "${cases[@]}"; do
    workers=(pointer_chase streaming)
    scenario=$case_name
    if [[ $case_name == swap-* ]]; then
        workers=(streaming pointer_chase)
        scenario=${case_name#swap-}
    fi
    mode=performance
    compute=16
    cap=8
    ring=64
    delay=0
    case "$scenario" in
        base) mode=cpu-only ;;
        light) compute=1000; ring=2 ;;
        cap*) cap=${scenario#cap} ;;
        functional-*) mode=functional; compute=1000; ring=2 ;;
    esac

    out="$batch/$case_name"
    mkdir "$out"
    python3 "$project/matrices.py" "$out/matrices.in.bin"
    extra=()
    if [[ $stage == dual* ]]; then
        python3 "$project/matrices.py" "$out/matrices1.in.bin" --seed 2601213381
        extra=(--input-second "$out/matrices1.in.bin" --budget-period 8)
        case "$scenario" in
            *earliest*|feedback-*) extra+=(--dma-policy earliest) ;;
            functional-rr) extra+=(--dma-policy rr) ;;
        esac
        case "$scenario" in
            *-delayed) delay=2500 ;;
            *-stagger) extra+=(--stagger-slices 1) ;;
        esac
        if [[ $scenario == feedback-* ]]; then
            extra+=(--feedback-baseline "$batch/base/stats.txt")
        fi
    fi
    command=("$gem5" "--outdir=$out" "$project/system.py" --gem5-source "$scratch/gem5"
             --binary "$scratch/workload/${workers[0]}" --binary-second "$scratch/workload/${workers[1]}"
             --mode "$mode" --input "$out/matrices.in.bin" --compute-cycles "$compute"
             --output-ring-tiles "$ring" --reserved-pages 17 --max-in-flight "$cap" --roi-slices 5
             --delay-x1-cycles "$delay" "${extra[@]}")
    printf '%q ' "${command[@]}" | tee "$out/command.txt"
    printf '\n' | tee -a "$out/command.txt"
    status=0
    PYTHONUNBUFFERED=1 "${command[@]}" 2>&1 | tee "$out/simulation.log" || status=$?
    printf 'exit_code=%s\n' "$status" | tee "$out/status.txt"
    if (( status != 0 )); then exit "$status"; fi
    if [[ $mode == functional ]]; then
        PYTHONDONTWRITEBYTECODE=1 python3 "$project/multicore_metrics.py" --functional "$out"
    fi
done
if [[ $stage != dual-functional ]]; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$project/multicore_metrics.py" "$batch"
fi
