#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 regression.py
python3 offline_preflight.py
python3 make_audit.py
python3 effective_argv.py
python3 -u deliver.py --jobs "${1:-4}"
python3 pair_diag.py
python3 report.py
python3 index_sources.py
python3 deliver.py --signatures
python3 verify_exchange.py
