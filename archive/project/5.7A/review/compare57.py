#!/usr/bin/env python3
"""Pair raw-independent 5.7A reconstructions against assembled tables by case, slice, and input."""
from pathlib import Path
from fractions import Fraction as F
from collections import Counter,defaultdict
import gzip, csv, hashlib, argparse, json
from audit57 import HERE, ROOT, csvrows, dump, check

def data(path):
    with gzip.open(path,"rt",encoding="utf-8",newline="") as f:
        return list(csv.DictReader(f))

def expand(r):
    program,bank,role=r["case"].split("-")
    d=dict(r,program=program,layout=bank,role=role,base_case=program+"-"+bank+"-U",mask=format(int(r["mask"]),"x"),
           p_mask=r["p_valid"],s_mask=r["s_valid"],blocked=r["gate_idle"],isp=r["grant_isp"],display=r["grant_display"],
           npu0=r["grant0"],npu1=r["grant1"],tiles0=r["npu0_tiles"],tiles1=r["npu1_tiles"],
           work_loads=r["cpu0_commit_read"],work_stores=r["cpu0_commit_write"])
    for key in ("s_cpu","p_cpu","p_npu"):
        if d[key]=="-1":d[key]="NA"
    for i in range(4):
        d[f"reads{i}"]=r[f"cpu{i}_reads"]
        d[f"targets{i}"]=r[f"cpu{i}_targets"]
        for col in ("inst","cycles"):d[f"base_cpu{i}_{col}"]=r[f"u_cpu{i}_{col}"]
    for key in ("slots","grants"):d[f"dma_budget.{key}"]=r[key]
    return d

def whole(audit,records,proof):
    def total(col):return sum(int(v[col]) for v in records)
    base=audit["case"].endswith("-U")
    d={k:v for k,v in audit.items() if k!="longest_low"}
    d.update(longest_low_slices=audit["longest_low"],segments=len(records))
    for i in range(4):
        for s in ("inst","cycles"):
            for prefix in ("","base_"):
                key=f"{prefix}cpu{i}_{s}"
                d[key]=total(key)
        d[f"low{i}"]=sum((int(v["mask"],16)>>i)&1 for v in records)
        d[f"cpu{i}_ratio"]=float(F(audit[f"cpu{i}_ratio"]))
    ratios=[d[f"cpu{i}_ratio"] for i in range(4)]
    d.update(min_ipc=min(ratios),cpu_pass=int(min(map(lambda i:F(audit[f"cpu{i}_ratio"]),range(4)))>=F(9,10)))
    for i in range(2):
        d[f"max_gap{i}_us"]="" if base else int(audit[f"npu{i}_max_gap_ps"])/1000000
        d[f"npu{i}_requests"]=total(f"grant{i}")
        d[f"npu{i}_unfinished_delta"]=total(f"grant{i}")-20*total(f"tiles{i}")
        for kind,field in (("due","rasterLines"),("delivered","deliveredLines")):
            d[("display" if i else "isp")+"_"+kind]=total(f"stream{i}.{field}")
    for col in ("slots","grants","gate_idle","natural_idle","blocked0","blocked1","work_loads","work_stores",
                "work_IntMult","reads0","targets0","cpu0_target_ticks","cpu0_cross_targets","cpu0_cross_ticks"):
        d[col]=total(col)
    high=lambda row:row["P"]!="NA" and F(row["P"])>F(17,20)
    d.update(isp_requests=total("isp"),display_requests=total("display"),mapped_reads=proof["cpu0_mapped_reads"],
             off_map_reads=proof["cpu0_other_reads"],cpu0_marks=proof["cpu0_marks"],windows_blocked=proof["blocks"],
             gate_changes=sum(a["gate"]!=b["gate"] for a,b in zip(records,records[1:])),
             P_high=sum(map(high,records)),P_high_5_399=sum(map(high,records[4:399])),
             useful=total("work_stores" if records[0]["program"] in ("STREAM","PHASE") else "work_loads"))
    for key in ("P","S0","S"):d[key+"_valid"]=sum(v[key]!="NA" for v in records)
    for lim in (20,40,80):
        d[f"pass{lim}"]=int(audit["pass_unlimited"]=="1" and int(audit["low_slices"])<=lim)
    if base:
        for key in ("pass_unlimited","pass20","pass40","pass80"):d[key]=""
    return d

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--prelim",action="store_true")
    preliminary=ap.parse_args().prelim
    src=ROOT/"prelim" if preliminary else ROOT
    tab=src if preliminary else src/"tables"
    rev=HERE/"partial" if preliminary else HERE
    raw=defaultdict(list)
    for r in data(rev/"windows.csv.gz"):raw[r["case"]].append(expand(r))
    cases=6 if preliminary else 30
    check(len(raw)==cases and all(len(v)==400 for v in raw.values()),"review scope")
    counts=Counter(); mismatches=[];summary={};checked=[]
    def compare(case,k,a,b):
        for key,val in b.items():
            counts[case]+=1
            if key not in a or str(a[key])!=val:
                mismatches.append(dict(case=case,slice=k,field=key,audit=a.get(key,"<absent>"),main=val))
    observed=set()
    for m in data(src/"windows.csv.gz"):
        c,k=m["case"],int(m["slice"])
        if preliminary and c not in raw:continue
        observed.add((c,k))
        compare(c,k,raw[c][k-1],m)
    check(len(observed)==400*cases,"main coverage")
    bycase=lambda path:{r["case"]:r for r in csvrows(path)}
    proof=bycase(rev/"audit_receipts.csv")
    sm=bycase(tab/"summary.csv");masks=bycase(tab/"low_masks.csv")
    for case,v in bycase(rev/"summary.csv").items():
        d=whole(v,raw[case],proof[case]);summary[case]=d
        shared={k:v for k,v in sm[case].items() if k in d}
        check(len(shared)>=65,case,len(shared))
        before=counts[case]
        compare(case,"full",d,shared)
        compare(case,"mask",d,masks[case])
        checked.append(dict(case=case,windows=400,window_cells=before,summary_cells=counts[case]-before,
                            mismatches=sum(r["case"]==case for r in mismatches)))
    compare_count=0
    for x in csvrows(tab/"comparison.csv"):
        inp=x["input"]
        if inp+"-U" not in raw:continue
        compare_count+=1
        a,b=[summary[inp+"-"+role] for role in ("F40","P40")]
        pair=(a["pass40"],b["pass40"])
        expected=dict(classification={(0,0):"insufficient",(0,1):"rescued",(1,0):"lost",(1,1):"not_required"}[pair],
                      common_delta=int(b["tiles"])-int(a["tiles"]) if all(pair) else "NA")
        for name in ("useful","work_IntMult","low0","npu0_requests","npu1_requests"):
            expected["delta_"+name]=int(b[name])-int(a[name])
        compare(inp,"pair",expected,{k:x[k] for k in expected})
    check(compare_count*3==cases,"pair coverage")
    dump(rev,"comparison_checks.csv",checked)
    result=dict(cases=cases,windows=len(observed),pairs=compare_count,cells=sum(counts.values()),mismatches=len(mismatches))
    for k,item in (("main",src/"windows.csv.gz"),("audit",rev/"windows.csv.gz"),("summary",tab/"summary.csv")):
        result[k+"_sha256"]=hashlib.sha256(item.read_bytes()).hexdigest()
    dump(rev,"comparison_total.csv",[result])
    print(json.dumps(result))
    if mismatches:
        dump(rev,"mismatches.csv",mismatches)
        raise ValueError(mismatches[:3])

if __name__=="__main__":main()
