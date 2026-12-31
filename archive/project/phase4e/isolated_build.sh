#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C PYTHONDONTWRITEBYTECODE=1
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
accepted=$PWD/build-work/phase-reversal-stage4c-p1.public
previous=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}
accepted_sha=8821865f9603f188e1322e1d815bf7b9a1f47430f336f986fba8da8f16832816
old_sha=87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e

fingerprint() {
    sha256sum "$accepted/gem5/build/RISCV/gem5.opt" "$previous/media-guard-build.public/built.public/gem5.opt" \
        "$previous/gem5/build/RISCV/gem5.opt" "$accepted/gem5/SConstruct" "$previous/gem5/SConstruct" \
        "$accepted/soc_final_npu/"* "$previous/soc_final_npu/"* "$previous/workload/"{pointer_chase,streaming,idle} \
        "$project/phase4c_part1/npu/"* "$project/phase4c_part1/system_phase4c.py" \
        "$project/runs/phase-reversal-stage4c-full.public/system_stage4c_full.py"
}

prepare() {
    local batch=$1 isolated
    [[ $(df -PB1 "." | awk 'NR==2 {print $4}') -ge 34359738368 ]]
    [[ $(df -PB1 "$project" | awk 'NR==2 {print $4}') -ge "$((16 * 1024 * 1024 * 1024))" ]]
    printf '%s  %s\n' "$accepted_sha" "$accepted/gem5/build/RISCV/gem5.opt" \
        "$old_sha" "$previous/media-guard-build.public/built.public/gem5.opt" | sha256sum -c -
    isolated=$(mktemp -d "$PWD/build-work/phase-reversal-stage4e.XXXXXXXX")
    [[ $(realpath "$isolated") == "$isolated" ]]
    printf '%s\n' "$isolated" > "$batch/isolated_root.txt"
    {
        date -Iseconds
        echo Linux
        : # Host diagnostics omitted.
        : # Host diagnostics omitted.
        nproc
        du -sh "$accepted/gem5" "$accepted/soc_final_npu"
        git --no-optional-locks -C "$accepted/gem5" rev-parse HEAD
        git --no-optional-locks -C "$accepted/gem5" status --short
    } > "$batch/host.txt"
    fingerprint > "$batch/original.before.sha256"
    mkdir -p "$batch/source-before/npu"
    cp "$project/phase4c_part1/npu/"* "$batch/source-before/npu/"
    cp "$project/phase4c_part1/system_phase4c.py" "$batch/source-before/system_phase4c.py"
    cp "$project/runs/phase-reversal-stage4c-full.public/system_stage4c_full.py" "$batch/source-before/system_stage4c_full.py"
    printf 'rsync -a -- %q %q\n' "$accepted/gem5/" "$isolated/gem5/" "$accepted/soc_final_npu/" "$isolated/soc_final_npu/" > "$batch/copy_commands.txt"
    rsync -a -- "$accepted/gem5/" "$isolated/gem5/"
    rsync -a -- "$accepted/soc_final_npu/" "$isolated/soc_final_npu/"
    python3 "$project/phase4c_part1/check_isolation.py" "$accepted" "$isolated" | tee "$batch/isolation-before.txt"
    python3 "$project/phase4c_part1/check_isolation.py" "$previous" "$isolated" | tee -a "$batch/isolation-before.txt"
    find "$isolated/gem5" "$isolated/soc_final_npu" -type f -links +1 -print > "$batch/copied_hardlinks.txt"
    [[ ! -s "$batch/copied_hardlinks.txt" ]]
    diff -rq "$isolated/soc_final_npu" "$batch/source-before/npu"
    printf 'isolated=%s\n' "$isolated"
}

build() {
    local batch=$1 isolated attempt log rc=0 jobs=${JOBS:-6}
    isolated=$(<"$batch/isolated_root.txt")
    [[ "$isolated" == $PWD/build-work/phase-reversal-stage4e.* && $(realpath "$isolated") == "$isolated" && $jobs =~ ^[1-6]$ ]]
    python3 "$project/phase4c_part1/check_isolation.py" "$accepted" "$isolated" > "$batch/isolation-prebuild.txt"
    mkdir -p "$batch/source-after/npu"
    for source in "$project"/phase4e/npu/*; do
        cp -- "$source" "$batch/source-after/npu/"
        cp -- "$source" "$isolated/soc_final_npu/"
    done
    cp "$project/phase4e/system_stage4e.py" "$batch/source-after/"
    attempt=$(mktemp -d "$batch/build.XXXXXXXX")
    log=$(mktemp "$isolated/build-log.XXXXXXXX")
    cd "$isolated/gem5"
    local command=(scons build/RISCV/gem5.opt "EXTRAS=$isolated/soc_final_npu" "-j$jobs")
    printf '%s\n' "$log" > "$attempt/local_log.txt"
    pwd -P > "$attempt/cwd.txt"
    printf '%q ' "${command[@]}" > "$attempt/command.txt"
    printf '\n' >> "$attempt/command.txt"
    date -Iseconds > "$attempt/started.txt"
    printf 'attempt=%s\nlocal_log=%s\n' "$attempt" "$log"
    "${command[@]}" > "$log" 2>&1 || rc=$?
    cp -- "$log" "$attempt/build.log"
    date -Iseconds > "$attempt/ended.txt"
    printf 'exit_code=%s\n' "$rc" > "$attempt/status.txt"
    if (( rc != 0 )); then tail -45 "$log"; return "$rc"; fi
    local binary="$isolated/gem5/build/RISCV/gem5.opt"
    sha256sum "$binary" > "$attempt/gem5.sha256"
    "$binary" --build-info > "$attempt/gem5_build_info.txt"
    python3 "$project/phase4c_part1/check_isolation.py" "$accepted" "$isolated" > "$batch/isolation-after.txt"
    python3 "$project/phase4c_part1/check_isolation.py" "$previous" "$isolated" >> "$batch/isolation-after.txt"
    fingerprint > "$batch/original.after.sha256"
    cmp "$batch/original.before.sha256" "$batch/original.after.sha256"
    sha256sum -c "$batch/original.before.sha256" > "$batch/original_check.txt"
    printf '%s\n' "$binary" > "$batch/gem5.txt"
    printf 'gem5=%s\n' "$binary"
}

case ${1:?prepare or build} in
    prepare)
        batch=$(mktemp -d "$project/runs/phase-reversal-stage4e.XXXXXXXX")
        printf 'batch=%s\n' "$batch"
        prepare "$batch" 2>&1 | tee "$batch/prepare.log"
        ;;
    build) build "$(realpath "${2:?batch}")" ;;
    *) exit 2 ;;
esac
