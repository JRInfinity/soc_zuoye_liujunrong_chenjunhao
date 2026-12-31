"""Cross-check per-core IPC ratios, NPU gaps and total gate opportunities."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import csv
import math

from audit import bycase, eq, rows

DATA=Path(__file__).resolve().parent/"data"
NAMES=("per_unit_screen.csv","per_unit_long_multi.csv")


def key(row):
    return row["scope"],row["policy"],int(row["fps"]),int(row["cycles"])


def unit_info(raw):
    cpu=[float(raw[f"cpu{i}_ratio"]) for i in range(4)]
    gap=[float(raw[f"max_gap{i}_us"]) for i in (0,1)]
    slots,grants = int(raw["slots"]),int(raw["grants"])
    assert all(math.isfinite(x) and x>0 for x in cpu+gap)
    assert 0 < grants <= slots
    return dict(ipc=cpu,gaps=gap,slots=slots,grants=grants)


def checked_index(records, directory=DATA):
    rows_out=[]
    for filename in NAMES:
        with (directory/filename).open("r",encoding="utf-8-sig",newline="") as f:
            batch=list(csv.DictReader(f))
        assert batch and all(None not in r and all(r.values()) for r in batch)
        rows_out.extend(batch)
    details={key(r):unit_info(r) for r in rows_out}
    assert len(rows_out)==len(details)==len(records)
    assert set(details)=={key(r) for r in records}
    for r in records:
        u=details[key(r)]
        assert abs(min(u["ipc"])-float(r["min_ipc"]))<=5.1e-8, (key(r),u["ipc"],r["min_ipc"])
        assert max(u["gaps"])<=int(r["window_us"])
    return details


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    records=rows("boundary.csv")
    details=checked_index(records)
    lookup={"g1024":"guard1024","g512":"guard512","service6":"service6","service4":"slack","rt":"rt"}
    for row in bycase("guard_closed.csv").values():
        d=details["long",lookup[row["variant"]],int(row["fps"]),16]
        for i,ipc in enumerate(d["ipc"]):
            assert abs(ipc-float(row[f"cpu{i}_ratio"]))<=5.1e-8
        for i,gap in enumerate(d["gaps"]):
            eq(gap,row[f"npu{i}_max_gap_us"])
        for attr in ("slots","grants"):
            eq(d[attr],row[attr])
    print(f"{len(details)} matched per-unit records, 15 checked against the full-precision development table.")
    for s in ("screen","long","multi"):
        group=[d for k,d in details.items() if k[0]==s]
        minima=Counter(d["ipc"].index(min(d["ipc"])) for d in group)
        print(s,"minimum IPC on CPU 0/1/2/3 (first tied core):", [minima[i] for i in range(4)],
              "largest NPU gap in us:", max(max(r["gaps"]) for r in group))


if __name__=="__main__":
    main()
