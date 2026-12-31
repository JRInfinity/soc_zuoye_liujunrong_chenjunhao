#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 prepare_config.py
python3 -u run_probe.py quick --jobs 1
