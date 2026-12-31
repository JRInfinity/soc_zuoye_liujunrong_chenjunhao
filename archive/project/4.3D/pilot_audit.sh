#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
python3 -B -c 'from campaign import inspect_case; from plan import mains; print(inspect_case(next(c for c in mains() if c.name=="D5-u20")))'
pwd
