#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
if [ "${1:-}" = "--verify-only" ]; then
    exec python3 -B verify.py
fi
if [ ! -f native_preflight.csv ]; then
    bash bootstrap.sh
    bash preverify.sh
fi
bash start_controls.sh
bash verify_development.sh
bash campaign.sh --jobs 11
bash finish.sh
