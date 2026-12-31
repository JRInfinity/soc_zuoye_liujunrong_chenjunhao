#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export PYTHONDONTWRITEBYTECODE=1
if (( $# > 1 )); then
    printf 'Usage: bash %s [batch_dir]\n' "$0" >&2
    exit 2
fi
batch=${1:-$(mktemp -d "$PWD/runs/phase-reversal-stage3b.XXXXXXXX")}
stamp=$(date '+%Y%m%dT%H%M%S%z')
python3 phase_reversal_stage3b.py "$batch" --jobs "${JOBS:-8}" 2>&1 | tee "$batch/execute-$stamp.log"
python3 phase_reversal_stage3b_metrics.py "$batch" --jobs "${AUDIT_JOBS:-4}" 2>&1 | tee "$batch/audit-$stamp.log"
python3 plot_phase_reversal_stage3b.py "$batch"
