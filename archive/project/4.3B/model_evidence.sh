#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
binary="$(cat new_binary.txt)"
gem5="$(realpath "$(dirname "$binary")/../..")"
build_parent="${gem5%/*}"
model="$build_parent/soc_final_npu"
{
echo "source commit"; git -C "$gem5" rev-parse HEAD
echo "source tree scope"; git -C "$gem5" status --short --untracked-files=no
echo "build command"; printf 'scons build/RISCV/gem5.opt EXTRAS=%s -j6\n' "$model"
sha256sum "$gem5/src/sim/eventq.hh" "$gem5/src/python/m5/event.py" "$gem5/src/mem/mem_ctrl.cc" "$gem5/src/mem/dram_interface.cc" "$gem5/src/mem/cache/cache.cc" "$model/dma_budget.cc" "$model/tile_npu.cc" "$model/stream_dma.cc"
echo "event order"
grep -nE 'CPU_Tick_Pri|Sim_Exit_Pri|Debug_Break_Pri' "$gem5/src/sim/eventq.hh"
grep -nE 'issueEvent\(|setProbeGate|probeGateSnapshot|probeMask|probeGateIdle' "$model/dma_budget.cc"
echo "memory tail and requestor interface"
grep -nE 'probeBankSnapshot|probeEvictions|probeMemorySnapshot|probeRequestors|recordProbe' "$gem5/src/mem/mem_ctrl.cc"
grep -nE 'entryTime|openRow|recordProbe' "$gem5/src/mem/dram_interface.cc" | tail -32
echo "clipped progress gap"
grep -nE 'longestNoProgress|endProgressWindow|beginProgressWindow' "$model/tile_npu.cc"
} > model_evidence.txt
