#!/usr/bin/env bash
set -euo pipefail
tools=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/binutils/usr
export LD_LIBRARY_PATH="$tools/lib/x86_64-linux-gnu"
for layout in S A; do
    "$tools/bin/riscv64-linux-gnu-objdump" -d -M no-aliases "blind-$layout" > "blind-$layout.objdump.txt"
done
diff -u --label S --label A \
    <(sed -E '/FIRST_CPU3_NS$| FILE .* blind-[SA]\.o$/d' blind-S.readelf.txt) \
    <(sed -E '/FIRST_CPU3_NS$| FILE .* blind-[SA]\.o$/d' blind-A.readelf.txt) > blind-elf-layout.diff
if diff -u --label S --label A blind-S.objdump.txt blind-A.objdump.txt > blind-elf-code.diff; then
    exit 2
fi
cat blind-elf-code.diff
