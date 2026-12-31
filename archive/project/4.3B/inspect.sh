#!/usr/bin/env bash
set -euo pipefail
h="$(dirname "$(cat new_binary.txt)")/../../"
grep -nE 'Sim_Exit_Pri|simulate_limit_event|class PythonEvent|class Event' "$h/src/sim/simulate.cc" "$h/src/python/m5/event.py" "$h/src/sim/eventq.hh"
cat "$h/src/python/m5/event.py" | tail -80
for f in "$(cat build_root.txt)"/runs/*/*/simulation.log; do
printf '%s\n' "$f"; tail -3 "$f" | cut -c1-180
done
: # Host diagnostics omitted.
