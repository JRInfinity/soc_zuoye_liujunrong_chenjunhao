#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
# Sequential development dispatch, file lock in campaign.py remains mandatory.
id="jobs/dev-$(date +%Y%m%d-%H%M%S)-$$"
test -n "$1"
echo "$id"
nohup setsid bash -c 'set -euo pipefail
 echo $$ > "$1.pid"
 trap "echo ended > $1.end" EXIT
 while ! test -f "$2.exit"; do sleep 5; done
 test "$(cat "$2.exit")" = 0
 python3 -Bu campaign.py interior 12
 python3 -Bu campaign.py timing 2
 test -s b_references.csv
 python3 -Bu campaign.py B 8
 echo 0 > "$1.exit"' _ "$id" "$1" < /dev/null > "$id.log" 2>&1 &
echo "$!" > "$id.leader"
