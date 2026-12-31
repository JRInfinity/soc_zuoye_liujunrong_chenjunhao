#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai LC_ALL=C
case "${1:-status}" in
 status) python3 -B state.py;;
 verify) python3 -B verify.py;;
 resume)
   sha256sum -c frozen_inputs.sha256
   python3 -B state.py
   # campaign.py holds the only exclusive Linux flock for both the pilot and all subsequent groups.
   bash launch.sh all "${2:-12}";;
 *) echo "usage: bash reproduce.sh status | verify | resume [1..12]"; exit 2;;
esac
