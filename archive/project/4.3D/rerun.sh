#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
if [[ ${1:-} == --verify-only ]]; then
  exec python3 -B verify.py
fi
bash start.sh
bash campaign.sh all --jobs "${1:-12}"
bash finish.sh
