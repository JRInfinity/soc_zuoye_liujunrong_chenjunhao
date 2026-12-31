"""Read-only audit of fingerprints, transcript parts and paired evidence after execution."""
from collections import Counter
from fractions import Fraction
import gzip
from hashlib import sha256
from pathlib import Path

from native_support import csv_rows, open_raw
from runner_support import BATCH, digest, official
from schedule import ONSETS, plan
from seal import MAX_PART, normalized, read_table


def main():
    attempts=csv_rows(BATCH/"attempts.csv")
    selected=[r for r in attempts if r["selected"]=="1"]
    assert len(selected)==28 and Counter(r["kind"] for r in selected)=={"A":2,"B":24,"U":2}
    assert all(r["exit"]=="0" and r["archive"]=="verified" for r in selected)
    items=csv_rows(BATCH/"raw_files.csv")
    for row in items:
        path=BATCH/row["path"]
        assert path.stat().st_size==int(row["archive_bytes"])
        size,hash_=digest(path,gzip.open if row["codec"]=="gzip" else open)
        assert (size,hash_)==(int(row["raw_bytes"]),row["raw_sha256"]),path
    dep=csv_rows(BATCH/"dependencies.csv")
    for row in dep:
        p=BATCH.parent/Path(row["path"])
        assert digest(p)==(int(row["bytes"]),row["sha256"]),p
    quality=csv_rows(BATCH/"native_cases.csv")
    assert len(quality)==28 and all(int(r["native_memory_segments"])==100 and
        r["grant_retry_inflight"]==r["mem_queue_continuity"]==r["tile_boundary"]=="1" for r in quality)
    pref=csv_rows(BATCH/"prefix.csv")
    assert len(pref)==24 and all(r["prefix_match"]=="1" for r in pref)
    obs=csv_rows(BATCH/"observations.csv")
    assert len(obs)==288 and len({tuple(r[k] for k in ("case","w","cpu")) for r in obs})==288
    for r in obs:
        a0,a1,b0,b1,u0,u1=map(lambda k:int(r[k]),("a0","a1","b0","b1","u0","u1"))
        assert a0==b0
        if a1 and b1:
            e,d,s=Fraction(b1-b0,b1),Fraction(b1-a1,b1),Fraction(a1-a0,a1)
            assert e-d==s*(1-d)
    summary=csv_rows(BATCH/"summary.csv")
    assert len(summary)==28
    for r in summary:
        mask=r["low_mask"]
        assert len(mask)==100 and sum(x!="0" for x in mask)==int(r["low_slices"])
        assert sum(int(x,16).bit_count() for x in mask)==int(r["low_core_slices"])
    cases={c.name:c for c in plan()}
    for r in quality:
        chosen=official(cases[r["case"]])
        assert chosen.relative_to(BATCH).as_posix()==r["path"]
        with open_raw(chosen,"probe_halfopen.jsonl") as f:
            assert sum(1 for _ in f)==int(r["snapshot_count"])-1
    parts=csv_rows(BATCH/"terminal"/"parts.csv")
    for f in csv_rows(BATCH/"csv_fingerprints.csv"):
        path=BATCH/"terminal"/f["file"]
        grid=read_table(path)
        assert len(grid)==int(f["rows"])+1 and all(len(r)==int(f["cols"]) for r in grid)
        assert sha256(normalized(grid)).hexdigest()==f["sha256"]
        rebuild=[grid[0]]
        for p in [x for x in parts if x["table"]==path.stem]:
            part=BATCH/"terminal"/p["file"]
            table=read_table(part)
            assert table[0]==grid[0] and len(table)-1==int(p["rows"])
            assert len(part.read_bytes())==int(p["bytes"])<=MAX_PART
            rebuild.extend(table[1:])
        assert rebuild==grid
    print(f"PASS {len(selected)} formal / {len(attempts)} attempts, {len(items)} raw hashes, {len(dep)} dependency hashes")
    print(f"PASS {len(pref)} exact prefixes, {len(obs)} paired integer observations, {len(parts)} terminal parts")
    print("PASS native DRAM and four-source conservation on all 2,800 100 us segments")

if __name__=="__main__":
    main()
