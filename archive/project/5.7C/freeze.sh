#!/bin/bash
set -eo pipefail
grep -qx 'regression,7,7,522067,0,0' reviewC/regression-01/status.csv
test "$(wc -l < tables/regression.csv)" = 8
test "$(cat "${FIRST_CHECK_STATUS:-check.status}")" = 0
test ! -e sealed.json
sha256sum tables/regression.csv reviewC/regression-01/status.csv reviewC/regression-01/regression.csv > regress.pass
python3 -B firmwareC/inventory.py
python3 -B seal.py
sha256sum -c external.sha256 && sha256sum -c validation.sha256 > evidence/freeze-checked.log
