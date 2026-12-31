#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd -- "${1:?Expected experiment root}" && pwd)
reference=${2:?Expected audited 17 ms CPU-only reference used for 90 Hz}
export FINAL_SCALE_BATCH="$root/long" PYTHONDONTWRITEBYTECODE=1
short="$root/base-f30"
common=(--streams isp,display --stream-fps 30 --roi-ticks 33400000000 --roi-slices 334 --progress-stats)

simulate() {
    local name=$1
    shift
    if [[ -s "$FINAL_SCALE_BATCH/$name/status.txt" ]] &&
       grep -qx 'exit_code=0' "$FINAL_SCALE_BATCH/$name/status.txt"; then
        return
    fi
    bash "$project/run_scale.sh" "$name" 4 2 "$@" "${common[@]}"
}

simulate base-f30 cpu-only 24 &
base_pid=$!
if [[ ${FINAL_BOUNDARY_WAIT_COUNT:-0} -gt 0 ]]; then
    until [[ $(awk -F, '$6=="complete"{n++} END{print n+0}' "$FINAL_SCALE_BATCH/results.csv") \
             -ge $FINAL_BOUNDARY_WAIT_COUNT ]]; do
        sleep 10
    done
fi

pids=()
for policy in rr rt slack slack-npu-rr; do
    simulate "f30-c16-$policy" performance 24 --compute-cycles 16 --compute-cycles-second 16 \
        --dma-policy "$policy" --dma-service 4us --feedback-baseline "$short/stats.txt" --feedback-max-period 96 &
    pids+=("$!")
done
failed=0
wait "$base_pid" || failed=1
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
((failed == 0))
python3 "$project/media_boundary.py" "$root" long --extra-point 30,16 --reference-base "$reference" --jobs 4
python3 "$project/media_boundary.py" "$root" verify
PYTHONPATH=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/plot-deps${PYTHONPATH:+:$PYTHONPATH} \
    python3 "$project/media_boundary_report.py" "$root"
