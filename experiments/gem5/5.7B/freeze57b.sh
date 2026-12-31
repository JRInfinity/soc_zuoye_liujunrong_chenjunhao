#!/usr/bin/env bash
set -euo pipefail
test ! -e mechanism.sha256
sha256sum -c protocol.sha256
sha256sum -c firmware.sha256
for x in system_activity.py activity_driver.py;do
  test ! -e "$x"
  cp engineering/"$x" .
done
sha256sum activity_control.py activity_driver.py system_activity.py engineering/activity_changes.diff engineering/controller_checks.csv engineering/interface_checks.csv MECHANISM.md screen.py design/{profile,historical}.csv >mechanism.sha256
sha256sum -c mechanism.sha256
python3 -B - <<'PY'
from archive_io import now
from pathlib import Path
import json,hashlib,time
seq=[json.loads(q) for q in Path('order.jsonl').read_text().splitlines()]
assert all(q['stage']=='regress' for q in seq)
print('anchor',len(seq),seq[-1])
Path('mechanism.lock.json').write_text(json.dumps(dict(batch='SOC57B',last_regression_event=seq[-1]['seq'],timestamp=now(),mono_ns=time.monotonic_ns(),sha256=hashlib.sha256(Path('mechanism.sha256').read_bytes()).hexdigest()),indent=2)+'\n')
PY
