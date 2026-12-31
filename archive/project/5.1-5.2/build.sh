#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1
batch=$(pwd -P)
root=$(cat build_root.txt)
[[ "$root" == "$PWD/build-work/$(basename "$batch")" && "$root" == "$(realpath "$root")" ]]
reserve=$((55*1024**3))
[[ $(df -PB1 . | awk 'NR==2 {print $4}') -ge $reserve ]]
[[ $(df -PB1 "." | awk 'NR==2 {print $4}') -ge $reserve ]]
attempt=$(mktemp -d "$batch/build.XXXXXXXX")
date -Iseconds > "$attempt/started.txt"
log="$root/$(basename "$attempt").log"
rc=0
(
  set -e
  test -e "$batch/patched.ok" || exit 2
  cd "$root/gem5"
  command=(scons build/RISCV/gem5.opt "EXTRAS=$root/soc_final_npu" -j6)
  printf '%q ' "${command[@]}" > "$attempt/command.txt"
  printf '\n' >> "$attempt/command.txt"
  "${command[@]}"
) > "$log" 2>&1 || rc=$?
cp -- "$log" "$attempt/build.log"
date -Iseconds > "$attempt/ended.txt"
printf '%s\n' "$rc" > "$attempt/exit.txt"
sha256sum -c "$batch/original.before.sha256" > "$attempt/original_check.txt"
if (( rc )); then tail -70 "$log"; exit "$rc"; fi
binary="$root/gem5/build/RISCV/gem5.opt"
sha256sum "$binary" > "$attempt/gem5.sha256"
"$binary" --build-info > "$attempt/gem5-build-info.txt"
python3 "$batch/../phase4c_part1/check_isolation.py" $PWD/build-work/4.4B "$root" > "$attempt/isolation-after.txt"
printf '%s\n' "$binary" > "$batch/new_binary.txt"
printf 'build=%s binary=%s\n' "$attempt" "$binary"
