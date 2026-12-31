#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
batch=${1:-$(mktemp -d "$project/runs/dram-forensics.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/dram_forensics.py" perf "$batch" --jobs "${FINAL_DRAM_PERF_JOBS:-5}" &
perf_pid=$!
trace_status=0
perf_status=0
python3 "$project/dram_forensics.py" trace "$batch" --jobs "${FINAL_DRAM_TRACE_JOBS:-4}" || trace_status=$?
if (( trace_status == 0 )); then
    python3 "$project/dram_path_metrics.py" "$batch" || trace_status=$?
fi
wait "$perf_pid" || perf_status=$?
if (( perf_status == 0 )); then
    python3 "$project/dram_forensics_metrics.py" "$batch" || perf_status=$?
fi
exit "$((trace_status || perf_status))"
