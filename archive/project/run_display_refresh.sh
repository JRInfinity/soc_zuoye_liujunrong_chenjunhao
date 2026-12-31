#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$project"
batch=${1:-$(mktemp -d "$project/runs/display-refresh.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/display_refresh_replay.py" "$batch"
python3 "$project/display_refresh_phase_export.py" "$batch"
python3 "$project/display_refresh_metrics.py" "$batch"
