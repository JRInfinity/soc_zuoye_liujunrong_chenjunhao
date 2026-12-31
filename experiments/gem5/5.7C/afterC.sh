#!/bin/bash
# A finite join on this batch's three workers; no launches.
set -euo pipefail
cd "$(dirname "$0")"
for name in validation-batch wavewatch3-batch tracewatch2-batch;do
  file="jobs/$name.exit"
  while ! test -s "$file"; do
    test "$SECONDS" -lt 2000
    sleep 10
  done
  test "$(cat "$file")" = 0
  echo "$name successful" "$(date -Is)"
done
bash finishC.sh
python3 -Bu receiptsC.py
python3 -B chartC.py
