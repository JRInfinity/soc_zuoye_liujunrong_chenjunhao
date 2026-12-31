#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
batch=${1:-$(mktemp -d "$project/runs/media-crossover.XXXXXX")}
export PYTHONDONTWRITEBYTECODE=1

if [[ ${2:-} == after-cross ]]; then
    until [[ $(awk -F, '$6=="complete"{n++} END{print n+0}' "$batch/cross_manifest.csv") == 8 ]]; do
        if awk -F, '$6=="failed"{failed=1} END{exit !failed}' "$batch/cross_manifest.csv"; then
            printf 'A crossover run failed. See %s\n' "$batch/cross_manifest.csv" >&2
            exit 1
        fi
        sleep 5
    done
else
    python3 "$project/media_crossover.py" cross "$batch" --jobs "${FINAL_CROSSOVER_JOBS:-8}"
fi
python3 "$project/media_crossover_report.py" "$batch" cross
python3 "$project/media_crossover.py" pulse "$batch" --jobs 2
python3 "$project/media_crossover_report.py" "$batch" pulse
