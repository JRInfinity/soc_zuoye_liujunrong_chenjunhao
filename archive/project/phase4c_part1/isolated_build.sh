#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
old=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}
old_binary=$old/media-guard-build.public/built.public/gem5.opt
expected=87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e
batch_name=phase-reversal-stage4c-p1

fingerprint() {
    sha256sum "$old_binary" "$old/gem5/build/RISCV/gem5.opt" "$old/gem5/SConstruct" \
        "$old/gem5/src/mem/cache/replacement_policies/ReplacementPolicies.py" \
        "$old/gem5/src/mem/cache/replacement_policies/SConscript" \
        "$old/gem5/src/mem/cache/replacement_policies/nmrulab_rp."{cc,hh} \
        "$old/workload/"{pointer_chase,streaming,idle} \
        "$old/soc_final_npu/"* "$project/npu/"* "$project/system.py" \
        "$project/runs/phase-reversal-stage3.public/system_confirm.py"
}

prepare() {
    local batch=$1 isolated
    isolated=$(mktemp -d "$PWD/build-work/$batch_name.XXXXXXXX")
    printf '%s\n' "$isolated" > "$batch/isolated_root.txt"
    printf '%s  %s\n' "$expected" "$old_binary" | sha256sum -c -
    {
        date -Iseconds
        echo Linux
        : # Host diagnostics omitted.
        : # Host diagnostics omitted.
        nproc
        gcc --version | head -1
        scons --version
        git --no-optional-locks -C "$old/gem5" rev-parse HEAD
        git --no-optional-locks -C "$old/gem5" status --short
    } > "$batch/host.txt"
    fingerprint > "$batch/original.before.sha256"
    rsync -a --exclude='/build/X86/' "$old/gem5/" "$isolated/gem5/"
    rsync -a "$old/soc_final_npu/" "$isolated/soc_final_npu/"
    python3 "$project/phase4c_part1/check_isolation.py" "$old" "$isolated" | tee "$batch/isolation.txt"
    printf 'isolated=%s\n' "$isolated"
}

build() {
    local batch=$1 isolated attempt log rc=0 jobs=${PHASE4C_BUILD_JOBS:-6}
    isolated=$(<"$batch/isolated_root.txt")
    [[ "$isolated" == $PWD/build-work/phase-reversal-stage4c-p1.* && $(realpath "$isolated") == "$isolated" ]]
    [[ -d "$isolated/gem5/build/RISCV" && -f "$isolated/soc_final_npu/SConscript" && $jobs =~ ^[1-8]$ ]]
    python3 "$project/phase4c_part1/check_isolation.py" "$old" "$isolated"
    for source in "$project"/phase4c_part1/npu/*; do
        target="$isolated/soc_final_npu/$(basename "$source")"
        if ! cmp -s -- "$source" "$target"; then
            cp -- "$source" "$target"
        fi
    done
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
    if (( rc != 0 )); then tail -30 "$log"; return "$rc"; fi
    local binary="$isolated/gem5/build/RISCV/gem5.opt"
    sha256sum "$binary" > "$attempt/gem5.sha256"
    "$binary" --build-info > "$attempt/gem5_build_info.txt"
    printf '%s\n' "$binary" > "$batch/gem5.txt"
    printf 'gem5=%s\n' "$binary"
}

case ${1:?prepare, build, or verify-original} in
    prepare)
        batch=$(mktemp -d "$project/runs/$batch_name.XXXXXXXX")
        printf 'batch=%s\n' "$batch"
        prepare "$batch" 2>&1 | tee "$batch/prepare.log"
        ;;
    build) build "$(realpath "${2:?batch}")" ;;
    verify-original)
        batch=$(realpath "${2:?batch}")
        fingerprint > "$batch/original.after.sha256"
        cmp "$batch/original.before.sha256" "$batch/original.after.sha256"
        sha256sum -c "$batch/original.before.sha256" | tee "$batch/original_check.txt"
        ;;
    *) exit 2 ;;
esac
