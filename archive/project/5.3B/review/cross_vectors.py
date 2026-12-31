#!/usr/bin/env python3
"""Rebuild exact 5.3B overlaps from both portable CSV exports, without gem5."""

import argparse
from collections import Counter
import csv
from fractions import Fraction
from hashlib import sha256
import math
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REVIEW_NAMES = ("cpu0.data", "cpu1.data", "cpu2.data", "cpu3.data", "npu0", "npu1")
MAIN_NAMES = ("c0", "c1", "c2", "c3", "n0", "n1")
MIN_VALID = 32
LOW = Fraction(9,100)
HIGH = Fraction(1,4)


def require(condition, *details):
    if not condition:
        raise ValueError(details)


def records(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        require(reader.fieldnames and len(set(reader.fieldnames))==len(reader.fieldnames),path,"ambiguous or empty header")
        result=list(reader)
    require(all(None not in r and all(v is not None for v in r.values()) for r in result),path,"row length")
    return result


def registry(rows,key):
    result={r[key]:r for r in rows}
    require(len(result)==len(rows),key,"duplicate identifier")
    return result


def indexed(path,case,has_full):
    out={}
    for r in records(path):
        j=int(r["slice"])
        require(r["case"]==case and j not in out,path,r["case"],j,"identity or duplicate slice")
        out[j]=r
    require(set(out)==set(range(0 if has_full else 1,401)),path,"slice coverage",len(out))
    return out


def source_fields(row, names, tag):
    result=[]
    for name in names:
        data=row[name].split("|")
        require(len(data)==16 and all(v and v.isascii() and v.isdecimal() for v in data),tag,name,"16 nonnegative integer cells")
        result.append(tuple(map(int,data)))
    return tuple(result)


def class_pair(a):
    if a is None:
        return "NA","NA"
    if a<LOW:
        return "L","L"
    if a<HIGH:
        return "M","M"
    return ("H","M") if a==HIGH else ("H","H")


def measures(vectors):
    rates=[]
    n0,n1=vectors[4:]
    z0,z1=sum(n0),sum(n1)
    for c in vectors[:4]:
        count=sum(c)
        if min(count,z0,z1)<MIN_VALID:
            rates.append((None,None,None,None,"NA"))
            continue
        w0=sum(x*y for x,y in zip(c,n0,strict=True))
        w1=sum(x*y for x,y in zip(c,n1,strict=True))
        joint=count*z0*z1
        numerator=w0*z1-w1*z0
        ballot="0" if numerator*4>joint else "1" if numerator*4< -joint else "a"
        rates.append((Fraction(w0,count*z0),Fraction(w1,count*z1),Fraction(w0*z1+w1*z0,2*joint),
                      Fraction(numerator,joint),ballot))
    eligible=[(i,r[2]) for i,r in enumerate(rates) if r[2] is not None]
    leader=max(eligible,key=lambda x:(x[1],-x[0]),default=None)
    votes=Counter(v[4] for v in rates)
    choice="NA" if leader is None else "0" if votes["0"] and not votes["1"] else "1" if votes["1"] and not votes["0"] else "a"
    return rates,leader,votes,choice,sum(1<<i for i,_ in eligible)


def exact(actual,expected,tag):
    if expected is None:
        require(actual=="NA",tag,actual,"expected NA")
    else:
        require(actual and actual!="NA" and Fraction(actual)==expected,tag,actual,str(expected))


def approximate(actual,expected,tag):
    if expected is None:
        require(actual=="NA",tag,actual,"expected NA")
    else:
        require(actual!="NA" and math.isclose(float(actual),float(expected),rel_tol=1e-14,abs_tol=2e-16),
                tag,actual,str(expected))


def equivalent(actual,expected,tag):
    require(actual==str(expected),tag,actual,str(expected))


def check_row(case,j,left,right,vector,counts):
    tag=(case,j)
    result,leader,votes,choice,mask=measures(vector)
    a=None if leader is None else leader[1]
    owner="NA" if leader is None else leader[0]
    for i,(r0,r1,ai,di,vote) in enumerate(result):
        for prefix,stat in (("A",ai),("D",di)):
            name=f"{prefix}{i}"
            exact(left[name],stat,(*tag,"review",name))
            exact(right[name+"_exact"],stat,(*tag,"analysis",name+"_exact"))
            approximate(right[name],stat,(*tag,"analysis",name))
        for k,r in enumerate((r0,r1)):
            approximate(right[f"R{i}{k}"],r,(*tag,"analysis",f"R{i}{k}"))
        equivalent(left[f"vote{i}"],vote,(*tag,"review",f"vote{i}"))
        equivalent(right[f"vote{i}"],vote,(*tag,"analysis",f"vote{i}"))
    exact(left["A"],a,(*tag,"review","A"))
    exact(right["A_exact"],a,(*tag,"analysis","A_exact"))
    approximate(right["A"],a,(*tag,"analysis","A"))
    for row,name,value in ((left,"A_core",owner),(left,"vote",choice),(right,"leader",owner),(right,"choice",choice),
                           (right,"valid_mask",mask),(right,"qualified",mask.bit_count()),
                           (right,"vote0_count",votes["0"]),(right,"vote1_count",votes["1"])):
        equivalent(row[name],value,(*tag,name))
    for name,arr in zip(MAIN_NAMES,vector,strict=True):
        equivalent(right[name+"_services"],sum(arr),(*tag,name,"denominator count"))
    scope="full" if not j else "window"
    for name,val in (("A",a),("A0",result[0][2])):
        old,locked=class_pair(val)
        for suffix,target in (("band",old),("frozen",locked),("eq09",int(val==LOW)),("eq25",int(val==HIGH))):
            equivalent(right[f"{name}_{suffix}"],target,(*tag,name,suffix))
        counts[f"{scope}_{name}_valid"]+=val is not None
        counts[f"{scope}_{name}_eq09"]+=val==LOW
        counts[f"{scope}_{name}_eq25"]+=val==HIGH
        counts[f"{scope}_{name}_class_changed"]+=old!=locked
    counts["eligible_core_rows"]+=mask.bit_count()
    counts[f"{scope}_choice_{choice}"]+=1


def check_case(case,attempt):
    require(attempt.startswith("attempt-") and attempt.removeprefix("attempt-").isdigit(),case,attempt,"local attempt path")
    one=HERE/"cases"/case/attempt/"distribution.csv"
    analysis=ROOT/"analysis"/case/attempt
    two=analysis/"overlap_100us.csv"
    three=analysis/"overlap_full.csv"
    a=indexed(one,case,has_full=True)
    b=indexed(two,case,has_full=False)
    full=records(three)
    require(len(full)==1 and full[0]["case"]==case,three,"full row identity")
    b[0]=full[0]
    totals=[[0]*16 for _ in MAIN_NAMES]
    counts=Counter()
    for j in range(401):
        lhs=source_fields(a[j],REVIEW_NAMES,(case,j,"review"))
        rhs=source_fields(b[j],MAIN_NAMES,(case,j,"analysis"))
        if lhs!=rhs:
            raise ValueError((case,j,"physical vector mismatch",[(n,x,y) for n,x,y in zip(MAIN_NAMES,lhs,rhs,strict=True) if x!=y]))
        check_row(case,j,a[j],b[j],lhs,counts)
        if j:
            for i,v in enumerate(lhs):
                for bank,n in enumerate(v):
                    totals[i][bank]+=n
    require(source_fields(a[0],REVIEW_NAMES,case)==tuple(tuple(v) for v in totals),case,"whole vectors versus sum of 400 windows")
    row=dict(case=case,attempt=attempt,windows=400,whole_windows=1,vectors=401*6,cells=401*6*16,
             exact_values=401*9,eligible_core_rows=counts["eligible_core_rows"],differences=0)
    for scope in ("full","window"):
        for name in ("A","A0"):
            for metric in ("valid","eq09","eq25","class_changed"):
                k=f"{scope}_{name}_{metric}"
                row[k]=counts[k]
        for token in ("0","1","a","NA"):
            k=f"{scope}_choice_{token}"
            row[k]=counts[k]
    return row|{"distribution_sha256":sha256(one.read_bytes()).hexdigest(),
                "overlap_100us_sha256":sha256(two.read_bytes()).hexdigest(),
                "overlap_full_sha256":sha256(three.read_bytes()).hexdigest()}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--partial",action="store_true",help="save the audited subset to partial-cross_vectors.csv")
    mode.add_argument("--check",action="store_true",help="require all 48 cases and compare the existing receipt read-only")
    args=parser.parse_args()
    registered=registry([r for r in records(ROOT/"manifest.csv") if r["kind"]=="main"],"case")
    selected=registry(records(HERE/"independent.csv"),"case")
    require(len(registered)==48 and set(selected)<=registered.keys(),"different registered population",len(registered),len(selected))
    require(len(selected)==48 or args.partial,"all 48 independently audited cases required",len(selected))
    require(bool(selected),"no independently audited cases")
    reports=[check_case(case,selected[case]["attempt"]) for case in registered if case in selected]
    output=HERE/("partial-cross_vectors.csv" if args.partial else "cross_vectors.csv")
    if args.check:
        stored=records(output)
        expect=[{k:str(v) for k,v in row.items()} for row in reports]
        require(stored==expect,output,"stored receipt disagrees with recomputation")
    else:
        with output.open("w",encoding="utf-8",newline="") as f:
            w=csv.DictWriter(f,list(reports[0]),lineterminator="\n")
            w.writeheader()
            w.writerows(reports)
    print("PASS",len(reports),"cases",sum(r["windows"] for r in reports),"short windows",sum(r["cells"] for r in reports),
          "rank/bank integer cells",sha256(output.read_bytes()).hexdigest())


if __name__=="__main__":
    main()
