#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"
export PYTHONDONTWRITEBYTECODE=1
if (( $# > 1 )); then
    printf 'Usage: bash %s [batch_dir]\n' "$0" >&2
    exit 2
fi
batch=${1:-$(mktemp -d "$PWD/runs/phase-reversal-common-warmup.XXXXXXXX")}
python3 phase_reversal_common_warmup.py "$batch" --jobs "${JOBS:-9}"
python3 phase_reversal_common_warmup_metrics.py "$batch" 2>&1 | tee "$batch/audit-$(date '+%Y%m%dT%H%M%S%z').log"
