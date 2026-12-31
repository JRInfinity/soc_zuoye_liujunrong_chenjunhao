set -euo pipefail
while ! test -e jobs/regress-batch.exit; do sleep 5; done
test "$(cat jobs/regress-batch.exit)" = 0
python3 -Bu audit.py --jobs 3 $(cut -d, -f1 regress.csv | tail -n +2)
python3 -Bu recheck.py
