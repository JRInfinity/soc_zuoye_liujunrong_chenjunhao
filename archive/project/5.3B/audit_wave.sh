#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export LC_ALL=C TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
date -Is
wc -l progress.jsonl
python3 -B state.py
python3 -B banks.py
python3 -B results.py "$@"
: # Host diagnostics omitted.
: # Host diagnostics omitted.
date -Is
