#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
id="jobs/phase-$1-$(date +%Y%m%d-%H%M%S)-$$"
echo "$id"
nohup setsid bash -c '
 echo $$ > "$1.pid"; date -Is > "$1.start"
 bash finalize_phase.sh "$2" "$3" "$4"
 rc=$?; echo $rc > "$1.exit"; date -Is > "$1.end"; exit $rc' _ "$id" "$1" "$2" "${3:-3}" > "$id.log" 2>&1 < /dev/null &
echo $! > "$id.leader"
