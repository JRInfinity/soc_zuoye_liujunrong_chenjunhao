#!/bin/bash
set -euo pipefail
root=~/$(basename "$PWD")
mkdir -p "$root/firmware"
for t in e-A3 phase-offset g-O g-SH g-dual h-O h-SH h-dual; do
  f="$root/firmware/$t"
  test -e "$f" || cp "engineering/bin/$t" "$f"
  cmp "engineering/bin/$t" "$f"
  sha256sum "$f"
done
