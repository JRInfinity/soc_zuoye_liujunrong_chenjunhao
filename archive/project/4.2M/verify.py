"""Read-only manifest, split-table, integer IPC, and raw-statistics audit."""
from collections import Counter
import gzip
import json
from pathlib import Path

from analysis_batch import A,ORIGIN100,PHASES,REFERENCE
from audit_probe import csv_rows,open_raw
from deliver import LIMIT,TERMINAL,fingerprint,matrix
from run_probe import BATCH,digest,official,plan

def resolve(path):
    category,name=path.split("/",1)
    return {"BATCH":BATCH,"PROJECT":BATCH.parent,"Linux_HOME":Path('build-work').resolve()}[category]/name

def main():
    for r in csv_rows(BATCH/"csv_fingerprints.csv"):
        assert fingerprint(BATCH/r["file"])==dict(file=r["file"],rows=int(r["rows"]),
                                                 columns=int(r["columns"]),sha256=r["sha256"])
    for name in (*TERMINAL,"csv_fingerprints"):
        parts=sorted((BATCH/"terminal").glob(f"{name}-part*.csv"))
        head,*data=matrix(BATCH/f"{name}.csv")
        got=[]
        for p in parts:
            h,*rows=matrix(p)
            assert h==head and p.stat().st_size<LIMIT
            got.extend(rows)
        assert data==got,name
    inputs=csv_rows(BATCH/"input_files.csv")
    for r in inputs:
        assert digest(resolve(r["path"]))==(int(r["bytes"]),r["sha256"]),r
    raw=csv_rows(BATCH/"raw_files.csv")
    for r in raw:
        path=BATCH/r["path"]
        assert path.stat().st_size==int(r["archive_bytes"])
        assert digest(path,gzip.open if r["codec"]=="gzip" else open)==(int(r["raw_bytes"]),r["raw_sha256"]),r
    # Check the reused compressed p100 statistics against their uncompressed receipt.
    old_stat=next(r for r in csv_rows(A/"raw_files.csv")
                  if r["case"]=="regression-p100-c2" and r["raw_file"]=="stats.txt")
    assert digest(A/old_stat["path"],gzip.open)==(int(old_stat["raw_bytes"]),old_stat["raw_sha256"])
    attempts=csv_rows(BATCH/"attempts.csv")
    assert Counter(r["kind"] for r in attempts if r["accepted"]=="1")=={"calibration":1,"regression":2,"matched":9}
    summaries=csv_rows(BATCH/"summary.csv")
    assert len(summaries)==9
    assert all(r["base_case"]==f"p{r['phase_us']}-cpu-only" for r in summaries)
    masks={r["case"]:r["low_mask"] for r in csv_rows(BATCH/"low_masks.csv")}
    tracks={r["case"]:r for r in csv_rows(BATCH/"feedback_tracks.csv")}
    assert len(masks)==len(tracks)==9
    for r in summaries:
        run=BATCH/r["run"]
        seg=csv_rows(run/"matched_segments.csv")
        assert len(seg)==400
        mask=[]
        for s in seg:
            measured=0
            for i in range(4):
                a,b,c,d=(int(s[key]) for key in (f"cpu{i}_inst",f"cpu{i}_cycles",
                                                f"base_cpu{i}_inst",f"base_cpu{i}_cycles"))
                measured|=int(10*a*d<9*c*b)<<i
            mask.append(format(measured,"x"))
        assert masks[r["case"]]=="".join(mask) and int(r["low_slices"])==sum(v!="0" for v in mask)
        for i in range(4):
            for stem in ("","base_"):
                for k in ("inst","cycles"):
                    kk=f"{stem}cpu{i}_{k}"
                    assert sum(int(s[kk]) for s in seg)==int(r[kk])
        strict=sum(10*int(r[f"cpu{i}_inst"])*int(r[f"base_cpu{i}_cycles"])<
                   9*int(r[f"base_cpu{i}_inst"])*int(r[f"cpu{i}_cycles"]) for i in range(4))
        assert int(r["quality_pass"])==int(not strict and r["isp_loss"]==r["display_loss"]=="0")
        t=tracks[r["case"]]
        assert t["period_code"]=="".join(format((int(s["period_cycles"])-8)//4,"x") for s in seg)
        assert all(len(t[k])==400 for k in ("period_code","levels","cores"))
    counts=csv_rows(BATCH/"counters.csv")
    assert [(int(c["phase_us"]),int(c["idx"]),int(c["cpu"])) for c in counts]==[
        (phase,n,core) for phase in PHASES for n in range(1,401) for core in range(4)]
    assert all(int(r["cross"])<=int(r["targets"]) and int(r["cross_wait"])<=int(r["wait"]) for r in counts)
    assert all(r["matched_segments"]=="400" for r in csv_rows(BATCH/"regression.csv"))
    print(f"PASS {len(attempts)} attempts, {len(raw)} original hashes, {len(inputs)} dependency hashes, "
          f"{len(summaries)} matched closed loops, {len(counts)} old-trajectory per-core counters")

if __name__=="__main__":
    main()
