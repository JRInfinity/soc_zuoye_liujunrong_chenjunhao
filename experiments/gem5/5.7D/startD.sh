#!/bin/bash
# First dispatch only. Do not run a second scheduler when the batch is active.
set -euo pipefail
cd "$(dirname "$0")"
for j in jobs/regression_verify-batch jobs/reg_ind-batch; do
  while ! test -e "$j.exit"; do sleep 3; done
  test "$(cat "$j.exit")" = 0
done
python3 -Bu freezeD.py
date -Iseconds
python3 -Bu dispatchD.py development 12
