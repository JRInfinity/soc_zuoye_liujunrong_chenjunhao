#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai LC_ALL=C
f="jobs/holdout-$(date +%Y%m%d-%H%M%S)-$$"
echo "$f"
nohup setsid bash -c 'echo $$ > "$1.pid"; date -Is > "$1.start"; bash holdout.sh "$2"; rc=$?; echo $rc > "$1.exit"; date -Is > "$1.end"; exit $rc' _ "$f" "${1:-18}" < /dev/null > "$f.log" 2>&1 &
echo "$!" > "$f.leader"
