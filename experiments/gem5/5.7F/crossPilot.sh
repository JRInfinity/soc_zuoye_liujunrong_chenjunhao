set -eu
p=jobs/partial-batch
python3 -B - "$p" <<'PY'
import sys,pathlib,witnessF
cs=[c for c in witnessF.mains() if c.input=='K44-H0-XT275-H1-75']
witnessF.mains=lambda:cs
witnessF.runcheck(pathlib.Path(sys.argv[1]))
PY
python3 -B reviewF/compare_f.py --partial --summary "$p/summary.csv" --windows "$p/windows.csv.gz" --masks "$p/low_masks.csv" --events "$p" --output "$1" wave-K44-H0-XT275-H1-75-5805c
