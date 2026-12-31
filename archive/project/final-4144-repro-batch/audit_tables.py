"""Normalize requested evidence tables and reconstruct terminal versions."""
from collections import Counter, defaultdict
import csv
import hashlib
import io
from pathlib import Path
import re

from audit_originals import HERE, ROOT, SPECS, records, write

def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))

def normalized(table):
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(table)
    return stream.getvalue().encode("utf-8")

def fingerprint(table):
    if not table:
        raise ValueError("empty CSV")
    widths=Counter(map(len,table))
    if len(widths)!=1:
        raise ValueError(f"irregular CSV row widths {widths}")
    return len(table)-1,len(table[0]),hashlib.sha256(normalized(table)).hexdigest()

def terminal_versions(batch, filename):
    stem=Path(filename).stem
    for dirname in ("terminal","terminal-ready"):
        directory=batch/dirname
        paths=list(directory.glob(f"{stem}-part*.csv"))+list(directory.glob(f"{stem}_part*.csv"))
        if not paths:
            continue
        paths.sort(key=lambda p: (int(re.search(r"part(\d+)",p.name)[1]),p.name))
        assert [int(re.search(r"part(\d+)",p.name)[1]) for p in paths]==list(range(1,len(paths)+1))
        table=[]
        for p in paths:
            partial=rows(p)
            if table and table[0]!=partial[0]:
                raise ValueError(f"different part headers {p}")
            table+=partial[1:] if table else partial
        yield [p.relative_to(batch).as_posix() for p in paths], table

def run():
    issues=[]
    details=[]
    totals=[]
    for spec in SPECS:
        stage=spec["stage"]
        batch=ROOT/spec["batch"]
        expected=defaultdict(set)
        for index in (batch/"csv_fingerprints.csv",batch/"fingerprints.csv",
                      batch/"terminal/fingerprints.csv",batch/"terminal/csv_fingerprints.csv"):
            if index.is_file():
                for row in records(index):
                    name=row.get("file") or row.get("name")
                    sha=row.get("sha256")
                    if name and sha:
                        expected[Path(name).name].add(sha)
        checked=missing=mismatches=total=0
        proof=[]
        dest=HERE/"normalized"/stage
        dest.mkdir(parents=True,exist_ok=True)
        for name in sorted(spec["tables"]):
            candidates=[]
            for source in (batch/name,batch/"terminal"/name):
                if source.is_file():
                    try:
                        table=rows(source)
                        candidates.append(([source.relative_to(batch).as_posix()],table,fingerprint(table)))
                    except (OSError, ValueError) as exc:
                        issues.append((stage,name,"bad_source",str(source.relative_to(batch)),str(exc)))
            try:
                for paths,table in terminal_versions(batch,name):
                    candidates.append((paths,table,fingerprint(table)))
            except (ValueError,AssertionError) as exc:
                issues.append((stage,name,"bad_terminal_parts","",str(exc)))
            if not candidates:
                missing+=1
                issues.append((stage,name,"missing","","no actual source"))
                details.append((stage,name,"","","","","",0,""))
                continue
            known=expected[name]
            match=next((x for x in candidates if x[2][2] in known),None)
            choice=match or candidates[0]
            src,table,(nr,nc,sha)=choice
            if known and not match:
                mismatches+=1
                issues.append((stage,name,"fingerprint_mismatch","|".join(src),f"actual={sha}; expected={sorted(known)}"))
            if candidates[0][2]!=choice[2]:
                issues.append((stage,name,"recovered_terminal_version","|".join(src),
                               f"root={candidates[0][2][2]}; transmitted={sha}"))
            for alt_src,_,(_,_,alt_hash) in candidates:
                if alt_hash!=sha:
                    issues.append((stage,name,"different_version","|".join(alt_src),alt_hash))
            (dest/name).write_bytes(normalized(table))
            checked+=1
            total+=nr
            proof.append(f"{stage}\t{name}\t{nr}\t{nc}\t{sha}\n")
            details.append((stage,name,nr,nc,sha,"|".join(src),"|".join(sorted(known)),
                            int(sha in known) if known else "",f"normalized/{stage}/{name}"))
        proof_text="".join(proof).encode("utf-8")
        (dest/"table_proof.tsv").write_bytes(proof_text)
        totals.append((stage,len(spec["tables"]),total,checked,missing,mismatches,hashlib.sha256(proof_text).hexdigest()))
    write(HERE/"table_proof.csv","stage,tables,rows,checked,missing,mismatches,table_sha256",totals)
    write(HERE/"table_details.csv","stage,filename,rows,cols,sha256,sources,old_fingerprints,expected_match,normalized_path",details)
    write(HERE/"table_issues.csv","stage,filename,kind,source,detail",issues)
    print("tables",sum(r[1] for r in totals),"rows",sum(r[2] for r in totals))
    print("missing",sum(r[4] for r in totals),"mismatches",sum(r[5] for r in totals))

if __name__=="__main__":
    run()
