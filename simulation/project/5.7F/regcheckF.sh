set -euo pipefail
while ! test -e "${REGRESSION_STATUS:-regression.status}"; do sleep 5; done
test "$(cat "${REGRESSION_STATUS:-regression.status}")" = 0
python3 -Bu audit.py --jobs 3 $(cut -d, -f1 regress.csv | tail -n +2)
python3 -Bu recheck.py
