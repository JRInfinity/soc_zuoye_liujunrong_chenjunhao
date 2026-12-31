#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
f=jobs/anchor-batch.exit
while ! test -f "$f"; do sleep 8; done
test "$(cat "$f")" = 0
python3 -Bu audit.py --jobs 4
python3 -B - <<'PY'
from plan import *
from run import official
for c in mains()[:6]:
    r=json.loads((BATCH/'analysis'/c.name/official(c).name/'regression.json').read_text())
    print(r)
    assert r['differences']==0 and r['snapshots']==401 and r['native_segments']==400
PY
date -Is > anchor.pass
bash worker.sh rest python3 -Bu batch.py rest
