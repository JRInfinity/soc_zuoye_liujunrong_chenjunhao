#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
batch=${1:-$(mktemp -d "$project/runs/media-guard.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

if [[ ! -s "$batch/gem5.txt" ]]; then
    bash "$project/build_media_guard.sh" "$batch"
fi
printf 'batch=%s\n' "$batch"
python3 "$project/media_guard.py" "$batch" verify
python3 "$project/media_guard.py" "$batch" run --jobs "${FINAL_GUARD_JOBS:-8}"
python3 "$project/media_guard_metrics.py" "$batch"
