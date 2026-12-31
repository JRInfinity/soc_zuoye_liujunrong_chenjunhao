#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
f="jobs/check-$1-$(date +%Y%m%d-%H%M%S)-$$"
echo "$f"
nohup setsid bash -c 'echo $$ > "$1.pid"; date -Is > "$1.start"; python3 -Bu wavecheck.py "$2" "$3"; rc=$?; echo $rc > "$1.exit"; date -Is > "$1.end"; exit $rc' _ "$f" "$1" "$2" < /dev/null > "$f.log" 2>&1 &
