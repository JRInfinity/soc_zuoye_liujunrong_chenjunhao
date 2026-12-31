#!/usr/bin/env bash
set -euo pipefail
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd "$project"
batch=$(realpath "${1:?provide the Stage 4E batch}")
export PYTHONPATH="$project" PYTHONDONTWRITEBYTECODE=1
python3 phase4e/export_diff.py "$batch"
bash -n phase4e/isolated_build.sh
bash -n phase4e/reproduce.sh
verified=$(mktemp -d ./soc4e-diff-verify.XXXXXXXX)
cp -a "$batch/source-before/npu" "$verified/npu"
cp "$batch/source-before/system_phase4c.py" "$verified/system_stage4e.py"
cd "$verified"
git apply --check "$batch/soc4e.diff"
git apply "$batch/soc4e.diff"
diff -qr npu "$batch/source-after/npu"
cmp system_stage4e.py "$batch/source-after/system_stage4e.py"
printf '%s\n' 'UTF-8 LF patch applied to an isolated baseline copy and produced all verified files.' \
    "verification_copy=$verified" | tee "$batch/diff_verified.txt"
