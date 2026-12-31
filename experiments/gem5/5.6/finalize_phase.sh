#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
# One-shot join on a particular reader process. Never launches gem5.
echo "$@"
for i in {1..1200}; do test -e "$2.exit" && break; sleep 6; done
test "$(cat "$2.exit")" = 0
exec 8>~/$(basename "$PWD")/review.lock
flock 8
python3 -Bu review/audit56.py --groups "$1" --jobs "$3"
python3 -Bu assemble.py "$1"
python3 -B latency56.py "$1"
python3 -B transfer56.py "$1"
date -Is
