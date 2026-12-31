#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
batch=${1:-$(mktemp -d "$project/runs/media-order-cross.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/media_order_cross.py" "$batch" --jobs "${FINAL_ORDER_CROSS_JOBS:-10}"
python3 "$project/media_order_cross_metrics.py" "$batch"
python3 "$project/export_closed_cpu.py" "$batch/closed_export"
