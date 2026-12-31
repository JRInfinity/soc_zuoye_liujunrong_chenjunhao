#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
f="jobs/$1-$(date +%Y%m%d-%H%M%S)-$$"
shift
echo "$f"
printf '%q ' "$@" > "$f.command"
nohup setsid bash -c 'p=$1; shift; echo $$ > "$p.pid"; date -Is > "$p.start"; "$@"; rc=$?; echo $rc > "$p.exit"; date -Is > "$p.end"; exit $rc' _ "$f" "$@" < /dev/null > "$f.log" 2>&1 &
echo "$!" > "$f.leader"
