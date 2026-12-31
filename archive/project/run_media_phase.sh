#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
batch=${1:-$(mktemp -d "$project/runs/media-phase.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/media_phase.py" "$batch" --jobs "${FINAL_PHASE_JOBS:-8}"
python3 "$project/media_phase_metrics.py" "$batch"
