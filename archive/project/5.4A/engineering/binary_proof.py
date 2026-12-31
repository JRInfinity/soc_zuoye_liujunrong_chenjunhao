#!/usr/bin/env python3
"""Read the real frozen simulator once; no executable launch or old writes."""
from pathlib import Path
import csv
import hashlib
import json
from datetime import datetime,timezone

HERE=Path(__file__).resolve().parent
BATCH=HERE.parent
reference=BATCH.parent/"5.3B/build_source/gem5.sha256"
expected,path=reference.read_text().strip().split(None,1)
actual=Path((BATCH/"new_binary.txt").read_text().strip())
assert str(actual)==path.strip(),"simulator path differs from frozen independent batch"
before=actual.stat();h=hashlib.sha256();n=0
with actual.open("rb") as f:
    for data in iter(lambda:f.read(4*1024*1024),b""):h.update(data);n+=len(data)
after=actual.stat()
assert (before.st_size,before.st_mtime_ns)==(after.st_size,after.st_mtime_ns),"binary changed while reading"
row=dict(binary=str(actual),bytes=n,sha256=h.hexdigest(),expected_sha256=expected,
    reference=reference.relative_to(BATCH.parent).as_posix(),reference_sha256=hashlib.sha256(reference.read_bytes()).hexdigest(),
    checked_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),match=int(h.hexdigest()==expected))
with (HERE/"binary_proof.csv").open("w",encoding="utf-8",newline="") as f:
    w=csv.DictWriter(f,row.keys(),lineterminator="\n");w.writeheader();w.writerow(row)
print(json.dumps(row,indent=2))
if not row["match"]:raise SystemExit(1)
