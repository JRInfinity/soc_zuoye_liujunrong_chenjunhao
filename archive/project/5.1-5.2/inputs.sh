#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export LC_ALL=C TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
d=$(cat build_root.txt)
old=$PWD/build-work/4.4C
v=$PWD/build-work/4.2V
mkdir -p "$d/inputs" inputs
cp -p "$old/inputs/e/"pointer-{O,SH} "$v/inputs/blind-"{A,S} "$d/inputs/"
cp -p "../$(basename "$v")/blind_dynamic.S" inputs/
cp -p "../$(basename "$old")/seed_fingerprints.csv" inputs/
cp -p "../$(basename "$old")/seeds/e/"*.S inputs/
u=$PWD/build-work/soc-final-build/binutils/usr
export LD_LIBRARY_PATH="$u/lib/x86_64-linux-gnu"
set -x
for n in 100 500; do
   f="$d/inputs/blind-S$n"
   "$u/bin/riscv64-linux-gnu-as" -march=rv64im -mabi=lp64 --defsym EPOCH_NS=25000000 --defsym PHASE_NS=$((1000*n)) --defsym FIRST_CPU1_NS=50000 --defsym FIRST_CPU3_NS=50000 -o "$f.o" "$PWD/inputs/blind_dynamic.S"
   "$u/bin/riscv64-linux-gnu-ld" -m elf64lriscv -static -o "$f" "$f.o"
   "$u/bin/riscv64-linux-gnu-objdump" -d "$f" > "inputs/disassembly-$n.txt"
   "$u/bin/riscv64-linux-gnu-readelf" -al "$f" > "inputs/readelf-$n.txt"
done
cmp "$d/inputs/blind-S" "$d/inputs/blind-S500" || "$u/bin/riscv64-linux-gnu-objcopy" -O binary "$d/inputs/blind-S" "$d/inputs/original.bin"
if test -e "$d/inputs/original.bin"; then
 "$u/bin/riscv64-linux-gnu-objcopy" -O binary "$d/inputs/blind-S500" "$d/inputs/test.bin"
 cmp "$d/inputs/"{original,test}.bin
fi
cp -p "$d/inputs/"* inputs/
sha256sum inputs/* > inputs.sha256
sha256sum "$d/inputs/"* > inputs-portable.sha256
grep -q '^869849966c3b8989e139f75c972f1cc9d9fa660119f6b516331c912dd57e9367 ' inputs-portable.sha256
grep -q '^80d62e1a1ce7ac14adf0b77d10340c31383651496d251d3835246634c6d11f67 ' inputs-portable.sha256
sha256sum -c ../4.4C/gem5-binary.sha256
echo INPUTS_OK
