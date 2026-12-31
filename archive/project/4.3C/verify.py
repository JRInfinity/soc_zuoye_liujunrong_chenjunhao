"""Read-only checks of archive integrity, terminal partitions and exact arithmetic."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import gzip
from hashlib import sha256
from pathlib import Path
import argparse

from native_support import csv_rows
from plan import BATCH, PROJECT, INPUTS, ONLINE, REGULAR, mains
from run import digest, official
from seal import grid, normalized,LIMIT

def raw_line(r):
    path=BATCH/r["path"]
    assert path.stat().st_size==int(r["archive_bytes"])
    n,h=digest(path,gzip.open if r["codec"]=="gzip" else open)
    assert (n,h)==(int(r["raw_bytes"]),r["raw_sha256"]),path
    return 1

def dependency(r):
    path=PROJECT/Path(r["path"])
    assert digest(path)==(int(r["bytes"]),r["sha256"]),path
    return 1

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--metadata-only",action="store_true")
    args=p.parse_args()
    selected=csv_rows(BATCH/"attempts.csv")
    accepts=[r for r in selected if r["accepted"]=="1"]
    assert len(accepts)==180 and all(r["exit"]=="0" for r in accepts)
    assert Counter(r["kind"] for r in accepts)=={"main":174,"regression":2,"calibration":2,"seed-probe":2}
    raw=csv_rows(BATCH/"raw_files.csv")
    deps=csv_rows(BATCH/"dependencies.csv")
    if not args.metadata_only:
        with ThreadPoolExecutor(max_workers=6) as pool:
            assert sum(pool.map(raw_line,raw))==len(raw)
            assert sum(pool.map(dependency,deps))==len(deps)
    result=csv_rows(BATCH/"summary.csv")
    masks=csv_rows(BATCH/"low_masks.csv")
    quality=csv_rows(BATCH/"condition_audit.csv")
    tracks=csv_rows(BATCH/"feedback_tracks.csv")
    controls=csv_rows(BATCH/"control.csv")
    replays=csv_rows(BATCH/"schedule_replay.csv")
    aliases=csv_rows(BATCH/"aliases.csv")
    assert {(r["input"],r["mode"]) for r in result}=={(s,m) for s in INPUTS for m in (*REGULAR,*ONLINE)}
    assert (len(result),len(masks),len(quality),len(tracks),len(controls),len(replays),len(aliases))==(190,190,190,20,110,20,16)
    lookup={r["case"]:r for r in result}
    for r,m,q in zip(result,masks,quality,strict=True):
        assert r["case"]==m["case"]==q["case"]
        assert len(m["low_mask"])==400
        assert int(r["low_slices"])==sum(v!="0" for v in m["low_mask"])
        assert int(r["low_core_slices"])==sum(int(v,16).bit_count() for v in m["low_mask"])
        valid=all(10*int(r[f"cpu{i}_inst"])*int(r[f"base_cpu{i}_cycles"])>=
                  9*int(r[f"base_cpu{i}_inst"])*int(r[f"cpu{i}_cycles"]) for i in range(4))
        assert str(int(valid))==r["cpu_pass"]
        if r["mode"]!="cpu-only":
            assert int(r["quality_pass"])==int(valid and r["isp_loss"]==r["display_loss"]=="0")
        assert q["slot_max_difference"]=="0"
    for r in tracks:
        assert all(len(r[k])==400 for k in ("period_code","levels","cores"))
    for r in controls:
        assert r["g"]=="10" and r["w"]=="50"
        if r["mode"] in ("demand","hybrid","alert"):
            assert len(r["highs"])==400 and set(r["highs"])<={"0","1"}
        else:
            assert r["highs"]==""
        parsed=[tuple(map(int,x.split(":"))) for x in r["schedule"].split("|") if x]
        assert len(parsed)==int(r["starts"])
        for t,w,p,v,k,res in parsed:
            assert t%100==0 and p in (24,32) and k&v==k and 0<=v<=15 and res in (0,1)
    for r in replays:
        assert sha256((BATCH/r["schedule_file"]).read_bytes()).hexdigest()==r["schedule_sha256"]
    dest=BATCH/"terminal"
    parts=csv_rows(dest/"parts.csv")
    for row in csv_rows(BATCH/"csv_fingerprints.csv"):
        path=dest/row["file"]
        main_grid=grid(path)
        assert sha256(normalized(main_grid)).hexdigest()==row["sha256"]
        assert len(main_grid)==int(row["rows"])+1
        assert all(len(r)==int(row["cols"]) for r in main_grid)
        merged=[main_grid[0]]
        for i,p in enumerate(x for x in parts if x["table"]==path.stem):
            printed=grid(dest/p["file"])
            assert int(p["part"])==i+1 and len(printed)-1==int(p["rows"])
            assert len((dest/p["file"]).read_bytes())==int(p["bytes"])<=LIMIT
            assert printed[0]==main_grid[0]
            merged.extend(printed[1:])
        assert merged==main_grid
    print(f"PASS {len(accepts)} accepted executions, {len(aliases)} aliases, {len(selected)} attempts")
    if not args.metadata_only:
        print(f"PASS {len(raw)} raw SHA256, {len(deps)} dependency SHA256")
    print(f"PASS {len(result)} results, {len(controls)} schedules, {len(parts)} terminal parts")
    print("PASS 20 live/replay inputs, four CPU-only frequency controls and exact integer thresholds")

if __name__=="__main__":
    main()
