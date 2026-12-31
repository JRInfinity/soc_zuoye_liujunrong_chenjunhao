#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=${FINAL_GEM5_WORK:-$HOME/soc-final-build}
batch=
if [[ ${1:-} == --interference ]]; then
    shift
    if (( $# != 0 )); then
        printf 'Use --interference without case names to run the full batch.\n' >&2
        exit 2
    fi
    batch=$(mktemp -d "$project/runs/interference.XXXXXX")
    set -- chase-base stream-base chase-original stream-original \
        chase-dense-reuse stream-dense-reuse chase-dense-ring stream-dense-ring \
        chase-dense-ring-limit2 stream-dense-ring-limit2
fi
if (( $# == 0 )); then
    set -- functional-normal functional-delayed cpu-only performance-normal performance-delayed
fi

for case_name in "$@"; do
    delay=0
    workload=pointer_chase
    model_args=()
    case "$case_name" in
        functional-normal) mode=functional ;;
        functional-delayed) mode=functional; delay=2500 ;;
        cpu-only) mode=cpu-only ;;
        performance-normal) mode=performance ;;
        performance-delayed) mode=performance; delay=2500 ;;
        chase-*|stream-*)
            mode=performance
            compute=16
            ring=2
            max_in_flight=8
            if [[ $case_name == stream-* ]]; then workload=streaming; fi
            case "${case_name#*-}" in
                base) mode=cpu-only; compute=1000 ;;
                original) compute=1000 ;;
                dense-reuse) ;;
                dense-ring) ring=64 ;;
                dense-ring-limit2) ring=64; max_in_flight=2 ;;
                *) printf 'Unknown case %s\n' "$case_name" >&2; exit 2 ;;
            esac
            model_args=(--reserved-pages 17 --roi-slices 5 --compute-cycles "$compute"
                        --output-ring-tiles "$ring" --max-in-flight "$max_in_flight")
            ;;
        *) printf 'Unknown case %s\n' "$case_name" >&2; exit 2 ;;
    esac
    out=$(mktemp -d "${batch:-$project/runs}/$case_name.XXXXXX")
    python3 "$project/matrices.py" "$out/matrices.in.bin"
    command=("$scratch/gem5/build/RISCV/gem5.opt" "--outdir=$out" "$project/system.py"
             --gem5-source "$scratch/gem5" --binary "$scratch/workload/$workload"
             --mode "$mode" --delay-x1-cycles "$delay" --input "$out/matrices.in.bin"
             "${model_args[@]}")
    printf '%q ' "${command[@]}" | tee "$out/command.txt"
    printf '\n' | tee -a "$out/command.txt"
    status=0
    PYTHONUNBUFFERED=1 "${command[@]}" 2>&1 | tee "$out/simulation.log" || status=$?
    printf 'exit_code=%s\n' "$status" | tee "$out/status.txt"
    if (( status != 0 )); then exit "$status"; fi
    PYTHONDONTWRITEBYTECODE=1 python3 "$project/check_run.py" "$out" "$case_name" 2>&1 | tee "$out/checks.log"
done
if [[ -n $batch ]]; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$project/diagnose.py" "$batch"
fi
