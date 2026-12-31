#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
python3 -B - <<'PY'
from pathlib import Path
import ast
for path in Path(".").glob("*.py"):
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
from plan import frozen
from run import official
from collate import compare_equivalent, main
for case,reference,width in (("D5-h96","D5-u20",20),("D5-h1024","D5-u100",100),("D1-he","D1-u20",20),("D1-hl","D1-hybrid",50)):
    run=official(case)
    peer=official(reference) or frozen(reference)
    print(compare_equivalent(case,run,reference,peer,width),flush=True)
PY
for file in *.sh; do bash -n "$file"; done
