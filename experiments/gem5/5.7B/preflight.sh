set -euo pipefail
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
mkdir "$HOME/$(basename "$PWD")"
python3 -B plan.py
sha256sum PROTOCOL.md cases.csv plan.py batch57b.py worker.sh archive_io.py run.py bank_control.py direction_driver.py system_direction.py single_address_layout.py address_layout.py single_schedule.py schedule.py probe_reference.py upstream/calibration.csv firmware.sha256 > protocol.sha256
python3 -B firmware/check_elf.py > logs/elf.json
sha256sum -c firmware.sha256
bash worker.sh regress python3 -Bu batch57b.py regress 8
