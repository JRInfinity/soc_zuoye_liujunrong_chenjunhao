#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
batch=${1:-$(mktemp -d "$project/runs/media-generalization.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/media_generalization.py" "$batch" --jobs "${FINAL_GENERALIZATION_JOBS:-10}"
for stage in screen long multi; do
    python3 "$project/media_generalization_metrics.py" "$batch" "$stage"
done
