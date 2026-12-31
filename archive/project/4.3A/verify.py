"""Independently verify archived originals, split CSVs and global receipts."""
import csv
import gzip
from pathlib import Path

from audit_probe import csv_rows
from deliver import CAP, TERMINAL, fingerprint, read_matrix
from run_probe import BATCH, ROOT, digest, official, plan

for row in csv_rows(BATCH/"csv_fingerprints.csv"):
    assert fingerprint(BATCH/row["file"])==dict(file=row["file"],rows=int(row["rows"]),
                                                columns=int(row["columns"]),sha256=row["sha256"])
for name in TERMINAL:
    blocks=sorted((BATCH/"terminal").glob(f"{name}-part*.csv"))
    main=read_matrix(BATCH/f"{name}.csv")
    assembled=main[:1]
    for block in blocks:
        payload=read_matrix(block)
        assert payload[0]==main[0] and block.stat().st_size<CAP
        assembled.extend(payload[1:])
    assert assembled==main,name
for entry in csv_rows(BATCH/"files.csv"):
    kind,name=entry["kind"],entry["path"]
    if kind=="binary":
        path=ROOT/name
    elif name.startswith("WORK_ROOT/"):
        path=Path('build-work').resolve()/name.removeprefix("WORK_ROOT/")
    elif name.startswith("PROJECT/"):
        path=BATCH.parent/name.removeprefix("PROJECT/")
    elif kind=="old_reference":
        path=BATCH.parent/name
    else:
        path=BATCH/name
    assert digest(path)==(int(entry["bytes"]),entry["sha256"]),entry
attempts=csv_rows(BATCH/"attempts.csv")
assert sum(a["accepted"]=="1" for a in attempts)==len(plan())
summary=csv_rows(BATCH/"summary.csv")
assert len(summary)==len(plan())
assert all(official(c) for c in plan())
phase={r["case"]:r for r in csv_rows(BATCH/"phase_driver.csv")}
for case in plan():
    with (official(case)/"switches.tsv").open(newline="") as f:
        marks=list(csv.DictReader(f,delimiter="	"))
    assert int(phase[case.name]["actual_marks"])==len(marks)
    assert int(phase[case.name]["max_mark_error_ps"])==max(int(m["error_ps"]) for m in marks)
for key in ("grant_retry_inflight","mem_queue_continuity","tile_boundary"):
    assert all(r[key]=="1" for r in summary),key
originals=csv_rows(BATCH/"raw_files.csv")
for row in originals:
    file=BATCH/row["path"]
    assert file.stat().st_size==int(row["archive_bytes"])
    assert digest(file,gzip.open if row["codec"]=="gzip" else open)==(int(row["raw_bytes"]),row["raw_sha256"]),row
counts=[sum(r["kind"]==kind and r["accepted"]=="1" for r in attempts)
        for kind in ("regression","smoke","pulse","baseline")]
assert counts==[2,6,6,1]
pulses=csv_rows(BATCH/"pulse.csv")
assert len(pulses)==60 and len(csv_rows(BATCH/"dual_drain_trace.csv"))==20
assert sum(row["mode"]=="both" for row in pulses)==10
assert all(int(row["slots"])==sum(int(row[k]) for k in ("grants","gate_idle","natural_idle")) for row in pulses)
print(f"PASS {len(attempts)} attempts, {counts} selected by kind, "
      f"{len(originals)} original hashes, {len(pulses)} pulses, 20 dual-source drain traces")
