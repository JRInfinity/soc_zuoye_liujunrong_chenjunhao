#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
cd "$(dirname "$0")"
toolroot=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/binutils/usr
export LD_LIBRARY_PATH="$toolroot/lib/x86_64-linux-gnu"
original=$PWD/build-work/4.1/workload/pointer_chase
"$toolroot/bin/riscv64-linux-gnu-readelf" -lWs "$original" > guest-original-readelf.txt
"$toolroot/bin/riscv64-linux-gnu-objdump" -d "$original" > guest-original-objdump.txt
python3 -B guest_check.py
