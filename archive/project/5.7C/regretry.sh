#!/bin/bash
set -euo pipefail
old="../5.7B"
mkdir -p "$PWD/build-work/$(basename "$PWD")"
( cd "$old"; sha256sum -c protocol.sha256 firmware.sha256 mechanism.sha256; echo '5da9ece7b97f4082c80c544cc5ac408628970de4c317971421ffe4541e005861  delivery/test-batch/SOC57B-repro.zip' | sha256sum -c - ) > evidence/old-check.txt
for x in activity_driver.py activity_control.py system_activity.py bank_control.py direction_driver.py system_direction.py single_address_layout.py single_schedule.py address_layout.py schedule.py probe_reference.py upstream/calibration.csv; do cmp "$old/$x" "$x"; done
sha256sum -c firmware.sha256
test -f regress.csv
sha256sum REGRESSION.md regress.csv regstart.sh batchC.py plan.py run.py worker.sh archive_io.py bank_control.py activity_control.py activity_driver.py system_activity.py direction_driver.py system_direction.py single_address_layout.py address_layout.py single_schedule.py schedule.py probe_reference.py upstream/calibration.csv firmware.sha256 > regression.sha256
exec python3 -Bu batchC.py regress 7
