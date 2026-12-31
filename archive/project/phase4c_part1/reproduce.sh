#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PYTHONPATH="$PWD"
export PYTHONDONTWRITEBYTECODE=1
batch=${1:?pass an isolated batch created by isolated_build.sh prepare}
bash phase4c_part1/isolated_build.sh build "$batch"
python3 phase4c_part1/run_cases.py "$batch" old --jobs 4
python3 phase4c_part1/run_cases.py "$batch" new --jobs 6
python3 phase4c_part1/audit.py "$batch"
python3 phase4c_part1/export_diff.py "$batch"
bash phase4c_part1/isolated_build.sh verify-original "$batch"
