set -euo pipefail
python3 -Bu audit.py --jobs 2 I48-H0-XV2-75-Zero20 V2-H1-75-P16 V2-H1-75-P20
python3 -Bu assembleD.py --partial --out prelim/pilot1
python3 -B reviewD/compare_formal.py wave-I0-H0-75-f1193 wave-I0-H1-75-50429 wave-HEAVY-H0-9f9d9 --main prelim/pilot1/windows.csv.gz --summary prelim/pilot1/summary.csv --partial --output test-pilot-comparison01
