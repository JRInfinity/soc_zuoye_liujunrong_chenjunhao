#!/usr/bin/env bash
set -euo pipefail

output=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
project=$(cd -- "$output/../../.." && pwd)
runs="$project/runs"
export PYTHONDONTWRITEBYTECODE=1

python3 "$project/media_qos_metrics.py" "$output" \
    --baseline "$runs/soc-media.public/base" \
    --baseline "$runs/media-slack-long.public/base" \
    --baseline "$runs/scale-qos-base-100us.public" \
    --reference "$runs/media-qos-roles.public" \
    --reference "$runs/media-qos-solo.public" \
    --batch "short=$runs/media-qos-short.public" \
    --batch "roles=$runs/media-qos-roles.public" \
    --batch "solo17=$runs/media-qos-solo.public" \
    --batch "short90=$runs/media-slack-holdout.public" \
    --batch "short60=$runs/media-slack-train.public" \
    --batch "replay60=$runs/media-slack-long.public" \
    --batch "replay90=$runs/media-slack-long-fast.public" \
    --batch "feedback17=$runs/media-qos-long.public" \
    --batch "phase=$runs/media-qos-phase.public" \
    --batch "fair=$runs/media-qos-fair.public" \
    --batch "swap17=$runs/media-qos-swap-long.public" \
    --batch "feedbacktrack=$runs/media-qos-feedback-replay.public"

if [[ -d ${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/plot-deps ]]; then
    export PYTHONPATH=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/plot-deps${PYTHONPATH:+:$PYTHONPATH}
fi
python3 "$project/plot_media_qos.py" "$output"
