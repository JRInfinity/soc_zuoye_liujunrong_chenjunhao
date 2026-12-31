#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=${FINAL_GEM5_WORK:-$HOME/soc-final-build}
gem5=${FINAL_GEM5_BIN:-$scratch/gem5/build/RISCV/gem5.opt}
name=${1:?case name}
cores=${2:?CPU count}
npus=${3:?NPU count}
mode=${4:?performance or cpu-only}
period=${5:?budget interval in cycles}
shift 5
if [[ -n ${FINAL_SCALE_BATCH:-} ]]; then
    out="$FINAL_SCALE_BATCH/$name"
    mkdir "$out"
else
    out=$(mktemp -d "$project/runs/scale-$name.XXXXXX")
fi
printf 'run=%s\n' "$out"
python3 "$project/matrices.py" "$out/matrices.in.bin"
python3 "$project/matrices.py" "$out/matrices1.in.bin" --seed 2601213381
cmd=("$gem5" "--outdir=$out" "$project/system.py" --gem5-source "$scratch/gem5"
     --binary "$scratch/workload/pointer_chase" --binary-second "$scratch/workload/streaming"
     --cpu-count "$cores" --npu-count "$npus" --mode "$mode"
     --input "$out/matrices.in.bin" --input-second "$out/matrices1.in.bin"
     --compute-cycles 800 --compute-cycles-second 16 --output-ring-tiles 64
     --reserved-pages 17 --max-in-flight 8 --roi-slices 5 --budget-period "$period"
     --dma-policy rr --wait-stats --mechanism-stats "$@")
printf '%q ' "${cmd[@]}" > "$out/command.txt"
printf '\n' >> "$out/command.txt"
status=0
PYTHONDONTWRITEBYTECODE=1 "${cmd[@]}" > "$out/simulation.log" 2>&1 || status=$?
printf 'exit_code=%s\n' "$status" > "$out/status.txt"
tail -n 4 "$out/simulation.log"
exit "$status"
