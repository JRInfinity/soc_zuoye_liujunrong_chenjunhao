#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
python3 -B - <<'PY'
from plan import mains
from summarize import load_case,hybrid_pairs
from run import official
from audit_native import json_data
from native_support import csv_rows
all_cases=[c for c in mains() if c.mode in ('demand','hybrid','rd','rh')]
sources={c.name:load_case(c) for c in all_cases}
stops=[r for c in all_cases if c.mode=="hybrid" for r in json_data(official(c)/"control_audit.json")["hybrid"]]
hybrid_pairs(sources,stops)
print((next(iter(sources.values()))[0].parents[2]/"hybrid_comparison.csv").read_text(),end="")
PY
