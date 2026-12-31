#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
f="jobs/independent-$1-$(date +%Y%m%d-%H%M%S)-$$"
echo "$f"
nohup setsid bash -c 'echo $$ > "$1.pid"; date -Is > "$1.start"; python3 -Bu review/audit56.py --groups "$2" --jobs "$3" ${4:-}; rc=$?; echo $rc > "$1.exit"; date -Is > "$1.end"; exit $rc' _ "$f" "$1" "$2" "${3:-}" < /dev/null > "$f.log" 2>&1 &
