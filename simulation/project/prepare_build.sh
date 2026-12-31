#!/usr/bin/env bash
set -euo pipefail

lab=${GEM5_SRC:-$HOME/gem5}
scratch=${FINAL_GEM5_WORK:-$HOME/soc-final-build}
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "$scratch"
if [[ ! -f "$scratch/gem5/SConstruct" ]]; then
    copy=$(mktemp -d "$scratch/gem5-copy.XXXXXX")
    cp -a --reflink=auto "$lab/." "$copy/"
    mv -T "$copy" "$scratch/gem5"
fi
if ! command -v riscv64-linux-gnu-as >/dev/null &&
   [[ ! -x "$scratch/binutils/usr/bin/riscv64-linux-gnu-as" ]]; then
    mkdir -p "$scratch/binutils"
    cd "$scratch/binutils"
    apt-get download binutils-riscv64-linux-gnu ||
        apt-get download binutils-riscv64-linux-gnu=2.38-3ubuntu1
    dpkg-deb -x binutils-riscv64-linux-gnu_*.deb .
fi
printf 'project=%s\nsource_copy=%s\n' "$project" "$scratch/gem5"
