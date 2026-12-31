#!/usr/bin/env bash
set -euo pipefail
root=${FINAL_GEM5_WORK:-$PWD/build-work/soc-final-build}/gem5/src/mem/cache
{
   sha256sum "$root/cache.cc" "$root/base.hh" "$root/base.cc"
   nl -ba "$root/base.cc" | sed -n '1536,1554p;2092,2102p;2183,2190p'
   nl -ba "$root/base.hh" | sed -n '1266,1288p'
   nl -ba "$root/cache.cc" | sed -n '799,828p'
} > cache_counter_evidence.txt
cat cache_counter_evidence.txt
