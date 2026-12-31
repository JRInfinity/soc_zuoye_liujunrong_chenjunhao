#!/usr/bin/env python3
"""Describe domain offsets using the already validated U integer records."""

from collections import Counter
import csv
from fractions import Fraction
import gzip

from verify_53a import HERE, rows, write


def main():
    calibration = {int(r["cpu"]): r for r in rows(HERE/"calibration_check.csv")}
    inputs = {r["case"]:r for r in rows(HERE/"input_audit.csv") if r["run_mode"]=="cpu-only"}
    sums = Counter()
    with gzip.open(HERE/"independent_ints.csv.gz","rt",encoding="utf-8",newline="") as f:
        for record in csv.DictReader(f):
            name=record["case"]
            if name not in inputs:
                continue
            j=int(record["cpu"])
            for field in ("targets","target_ticks","cross_targets","cross_ticks"):
                sums[(name,j,field)]+=int(record[field])
    result=[]
    for name, cfg in sorted(inputs.items()):
        for j in range(4):
            t=sums[name,j,"targets"]
            w=sums[name,j,"target_ticks"]
            ct=int(calibration[j]["targets"])
            cw=int(calibration[j]["target_ticks"])
            ratio=Fraction(w*ct,t*cw)
            result.append(dict(case=name,cpu=j,hz=cfg["hz"],phase_us=cfg["phase_us"],first_cpu3_us=cfg["first_cpu3"],
                               target_ticks=w,targets=t,cross_targets=sums[name,j,"cross_targets"],
                               cross_ticks=sums[name,j,"cross_ticks"],mean_ps=float(Fraction(w,t)),
                               calibration_mean_ps=float(Fraction(cw,ct)),ratio_n=ratio.numerator,
                               ratio_d=ratio.denominator,ratio=float(ratio)))
    assert len(result)==48
    write("calibration_offset.csv",result)
    print("48 U/core offsets from frozen calibration; min",min(r["ratio"] for r in result),
          "max",max(r["ratio"] for r in result))


if __name__=="__main__":
    main()
