#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 - <<'PY' 2>&1 | tee -a early-audit.log
from analysis_batch import audit_one,matched_result,table
from run_probe import BATCH,plan,official
cases=[c for c in plan() if c.kind=="matched" and official(c)]
assert cases
results=[matched_result(c,audit_one(c)[0])[0] for c in cases]
table(BATCH/"early_summary.csv",results)
PY
