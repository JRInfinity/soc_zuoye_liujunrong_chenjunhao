set -eu
out="jobs/mid-$(date +%Y%m%d-%H%M%S)-$$"
python3 -B - "$out" <<'PY'
import sys,pathlib,assembleF,witnessF
cs=assembleF.mains()[:72]
witnessF.mains=assembleF.mains=lambda:cs
d=pathlib.Path(sys.argv[1]);assembleF.collect(d,True)
witnessF.runcheck(d)
PY
python3 -B featuresF.py "$out"
python3 -B compareF.py "$out"
python3 -B - "$out" <<'PY'
import offlineF as o,sys
d=o.Path(sys.argv[1])
o.scores(o.keyed(d/'summary.csv'),o.keyed(d/'low_masks.csv'),[d/'windows.csv.gz'])
PY
python3 -B reviewF/compare_f.py --partial --summary "$out/summary.csv" --windows "$out/windows.csv.gz" --masks "$out/low_masks.csv" --events "$out" --output "$1" $(find reviewF -maxdepth 1 -type d -name "wave-*" -printf "%f\n" |grep -E 'XT275|XL36|XV5')
