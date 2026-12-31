"""Read-only independent integrity and paired numerical verification."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import gzip
from hashlib import sha256

from plan import BATCH,PROJECT,BINARY,BINARY_SHA,mains
from run import digest
from native_support import csv_rows
from seal_44c import encoded,normalize


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--raw",action="store_true")
    ap.add_argument("--jobs",type=int,default=6)
    args=ap.parse_args()
    assert digest(BINARY)[1]==BINARY_SHA
    lookup={c.name:c for c in mains()}
    summary=csv_rows(BATCH/"summary.csv")
    masks={r["case"]:r["low_mask"] for r in csv_rows(BATCH/"low_masks.csv")}
    records={r["case"]:r for r in csv_rows(BATCH/"quality.csv")}
    assert len(summary)==len(masks)==len(records)==len(lookup)==280
    assert {r["case"] for r in summary}==set(masks)==set(records)==set(lookup)
    raw={}
    for r in summary:
        case=lookup[r["case"]]
        raw[case.name]=csv_rows(BATCH/r["run"]/"segments_100us.csv")
        assert len(raw[case.name])==400
    for r in summary:
        case=lookup[r["case"]]
        a,b=raw[case.name],raw[r["base_case"]]
        assert r["base_case"]==case.base_case
        letters=[]
        all_ratios=[]
        for x,y in zip(a,b,strict=True):
            assert x["end_tick"]==y["end_tick"] and x["begin_tick"]==y["begin_tick"]
            part=[(int(x[f"cpu{i}_inst"])*int(y[f"cpu{i}_cycles"]),
                   int(y[f"cpu{i}_inst"])*int(x[f"cpu{i}_cycles"])) for i in range(4)]
            all_ratios.extend(Fraction(num,den) for num,den in part)
            letters.append(format(sum(1<<i for i,(num,den) in enumerate(part) if 10*num<9*den),"x"))
        assert "".join(letters)==masks[case.name]
        assert int(r["low_slices"])==sum(x!="0" for x in letters)
        assert int(r["low_core_slices"])==sum(int(x,16).bit_count() for x in letters)
        assert float(r["worst_short"])==float(min(all_ratios))
        passing=True
        for i in range(4):
            q=[sum(int(z[f"cpu{i}_{k}"]) for z in horizon) for horizon in (a,b) for k in ("inst","cycles")]
            num,den=q[0]*q[3],q[1]*q[2]
            assert float(r[f"cpu{i}_ratio"])==float(Fraction(num,den))
            passing &= 10*num>=9*den
        if case.mode!="cpu-only":
            assert int(r["quality_pass"])==int(passing and not (int(r["isp_loss"]) or int(r["display_loss"])))
            assert all(int(r[f"{k}_due"])==case.hz*1080//25 for k in ("isp","display"))
    print("280 paired windows and 112000 exact 100 us masks PASS",flush=True)
    checks=csv_rows(BATCH/"dose.csv")
    assert len(checks)==260
    for c in checks:
        assert int(c["slots"])==sum(int(c[k]) for k in ("n0","n1","video","blocked","natural"))
        masked=sum(int(c[f"mask{i}_us"]) for i in range(2))
        intended=4800 if c["mode"]=="probe" else 0 if c["mode"].startswith("fixed") else 20000
        assert masked==intended
    print("260 mixed gate and dose records PASS",flush=True)
    directory=BATCH/"terminal"
    parts=csv_rows(directory/"parts.csv")
    for t in csv_rows(directory/"fingerprints-part01.csv"):
        path=BATCH/t["file"]
        source=normalize(path)
        assert len(source)-1==int(t["rows"]) and len(source[0])==int(t["columns"])
        assert sha256(encoded(source)).hexdigest()==t["sha256"]
        head,*data=source
        recovered=[]
        for p in (p for p in parts if p["table"]==path.stem):
            chunk=(directory/p["file"]).read_bytes()
            assert sha256(chunk).hexdigest()==p["sha256"] and len(chunk)==int(p["bytes"])<=11500
            first,*rows=normalize(directory/p["file"])
            assert first==head and int(p["first_row"])==len(recovered)+1
            recovered.extend(rows)
            assert len(recovered)==int(p["last_row"])
        assert recovered==data
    print(f"{len(parts)} normalized terminal parts PASS",flush=True)
    if args.raw:
        ledger=csv_rows(BATCH/"raw_files.csv")
        def item(r):
            n,h=digest(BATCH/r["path"],gzip.open if r["codec"]=="gzip" else open)
            assert (n,h)==(int(r["raw_bytes"]),r["raw_sha256"]),r["path"]
            return n
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            total=sum(pool.map(item,ledger))
        print(f"{len(ledger)} original files, {total} raw bytes PASS",flush=True)
        from pathlib import Path
        for r in (*csv_rows(BATCH/"dependencies.csv"),*csv_rows(BATCH/"reference_raw_files.csv")):
            p=Path(r["path"])
            n,h=digest(p if p.is_absolute() else PROJECT/p)
            assert (n,h)==(int(r["bytes"]),r["sha256"]),r["path"]
            if r.get("codec")=="gzip":
                raw_size,raw_hash=digest(p if p.is_absolute() else PROJECT/p,gzip.open)
                assert (raw_size,raw_hash)==(int(r["raw_bytes"]),r["raw_sha256"]),r["path"]
        print("All historical references and binary/source dependencies PASS",flush=True)


if __name__=="__main__":
    main()

