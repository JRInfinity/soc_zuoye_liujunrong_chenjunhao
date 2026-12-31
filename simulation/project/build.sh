#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=${FINAL_GEM5_WORK:-$HOME/soc-final-build}
bash "$project/prepare_build.sh"
scratch=$(cd -- "$scratch" && pwd)
extra="$scratch/soc_final_npu"
mkdir -p "$extra" "$scratch/workload"
for source in "$project"/npu/*; do
    cp -u -- "$source" "$extra/"
done

if ! command -v riscv64-linux-gnu-as >/dev/null; then
    export PATH="$scratch/binutils/usr/bin:$PATH"
    export LD_LIBRARY_PATH="$scratch/binutils/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
for workload in pointer_chase streaming idle pipeline; do
    riscv64-linux-gnu-as -march=rv64im -mabi=lp64 -o "$scratch/workload/$workload.o" "$project/$workload.S"
    riscv64-linux-gnu-ld -m elf64lriscv -static -o "$scratch/workload/$workload" "$scratch/workload/$workload.o"
done

out=$(mktemp -d "$project/runs/build.XXXXXX")
cd "$scratch/gem5"
command=(scons build/RISCV/gem5.opt "EXTRAS=$extra" "-j${FINAL_BUILD_JOBS:-8}")
printf '%q ' "${command[@]}" | tee "$out/command.txt"
printf '\n' | tee -a "$out/command.txt"
status=0
"${command[@]}" 2>&1 | tee "$out/build.log" || status=$?
printf 'exit_code=%s\n' "$status" | tee "$out/status.txt"
exit "$status"
