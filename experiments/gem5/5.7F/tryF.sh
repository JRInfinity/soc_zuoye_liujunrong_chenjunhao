set -euo pipefail
out="jobs/partial-$(date +%Y%m%d-%H%M%S)-$$"
python3 -Bu assembleF.py --partial --out "$out"
python3 -Bu - "$out" <<'PY'
import offlineF as o,sys
from witnessF import *
d=Path(sys.argv[1])
s=o.keyed(d/'summary.csv')
o.scores(s,o.keyed(d/'low_masks.csv'),[d/'windows.csv.gz'])
for c in mains():
    if c.name in s and c.role=='Multi12':
        obs=observed(c)
        print(c.name,len(obs),len(spans(c,obs)))
PY
