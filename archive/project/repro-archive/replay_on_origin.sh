#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf '%s\n' 'Usage: bash replay_on_origin.sh /path/to/original/FinalProject {order-cross|feedback-cap|phase|refresh|dram-forensics|generalization}' >&2
    exit 2
}

[[ $# -eq 2 ]] || usage
original=$(cd -- "$1" && pwd)
case $2 in
    order-cross) entry=run_media_order_cross.sh ;;
    feedback-cap) entry=run_media_feedback_cap.sh ;;
    phase) entry=run_media_phase_generalization.sh ;;
    refresh) entry=run_display_refresh.sh ;;
    dram-forensics) entry=run_dram_forensics.sh ;;
    generalization) entry=run_media_generalization.sh ;;
    *) usage ;;
esac
test -f "$original/$entry"
test -s "$original/runs/media-generalization.public/cases/multi-f75-c16-rt/attempt-01/stats.txt"
cd -- "$original"
exec bash "$original/$entry"
