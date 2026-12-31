#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
jobs=${1:-12}
[[ -s new_binary.txt && -s guest-mapped.elf && -s guest-probe.elf ]]
python3 -B runner_support.py extra --jobs "$jobs"
python3 -B verify_probes.py
python3 -B pulse_44b.py
bash campaign.sh "$jobs"
