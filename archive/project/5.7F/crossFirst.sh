set -eu
out="jobs/sample-$(date +%Y%m%d-%H%M%S)-$$"
python3 -B - "$out" <<'PY'
import sys,pathlib,assembleF,witnessF
cs=assembleF.mains()[:12]
witnessF.mains=assembleF.mains=lambda:cs
d=pathlib.Path(sys.argv[1]);assembleF.collect(d,True)
witnessF.runcheck(d)
PY
python3 -B featuresF.py "$out"
python3 -B compareF.py "$out"
python3 -B reviewF/compare_f.py --partial --summary "$out/summary.csv" --windows "$out/windows.csv.gz" --masks "$out/low_masks.csv" --events "$out" --output "$1" "$2" "$3"
