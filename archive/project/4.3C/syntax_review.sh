#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
for f in ./*.sh; do bash -n "$f"; done
python3 -B - <<'PY'
from pathlib import Path
import ast
for f in Path().glob("*.py"):
    ast.parse(f.read_text(),filename=str(f))
print("PASS local Bash syntax and Python AST")
PY
