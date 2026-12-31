#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 - <<'PY'
from audit_probe import pulse_rows
from run_probe import plan, official
for case in plan():
    if case.kind!="pulse":
        continue
    path=official(case)
    if not path:
        continue
    rows=pulse_rows(case,path)[0]
    phases=["compute","stream"]
    for phase in phases:
        group=[r for r in rows if r["phase"]==phase]
        print(case.name,phase,"pulses",len(group),
              "blocked",sum(r["blocked0"]+r["blocked1"] for r in group),
              "borrowed",sum(r["borrowed0"]+r["borrowed1"] for r in group),
              "idle",sum(r["gate_idle"] for r in group),
              "late",sum(r[f"npu{i}_censor"]==1 for r in group for i in (0,1)),
              "max_ps",max([r[f"npu{i}_drain_ps"] for r in group for i in (0,1)
                             if r[f"npu{i}_drain_ps"]!=""],default=""))
PY
