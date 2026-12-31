#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 - <<'PY'
from audit_probe import pulse_rows
from run_probe import plan, official
for c in plan():
    if c.kind == "smoke":
        r = official(c)
        if r:
            for p in pulse_rows(c,r)[0]:
                print(c.name, {k:p[k] for k in ("blocked0","blocked1","borrowed0","borrowed1","gate_idle",
                                                "npu0_drain_ps","npu1_drain_ps","npu0_censor","npu1_censor")})
PY
