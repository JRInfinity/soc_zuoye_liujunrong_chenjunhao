"""Verify the archived pre-4.1 34 ms reference without changing old results."""
from pathlib import Path
from audit_originals import ROOT, HERE, records, write
from pack_full import stream_hash

INDEX="final-repro.batch/payload/index/original_files.csv"
TARGET="runs/phase-reversal-stage3.public/cases/confirm1-original-rt/attempt-02/"
def anchor():
    checks=[]
    for row in records(ROOT/INDEX):
        original=row["original_path"]
        if original.startswith(TARGET):
            p=ROOT/original
            with p.open("rb") as f:
                size,digest=stream_hash(f)
            ok=(size==int(row["bytes"]) and digest==row["sha256"])
            checks.append((original,size,digest,row["bytes"],row["sha256"],int(ok),INDEX))
    assert len(checks)>=10
    write(HERE/"historical_anchor.csv","path,bytes,sha256,expected_bytes,expected_sha256,match,original_index",checks)
    assert all(r[-2] for r in checks),checks
    return [ROOT/r[0] for r in checks]

if __name__=="__main__":
    print("earlier pre-4.1 reference",len(anchor()),"originals PASS")
