#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai LC_ALL=C
file="jobs/supervise-$(date +%Y%m%d-%H%M%S)-$$"
echo "$file"
nohup setsid bash -c 'echo $$ > "$1.pid"; date -Is > "$1.start"; python3 -Bu supervise.py "$2"; rc=$?; echo $rc > "$1.exit"; date -Is > "$1.end"; exit $rc' _ "$file" "$1" > "$file.log" 2>&1 < /dev/null &
