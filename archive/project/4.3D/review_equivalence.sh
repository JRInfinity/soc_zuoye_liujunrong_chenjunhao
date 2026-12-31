#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
python3 -B - <<'PY'
from collate import compare_equivalent
from plan import BATCH, INPUTS, LIVE, frozen
from run import official
from campaign import events
from native_support import table

rows=[]
for load in INPUTS:
    for mode in LIVE[2:]:
        case=f"{load}-{mode}"
        run=official(case)
        widths={w for _,w in events(run)}
        if len(widths)==1:
            width=widths.pop()
            peer=f"{load}-{'hybrid' if width==50 else 'u'+str(width)}"
            rows.append(compare_equivalent(case,run,peer,official(peer) or frozen(peer),width))
table(BATCH/"online_equivalence_verified.csv",rows)
print(f"Equal-width online comparisons verified: {len(rows)}",flush=True)
PY
