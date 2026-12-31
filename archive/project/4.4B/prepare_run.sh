#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
cd "$(dirname "$0")"
python3 -B prepare.py
python3 -B build_pointer.py
root=$(cat build_root.txt)
tools=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/binutils/usr/bin
export LD_LIBRARY_PATH=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/binutils/usr/lib/x86_64-linux-gnu
mkdir -p -- "$root/workload"
set -x
for kind in mapped probe; do
  "$tools/riscv64-linux-gnu-as" -march=rv64im -mabi=lp64 -o "$root/workload/$kind.o" "${kind}_pointer_chase.S"
  "$tools/riscv64-linux-gnu-ld" -m elf64lriscv -static -o "$root/workload/$kind" "$root/workload/$kind.o"
  "$tools/riscv64-linux-gnu-readelf" -lWs "$root/workload/$kind" > "guest-$kind-readelf.txt"
  "$tools/riscv64-linux-gnu-objdump" -d "$root/workload/$kind" > "guest-$kind-objdump.txt"
  cp -- "$root/workload/$kind" "guest-$kind.elf"
done
sha256sum guest-*.elf "$root"/workload/{mapped,probe} > guest.sha256
