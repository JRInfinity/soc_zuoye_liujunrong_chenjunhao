#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export LC_ALL=C TZ=Asia/Shanghai PYTHONPATH="$PWD:$(dirname "$PWD")" PYTHONDONTWRITEBYTECODE=1
if [ ! -f input_fingerprints.csv ]; then bash bootstrap.sh; fi
if [ ! -f regression.csv ]; then
    python3 -B run.py checks --jobs 12
    python3 -B audit_44c.py checks
fi
python3 -B run.py pilot --jobs 12
python3 -B audit_44c.py pilot
python3 -B summarize_44c.py --partial
python3 -B campaign.py "$@"

