#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 -u audit_probe.py --stage quick --jobs 1
python3 -u run_probe.py smoke --jobs 5 2>&1 | tee smoke-launch.log
python3 -u audit_probe.py --stage smoke --jobs 4 2>&1 | tee smoke-audit.log
python3 -u run_probe.py regression --jobs 2 2>&1 | tee regression-launch.log &
left=$!
python3 -u run_probe.py pulse --jobs 7 2>&1 | tee pulse-launch.log &
right=$!
wait "$left"
wait "$right"
python3 -u audit_probe.py --stage all --jobs 4 2>&1 | tee final-audit.log
