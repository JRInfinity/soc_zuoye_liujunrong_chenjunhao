#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
bash preflight.sh
bash launch.sh controls --jobs 4
bash run_audit.sh --group controls
bash launch.sh pulse --jobs 6
bash finish.sh
