set -euo pipefail
while ! test -e jobs/rerun-batch.exit; do sleep 4; done
test "$(cat jobs/rerun-batch.exit)" = 0
python3 -Bu audit.py --jobs 4 $(cut -d, -f1 regress.csv | tail -n +2)
python3 -Bu recheck.py
