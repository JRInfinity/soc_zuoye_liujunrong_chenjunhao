#!/bin/bash
# One foreground invocation per review-approved regression, outside the original workspace.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
guard=$1
test -f "$guard.pid"
until test -e "$guard.exit";do
  kill -0 "$(cat "$guard.pid")" || { echo "reviewer stopped before completion"; exit 1; }
  if ((SECONDS>3600));then echo timeout; exit 1;fi
  sleep 8
done
test "$(cat "$guard.exit")" = 0
test -s regress.pass
cat regress.pass
test ! -e jobs/mechanism.lock
set -o noclobber
printf '%d\n' $$ > jobs/mechanism.lock
sha256sum -c mechanism.sha256
df -h . .
free -m
date -Is
bash worker.sh mechanism python3 -Bu batch57b.py mechanism 10
bash worker.sh waveaudit python3 -Bu liveaudit.py
