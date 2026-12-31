#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai LC_ALL=C
root=~/$(basename "$PWD")
exec 7>"$root/outer.lock"
flock -n 7
python3 -Bu seal.py check
if ! test -s freeze/probe.pass; then
  (
    flock -n 8
    python3 -Bu engineering/run_probes.py --gem5 "$(python3 -Bc 'from plan import BINARY;print(BINARY)')"
    python3 -B confirm_order.py
  ) 8>"$root/batch.lock"
fi
python3 -Bu campaign.py CD "$1"
