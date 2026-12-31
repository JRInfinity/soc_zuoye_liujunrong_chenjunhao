#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C TZ=Asia/Shanghai
bash audit_stage.sh preflight | tee preflight-audit.log
bash audit_stage.sh pilot | tee pilot-audit.log
bash audit_stage.sh baseline | tee baseline-audit.log
