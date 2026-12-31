#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1
batch=$(realpath "${1:?provide the directory printed by isolated_build.sh prepare}")
stamp=$(date '+%Y%m%dT%H%M%S%z')
if [[ ! -s "$batch/gem5.txt" ]]; then
    bash phase4e/isolated_build.sh build "$batch" 2>&1 | tee "$batch/build-launch-$stamp.log"
fi
python3 phase4e/run_cases.py "$batch" probes 2>&1 | tee "$batch/reproduce-probes-$stamp.log"
python3 phase4e/run_cases.py "$batch" main 2>&1 | tee "$batch/reproduce-main-$stamp.log"
python3 phase4e/audit.py "$batch" --jobs 4 2>&1 | tee "$batch/reproduce-audit-$stamp.log"
bash phase4e/verify_sources.sh "$batch"
python3 phase4e/validate_delivery.py "$batch" | tee "$batch/reproduce-delivery-$stamp.log"
