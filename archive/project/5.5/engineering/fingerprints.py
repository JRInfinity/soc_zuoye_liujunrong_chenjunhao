#!/usr/bin/env python3
"""Fingerprint this workload delivery and preserve an exact old-source copy."""
from pathlib import Path
import csv,difflib,hashlib,json
HERE=Path(__file__).resolve().parent
def main():
    old=HERE.parent.parent/"5.4C/inputs/pointer-SH.S"
    before=old.read_bytes();copy=HERE/"reference-pointer-SH.S"
    if copy.exists():assert copy.read_bytes()==before
    else:copy.write_bytes(before)
    newer=(HERE/"pointer_dual.S").read_text().replace("\r\n","\n")
    original=before.decode().replace("\r\n","\n")
    diff="".join(difflib.unified_diff(original.splitlines(True),newer.splitlines(True),
        fromfile="reference/pointer-SH.S",tofile="engineering/pointer_dual.S",n=4))
    (HERE/"pointer-dual.diff").write_text(diff,encoding="utf-8")
    names=("pointer_dual.S","pointer-dual","pointer-dual-probe","build_pointer.py","probe_se.py",
        "verify_chain.py","static_elf.py","fingerprints.py","elf_audit.csv","build_receipt.json",
        "reference-pointer-SH.S","pointer-dual.diff","marker_semantics.txt","README.md")
    rows=[]
    for name in names:
        path=HERE/name;data=path.read_bytes()
        rows.append(dict(file=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
    receipt=json.loads((HERE/"build_receipt.json").read_text())
    for name in ("commands.txt","build.log","tool-version.txt"):
        path=HERE/"builds"/receipt["attempt"]/name;data=path.read_bytes()
        rows.append(dict(file=path.relative_to(HERE).as_posix(),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
    with (HERE/"fingerprints.csv").open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,rows[0],lineterminator="\n");w.writeheader();w.writerows(rows)
    print(json.dumps(dict(files=len(rows),main_sha256=rows[1]["sha256"],probe_sha256=rows[2]["sha256"],diff_sha256=hashlib.sha256(diff.encode()).hexdigest()),indent=2))
if __name__=="__main__":main()
