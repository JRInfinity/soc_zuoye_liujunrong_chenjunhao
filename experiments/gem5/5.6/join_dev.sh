#!/usr/bin/env bash
# Atomic entry from verified A+B and development diagnostics to first frozen launch.
set -euo pipefail
cd "$(dirname "$0")"
for i in {1..150}; do test -e "$1.exit" && break; sleep 4; done
test "$(cat "$1.exit")" = 0
test ! -e freeze
python3 -B latency56.py AB
python3 -B dev_cert.py
python3 -B seal.py lock
bash launch_holdout.sh 18
