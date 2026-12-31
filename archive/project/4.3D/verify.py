"""Read-only verification from preserved receipts, exact CPU counts and schedule events."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import gzip
from hashlib import sha256
from pathlib import Path

from native_support import csv_rows
from plan import BATCH,PROJECT,INPUTS,LIVE,REPLAY,WIDTHS,mains,thresholds
from run import digest
from seal import grid,normalized,LIMIT

def raw_line(row):
    path=BATCH/row["path"]
    assert path.stat().st_size==int(row["archive_bytes"]),path
    assert digest(path,gzip.open if row["codec"]=="gzip" else open)==(
        int(row["raw_bytes"]),row["raw_sha256"]),path

def dependency(row):
    path=PROJECT/Path(row["path"])
    assert digest(path)==(int(row["bytes"]),row["sha256"]),path

def ratios(row,base):
    return [Fraction(int(row[f"cpu{i}_inst"])*int(base[f"cpu{i}_cycles"]),
                     int(row[f"cpu{i}_cycles"])*int(base[f"cpu{i}_inst"])) for i in range(4)]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--metadata-only",action="store_true")
    args=parser.parse_args()
    assert thresholds()==dict(h96=96,h1024=1024,he=138,hl=346)
    attempts=csv_rows(BATCH/"attempts.csv")
    selected={r["case"]:r for r in attempts if r["accepted"]=="1"}
    expected={c.name for c in mains() if not c.reuse}
    assert set(selected)==expected and all(r["exit"]=="0" for r in selected.values())
    assert sum(r["kind"]=="online" for r in selected.values())==24
    raw=csv_rows(BATCH/"raw_files.csv")
    deps=csv_rows(BATCH/"dependencies.csv")
    if not args.metadata_only:
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(raw_line,raw))
            list(pool.map(dependency,deps))
    summary=csv_rows(BATCH/"summary.csv")
    lows=csv_rows(BATCH/"low_masks.csv")
    controls=csv_rows(BATCH/"control.csv")
    replays=csv_rows(BATCH/"schedule_replay.csv")
    aliases=csv_rows(BATCH/"aliases.csv")
    assert [x["case"] for x in summary]==[c.name for c in mains()]
    assert len(summary)==len(lows)==52 and len(controls)==48 and len(replays)==24
    assert len(aliases)==48-len(selected)
    cache={}
    def series(path):
        if path not in cache:
            cache[path]=csv_rows(BATCH/path/"segments_100us.csv")
        return cache[path]
    for r,m in zip(summary,lows,strict=True):
        assert r["case"]==m["case"]
        a,b=series(r["run"]),series(r["base_run"])
        assert len(a)==len(b)==400
        mask=""
        for x,y in zip(a,b,strict=True):
            assert all(x[key]==y[key] for key in ("slice","begin_tick","end_tick"))
            mask+=format(sum(1<<i for i,q in enumerate(ratios(x,y)) if q<Fraction(9,10)),"x")
        assert mask==m["low_mask"]
        assert int(r["low_slices"])==sum(c!="0" for c in mask)
        assert int(r["low_core_slices"])==sum(int(c,16).bit_count() for c in mask)
        assert all(sum(int(row[f"cpu{i}_{key}"]) for row in series(path))==int(r[f"{prefix}cpu{i}_{key}"])
                   for i in range(4) for key in ("inst","cycles") for prefix,path in (("",r["run"]),("base_",r["base_run"])))
        cpu=all(10*int(r[f"cpu{i}_inst"])*int(r[f"base_cpu{i}_cycles"])>=9*int(r[f"base_cpu{i}_inst"])*int(r[f"cpu{i}_cycles"])
                for i in range(4))
        assert int(r["cpu_pass"])==cpu
        if r["mode"]!="cpu-only":
            assert int(r["quality_pass"])==int(cpu and r["isp_loss"]==r["display_loss"]=="0")
    for r in controls:
        online=r["mode"] in LIVE
        assert r["g"]=="10" and int(r["w"])==WIDTHS.get(r["mode"].removeprefix("r"),50)
        assert len(r["highs"])==(400 if online else 0) and set(r["highs"])<={"0","1"}
        parsed=[tuple(map(int,s.split(":"))) for s in r["schedule"].split("|") if s]
        assert int(r["starts"])==len(parsed)
        assert int(r["masked_us"])==sum(10+w for _,w,*_ in parsed)
        for t,w,p,valid,pass5,tail in parsed:
            assert t%100==0 and t+10+(100 if online else w)<=40000
            assert w in (20,50,100) and p in ((24,32) if online else (24,))
            assert 0<=pass5<=15 and pass5&valid==pass5 and tail in (0,1)
    for r in replays:
        assert r["same_schedule"]==r["no32"]=="1"
        content=(BATCH/"schedules"/(r["case"]+".json")).read_bytes()
        assert sha256(content).hexdigest()==r["schedule_sha256"]
    parts=csv_rows(BATCH/"terminal/parts.csv")
    for row in csv_rows(BATCH/"csv_fingerprints.csv"):
        path=BATCH/row["file"]
        original=grid(path)
        assert int(row["rows"])==len(original)-1 and all(len(r)==int(row["cols"]) for r in original)
        assert sha256(normalized(original)).hexdigest()==row["sha256"]
        assert grid(BATCH/"terminal"/row["file"])==original
        combined=[original[0]]
        for i,p in enumerate((x for x in parts if x["table"]==path.stem),1):
            file=BATCH/"terminal"/p["file"]
            exported=grid(file)
            assert int(p["part"])==i and len(exported)-1==int(p["rows"]) and exported[0]==combined[0]
            assert int(p["bytes"])==file.stat().st_size<=LIMIT
            combined.extend(exported[1:])
        assert combined==original
    print(f"PASS {len(selected)} real executions, {len(aliases)} replay aliases, {len(attempts)} receipts")
    if not args.metadata_only:
        print(f"PASS {len(raw)} original hashes and {len(deps)} dependency hashes")
    print(f"PASS {len(summary)} rows, {len(controls)} schedules and {len(parts)} terminal parts")
    print("PASS exact full-window IPC and 400-slice bitmasks, replay schedule hashes and fixed thresholds")

if __name__=="__main__":
    main()
