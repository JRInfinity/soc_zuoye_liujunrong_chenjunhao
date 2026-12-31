
"""Check compact exports, raw hashes and all 80 independently audited windows."""
import argparse
import hashlib
from pathlib import Path
from collections import defaultdict
from prepare import DIR, GEM5, GEM5_SHA, V41, V42, OLD41_SHA, OLD42_SHA, digest, read_csv
from run import plan, official, MODES
from deliver import matrix, render

def check(verify_raw):
    summaries=read_csv(DIR/"summary.csv")
    mixed=[r for r in summaries if r["mode"]!="cpu-only"]
    modes={r["case"]:r["mode"] for r in mixed}
    assert [r["case"] for r in summaries]==[e.case for e in plan("main")]
    assert len(summaries)==80 and len(mixed)==72
    coordinates={(r["seed"],r["layout"],r["hz"]) for r in summaries}
    assert len(coordinates)==8
    for coord in coordinates:
        assert {r["mode"] for r in summaries if (r["seed"],r["layout"],r["hz"])==coord}==set((*MODES,"cpu-only"))
    masks={r["case"]:r["low_mask"] for r in read_csv(DIR/"low_masks.csv")}
    tracks={r["case"]:r for r in read_csv(DIR/"feedback_tracks.csv")}
    base={r["case"]:r for r in summaries if r["mode"]=="cpu-only"}
    assert set(masks)==set(modes) and len(tracks)==32 and len(base)==8
    for r in summaries:
        f=DIR/r["run"]
        rows=read_csv(f/"segments_100us.csv")
        assert len(rows)==400
        assert all(int(z["slice"])==i and int(z["end_tick"])-int(z["begin_tick"])==100_000_000
                   for i,z in enumerate(rows,1))
        base_row=base[r["base_case"]]
        assert all(r[k]==base_row[k] for k in ("seed","layout","hz","roi_start_ps","roi_end_ps"))
        lost=sum(int(z["stream0.overflowLines"])+int(z["stream1.underflowLines"]) for z in rows)
        assert lost==int(r["isp_loss"])+int(r["display_loss"])
        full=[]
        for i in range(4):
            for stem in ("","base_"):
                for stat in ("inst","cycles"):
                    k=f"{stem}cpu{i}_{stat}"
                    assert sum(int(z[k]) for z in rows)==int(r[k]),(r["case"],k)
            full.append(10*int(r[f"cpu{i}_inst"])*int(r[f"base_cpu{i}_cycles"])<
                         9*int(r[f"base_cpu{i}_inst"])*int(r[f"cpu{i}_cycles"]))
        assert int(r["cpu_pass"])==int(not any(full))
        if r["mode"]=="cpu-only":
            assert not lost and r["slots"]==r["grants"]=="0" and not r["quality_pass"]
            continue
        assert int(r["quality_pass"])==int(not any(full) and not lost)
        assert sum(int(z["dma_budget.slots"]) for z in rows)==int(r["slots"])
        assert sum(int(z["dma_budget.grants"]) for z in rows)==int(r["grants"])
        independently=[]
        for z in rows:
            low=sum(1<<i for i in range(4) if 10*int(z[f"cpu{i}_inst"])*int(z[f"base_cpu{i}_cycles"])<
                                                  9*int(z[f"base_cpu{i}_inst"])*int(z[f"cpu{i}_cycles"]))
            independently.append(format(low,"x"))
        assert "".join(independently)==masks[r["case"]] and len(independently)==400
        assert sum(mask!="0" for mask in independently)==int(r["low_slices"])
        assert sum(int(mask,16).bit_count() for mask in independently)==int(r["low_core_slices"])
        if r["case"] in tracks:
            t=tracks[r["case"]]
            assert t["period_code"]=="".join(format((int(z["period"])-8)//4,"x") for z in rows)
            assert t["cores"]=="".join(z["dominant"] or "-" for z in rows)
            assert t["levels"]=="".join(z["level"] for z in rows)
            assert all(len(t[k])==400 for k in ("period_code","levels","cores"))
    assert all(r["different"]=="0" and r["dma_zero"]=="1" for r in read_csv(DIR/"baseline_negative_control.csv"))
    assert all(row["match"]=="1" for row in read_csv(DIR/"seed_fingerprints.csv"))
    raw=read_csv(DIR/"raw_files.csv")
    signatures=read_csv(DIR/"csv_fingerprints.csv")
    for r in signatures:
        entries=matrix(DIR/r["file"])
        assert len(entries)-1==int(r["rows"]) and len(entries[0])==int(r["columns"])
        assert hashlib.sha256(render(entries).encode()).hexdigest()==r["sha256"],r
    for r in read_csv(DIR/"inputs.csv"):
        assert digest(Path(r["path"]))==r["sha256"],r
    assert digest(GEM5)==GEM5_SHA and digest(V41/"csv_fingerprints.csv")==OLD41_SHA
    assert digest(V42/"csv_fingerprints.csv")==OLD42_SHA
    for r in raw:
        p=DIR/r["path"]
        assert p.stat().st_size==int(r["bytes"])
        if verify_raw:
            assert digest(p)==r["sha256"],r
    print(f"PASS 80 main runs, 32 live tracks, 72 low masks, 32000 coarse intervals, {len(raw)} raw files, "
          f"{len(signatures)} CSV fingerprints, raw hashes rechecked={int(verify_raw)}")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--verify-raw",action="store_true")
    check(p.parse_args().verify_raw)
