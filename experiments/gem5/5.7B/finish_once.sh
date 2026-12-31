#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
for name in "$@";do
    test -s "$name.pid"
    until test -e "$name.exit";do
        kill -0 "$(cat "$name.pid")" || exit 2
        if ((SECONDS>6200));then exit 3;fi
        sleep 8
    done
    cat "$name.end"
    test "$(cat "$name.exit")" = 0
done
test -f review/final/status.csv
bash collect.sh
