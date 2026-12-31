#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 -u deliver.py
python3 -u report.py
python3 -u verify.py 2>&1 | tee -a final-verification.log
