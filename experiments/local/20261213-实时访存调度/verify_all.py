"""Read-only verification. Recompute all derived results inside a throwaway copy."""
from __future__ import annotations

import csv
import io
import subprocess
import sys
import tempfile
from pathlib import Path

from package_results import ROOT, MANIFEST, inventory, digest, check_links, check_chart, check_timing_views

STEPS = (
    "timing", "guard_reference", "check_events", "audit", "diagnostics",
    "holdout", "build_trace", "consolidate", "per_unit", "compare",
    "order_replay", "build_capacity", "phase_check", "phase_feedback", "refresh_check", "source_check",
)


def check_data(files):
    csv_count=0
    rows=0
    for name,data in files.items():
        if name.endswith(".py"):
            # Parse gem5 scripts too, without loading gem5 or executing the workloads.
            compile(data,name,"exec")
        if name.endswith(".csv"):
            reader=csv.reader(io.StringIO(data.decode("utf-8-sig"),newline=""),strict=True)
            header=next(reader)
            assert len(header)==len(set(header)) and all(header), name
            nr=0
            for row in reader:
                assert len(row)==len(header),(name,reader.line_num,len(row),len(header))
                nr+=1
            assert nr>0, name
            rows+=nr
            csv_count+=1
    print(f"{csv_count} CSV files, {rows} data rows. Python sources compiled in memory.")


def normalized(name,content):
    # Windows and POSIX write different native line endings on HTML regeneration.
    if name.endswith(".html"):
        return content.replace(b"\r\n", b"\n")
    return content


def check_hashes(files):
    actual=(ROOT/MANIFEST).read_bytes()
    wanted="".join(f"{digest(blob)}  {name}\n" for name,blob in files.items()).encode("utf-8")
    if actual!=wanted:
        recorded={name:h for h,name in (s.split("  ",1) for s in actual.decode("utf-8").splitlines())}
        print("Missing:",sorted(recorded.keys()-files.keys()))
        print("Extra:",sorted(files.keys()-recorded.keys()))
        print("Changed:",sorted(k for k,b in files.items() if k in recorded and recorded[k]!=digest(b)))
        raise ValueError("Original directory does not match SHA256SUMS.txt")
    print(f"SHA-256 matched for {len(files)} files.")


def verify():
    if not __debug__ or sys.version_info < (3,10):
        raise RuntimeError("Use Python 3.10+ without -O")
    files=inventory()
    check_hashes(files)
    check_data(files)
    print("Internal links:",check_links(files))
    print("Closed-loop results:",check_chart(files))
    print("Gate traces and matched DRAM paths:",check_timing_views(files))
    with tempfile.TemporaryDirectory(prefix="soc-check-") as tmp:
        copy=Path(tmp)
        for name,data in files.items():
            dst=copy/name
            dst.parent.mkdir(parents=True,exist_ok=True)
            dst.write_bytes(data)
        for stage in STEPS:
            job=subprocess.run([sys.executable,"-B","-X","utf8",stage+".py"],
                               cwd=copy,capture_output=True,encoding="utf-8",errors="replace")
            if job.returncode:
                print(job.stdout,job.stderr,file=sys.stderr)
                raise RuntimeError(f"Failed during {stage}")
            print(f"OK  {stage}")
        different=[name for name,data in files.items() if not (copy/name).is_file() or
                   normalized(name,(copy/name).read_bytes())!=normalized(name,data)]
        if different:
            raise ValueError(f"Recomputed files differ: {different}")
    if files!=inventory():
        raise ValueError("The input directory changed during verification.")
    print("All recomputed tables and offline pages match the supplied files. No gem5 runs launched.")


if __name__=="__main__":
    verify()
