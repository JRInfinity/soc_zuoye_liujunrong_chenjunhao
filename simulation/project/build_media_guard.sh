#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
batch=${1:-$(mktemp -d "$project/runs/media-guard.XXXXXX")}
mkdir -p -- "$batch"
batch=$(cd -- "$batch" && pwd)
scratch=$(cd -- "${FINAL_GEM5_WORK:-$HOME/soc-final-build}" && pwd)
gem5="$scratch/gem5/build/RISCV/gem5.opt"
extra="$scratch/soc_final_npu"
test -x "$gem5" && test -f "$extra/SConscript"
printf 'batch=%s\n' "$batch"

if [[ ! -s "$batch/rollback.txt" ]]; then
    backup=$(mktemp -d "$scratch/media-guard-build.XXXXXX")
    cp --reflink=auto --preserve=mode,timestamps -- "$gem5" "$backup/gem5-before.opt"
    cp -a -- "$extra" "$backup/source-before"
    printf '%s\n' "$backup" > "$batch/rollback.txt"
else
    backup=$(<"$batch/rollback.txt")
    test -x "$backup/gem5-before.opt"
fi

attempt=$(mktemp -d "$batch/build.XXXXXX")
sha256sum "$backup/gem5-before.opt" > "$attempt/original.sha256"
for source in "$project"/npu/*; do
    if ! cmp -s -- "$source" "$extra/$(basename -- "$source")"; then
        cp -- "$source" "$extra/"
    fi
done
cd -- "$scratch/gem5"
command=(scons build/RISCV/gem5.opt "EXTRAS=$extra" "-j${FINAL_BUILD_JOBS:-8}")
printf '%q ' "${command[@]}" > "$attempt/command.txt"
printf '\n' >> "$attempt/command.txt"
status=0
"${command[@]}" 2>&1 | tee "$attempt/build.log" || status=$?
printf 'exit_code=%s\n' "$status" > "$attempt/status.txt"
if (( status != 0 )); then exit "$status"; fi

built=$(mktemp -d "$backup/built.XXXXXX")
cp --reflink=auto --preserve=mode,timestamps -- "$gem5" "$built/gem5.opt"
sha256sum "$built/gem5.opt" > "$attempt/new.sha256"
printf '%s\n' "$built/gem5.opt" > "$batch/gem5.txt"
