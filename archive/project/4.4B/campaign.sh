#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
jobs=${1:-12}
[[ -s regression.csv && -s functional.csv ]]
python3 -B campaign_44b.py controls --jobs "$jobs"
python3 -B campaign_44b.py pulse --jobs "$jobs"
