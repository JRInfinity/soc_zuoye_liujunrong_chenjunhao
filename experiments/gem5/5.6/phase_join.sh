#!/usr/bin/env bash
# One-off, read-only from original runs. Does not start any simulations.
set -euo pipefail
cd "$(dirname "$0")"
wait_count() {
 local end=$((SECONDS+11500))
 while (( SECONDS < end )); do
    count=$(find runs -mindepth 3 -maxdepth 3 -name receipt.json -path "runs/$1-*/attempt-*/receipt.json" | wc -l)
    if (( count >= $2 )); then date -Is; echo "$1 receipts $count";return; fi
    sleep 30
 done
 return 2
}
c=$(bash checkwave.sh C 3)
echo "$c"
bash audit_chain.sh C "$c" 4
wait_count C 80
d=$(bash checkwave.sh D 3)
echo "$d"
bash audit_chain.sh D "$d" 4
wait_count C 100
bash worker.sh hash-C python3 -Bu raw_ledger.py C
wait_count D 112
bash worker.sh hash-D python3 -Bu raw_ledger.py D
date -Is
