#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$project"
batch=${1:-$(mktemp -d "$project/runs/media-feedback-cap.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/media_feedback_cap.py" "$batch" --jobs "${FINAL_FEEDBACK_CAP_JOBS:-10}"
python3 "$project/media_feedback_cap_metrics.py" "$batch"
