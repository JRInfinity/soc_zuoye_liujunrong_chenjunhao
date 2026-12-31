#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
python3 -B run.py case --case cS75-c3p8 --jobs 1
python3 -B - <<'PY'
from audit_stage import inspect
from plan import mains
inspect(next(c for c in mains() if c.name=="cS75-c3p8"))
PY
