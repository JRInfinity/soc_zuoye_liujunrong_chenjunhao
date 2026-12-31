#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")"
export PYTHONDONTWRITEBYTECODE=1
if (( $# > 1 )); then
    printf 'Usage: bash %s [batch_dir]\n' "$0" >&2
    exit 2
fi
batch=${1:-$(mktemp -d "$PWD/runs/phase-reversal-stage2.XXXXXXXX")}
python3 phase_reversal_stage2.py "$batch"
stamp=$(date '+%Y%m%dT%H%M%S%z')
bash phase_reversal_stage2_evidence.sh 2>&1 | tee "$batch/build-and-elf-$stamp.txt"
python3 phase_reversal_stage2_metrics.py "$batch" 2>&1 | tee "$batch/audit-$stamp.log"
