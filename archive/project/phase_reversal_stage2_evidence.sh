#!/usr/bin/env bash
set -euo pipefail
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=$(cd -- "${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}" && pwd)
extra="$scratch/soc_final_npu"
source="$scratch/gem5"
printf 'gem5_source=%s\nextras=%s\n' "$source" "$extra"
git --no-optional-locks -C "$source" rev-parse HEAD
printf '\nSource files and matching installed EXTRAS copies\n'
for name in SConscript TileNpu.py dma_budget.cc dma_budget.hh tile_npu.cc tile_npu.hh dma_client.hh stream_dma.cc stream_dma.hh; do
    cmp -- "$project/npu/$name" "$extra/$name"
    sha256sum -- "$project/npu/$name" "$extra/$name"
done
printf '\nExisting compilation outputs\n'
find "$source/build/RISCV/soc_final_npu" -maxdepth 1 \( -name 'dma_budget.o' -o -name 'tile_npu.o' \) -print
printf '\nLocal SCons build options and simulator timing/SE source\n'
if command -v rg >/dev/null; then
    search=(rg -n)
else
    search=(grep -nE)
fi
"${search[@]}" -m 16 'EXTRAS|BUILDDIR|build_root' "$source/SConstruct"
"${search[@]}" 'allocateMem|allocatePhysPages|pTable->map' "$source/src/sim/mem_state.cc" "$source/src/sim/process.cc" "$source/src/sim/se_workload.cc"
printf '\nWorkload ELF headers, virtual segments and symbols\n'
for elf in "$scratch/workload/pointer_chase" "$scratch/workload/streaming"; do
    sha256sum -- "$elf"
    readelf -W -h -l -s "$elf"
done
