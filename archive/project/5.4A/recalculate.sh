#!/bin/bash
# Reprocess the original snapshots in a new, isolated review directory. No simulator launch.
set -euo pipefail
cd "$(dirname "$0")"
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1 LC_ALL=C
python3 -IB verify.py --originals
python3 -IB - <<'PY'
import multiprocessing,sys,tempfile,hashlib
from pathlib import Path
p=Path('review').resolve()
sys.path.insert(0,str(p))
import audit_54a as r
assert multiprocessing.get_start_method()=='fork','use Ubuntu 22.04 WSL Python 3.10'
dest=Path(tempfile.mkdtemp(prefix='recalc-',dir=p))
print(dest,flush=True)
r.HERE=dest
r.OUT=dest/'cases'
sys.argv=['audit_54a.py','--jobs','3','--require-full']
r.main()
for name in ('independent.csv','historical.csv','low_masks.csv','prr_pd_tracks.csv'):
    assert (p/name).read_bytes()==(dest/name).read_bytes(),name
    print(hashlib.sha256((dest/name).read_bytes()).hexdigest(),name,'matched')
PY
