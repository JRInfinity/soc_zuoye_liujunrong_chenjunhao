#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai LC_ALL=C
mkdir -p jobs
stamp=$(date +%Y%m%d-%H%M%S)
file="jobs/$1-$stamp-$$"
echo "$file"
nohup setsid bash -c 'echo $$ > "$1.pid"; date -Is > "$1.start"; python3 -Bu campaign.py "$2" "$3"; rc=$?; echo $rc > "$1.exit"; date -Is > "$1.end"; exit $rc' _ "$file" "$1" "$2" > "$file.log" 2>&1 < /dev/null &
echo "$!" > "$file.leader"
