#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$project"
batch=${1:-$(mktemp -d "$project/runs/media-phase-generalization.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/media_phase_generalization.py" "$batch" --jobs "${FINAL_PHASE_GENERALIZATION_JOBS:-10}"
python3 "$project/media_phase_capacity_bound.py" "$batch"
python3 "$project/media_phase_generalization_metrics.py" "$batch"
