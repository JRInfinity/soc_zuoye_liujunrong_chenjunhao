#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"
export PYTHONDONTWRITEBYTECODE=1
if (( $# > 1 )); then
    printf 'Usage: bash %s [batch_dir]\n' "$0" >&2
    exit 2
fi
batch=${1:-$(mktemp -d "$PWD/runs/phase-reversal-stage4c-full.XXXXXXXX")}
python3 phase_reversal_stage4c_full.py "$batch" --jobs "${JOBS:-10}"
python3 phase_reversal_stage4c_full_metrics.py "$batch" --jobs "${AUDIT_JOBS:-5}" 2>&1 | tee "$batch/audit-$(date '+%Y%m%dT%H%M%S%z').log"
