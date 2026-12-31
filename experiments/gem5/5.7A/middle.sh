#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
while (( $(find runs/LIGHT-* runs/HEAVY-* -name receipt.json | wc -l) < 12 )); do
  if test -f jobs/rest-batch.exit; then exit 2; fi
  sleep 10
done
python3 -Bu audit.py --jobs 3 $(printf "%s\n" {LIGHT,HEAVY}-H{0,1}-{U,F40,P40})
python3 -Bu assemble57.py --partial
