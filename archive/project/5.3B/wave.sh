#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
expected=$1
python3 -B wait_wave.py "$expected" 360
n=$(find analysis -name audit.json | wc -l)
(( n >= expected ))
if [ "$expected" -lt 51 ];then
    bash step.sh wave-"$expected" bash audit_wave.sh --partial
    dest=checkpoints/audit-"$expected"
    mkdir "$dest"
    cp partial-*.csv "$dest"/
else
    bash step.sh final-metrics bash audit_wave.sh
fi
bash step.sh review-"$expected" python3 -Bu review/audit_53b.py --jobs 3
