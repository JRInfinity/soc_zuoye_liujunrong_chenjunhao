"""Independent read-only counter, mapping, scope and file-receipt verification."""
import argparse
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import sha256
import json
from pathlib import Path

from address_layout import PAGE,VA,decode
from native_support import csv_rows,table
from pulse_44b import at,series
from runner_support import BATCH,digest
from schedule import ARM,G,HOLD,LAYOUTS,T
from seal_44a import grid as read_table, normalized

PARENT=BATCH.parent

def rows(name):
    return csv_rows(BATCH/(name+".csv"))

def compare_summary():
    summary=rows("summary")
    assert len(summary)==96
    index={r["case"]:r for r in summary}
    cached_seg={}
    for l in LAYOUTS:
        c=index[l+"-U"]
        cached_seg[l]=csv_rows(BATCH/c["run"]/"segments_100us.csv")
    for r in summary:
        run=BATCH/r["run"]
        assert r["attempt"]==run.name
        info=json.loads((run/"receipt.json").read_text())
        assert info["exit"]==0 and info["archive"]=="verified" and info["case"]==r["case"]
        assert r["base_case"]==r["layout"]+"-U" and index[r["base_case"]]["run"]==r["base_run"]
        exact=csv_rows(run/"segments_100us.csv")
        base=cached_seg[r["layout"]]
        assert len(exact)==len(base)==100
        verdict=True
        mask=[0]*100
        for i in range(4):
            j=f"cpu{i}_inst"
            k=f"cpu{i}_cycles"
            terms=[]
            for seq,prefix in ((exact,""),(base,"base_")):
                for name in (j,k):
                    value=sum(int(s[name]) for s in seq)
                    assert value==int(r[prefix+name])
                    terms.append(value)
            n,p,m,q=terms
            verdict&=10*n*q>=9*m*p
            assert abs(float(r[f"cpu{i}_ratio"])-n*q/(m*p))<1e-15
            for pos,(f,a) in enumerate(zip(exact,base,strict=True)):
                assert f["begin"]==a["begin"] and f["end"]==a["end"] and int(f[k])==int(a[k])==100000
                if 10*int(f[j])*int(a[k])<9*int(a[j])*int(f[k]):
                    mask[pos]|=1<<i
        assert r["low_mask"]=="".join(format(d,"x") for d in mask)
        assert int(r["low_slices"])==sum(d>0 for d in mask)
        assert int(r["low_core_slices"])==sum(d.bit_count() for d in mask)
        n=json.loads((run/"audit.json").read_text())
        for v in ("isp","display"):
            for k in ("due","delivered","loss"):
                assert n[f"{v}_{k}"]==int(r[f"{v}_{k}"])
        if r["kind"]!="U":
            assert int(r["joint_pass"])==int(verdict and int(r["isp_loss"])+int(r["display_loss"])==0)
        else:
            assert r["joint_pass"]==""
    return len(index)

def compare_windows():
    per_dose={(r["input"],int(r["t"]),r["arm"]):r for r in rows("dose")}
    per_arm={(r["layout"],int(r["t"]),r["arm"]):r for r in rows("case_map")}
    per_cpu={(r["layout"],int(r["t"]),int(r["cpu"])):r for r in rows("paired")}
    per_service=defaultdict(Counter)
    for r in rows("service"):
        assert int(r["total"])==sum(int(r[k]) for k in ("hit","closed","conflict"))
        per_service[r["input"],int(r["t"]),r["arm"]][r["rw"]]+=int(r["total"])
    assert len(per_dose)==len(per_service)==96 and len(per_arm)==120 and len(per_cpu)==96
    for l in LAYOUTS:
        for t in T:
            for arm in ("u","a","b0","b1","b01"):
                k=l,t,arm
                s=series(BATCH/per_arm[k]["run"])
                a,b=(at(s,t+d) for d in (G,HOLD))
                for i in range(4):
                    raw=b["cpu"][i]["inst"]-a["cpu"][i]["inst"]
                    assert raw==int(per_cpu[l,t,i][arm])
                if arm=="u":
                    continue
                assert a["after"]==list(map(int,ARM[arm]))
                a_gate,b_gate=a["gate"],b["gate"]
                d={k:b_gate[k]-a_gate[k] for k in a_gate}
                r=per_dose[k]
                for field,expected in dict(slots=d["slots"],video=d["grant_isp"]+d["grant_display"],
                        n0=d["grant0"],n1=d["grant1"],blocked=d["blocked0"]+d["blocked1"],
                        replaced=d["borrowed0"]+d["borrowed1"],forced_idle=d["gate_idle"],
                        natural_idle=d["natural_idle"]).items():
                    assert int(r[field])==expected,(k,field)
                actual=Counter()
                for (name,di),src in b["source"].items():
                    actual["W" if di else "R"]+=src["scheduled"]-a["source"][name,di]["scheduled"]
                assert actual==per_service[k]
        print(l,"half-open service and CPU integers PASS",flush=True)
    return len(per_dose)

def compare_maps():
    m=rows("layouts");np=rows("npu_pages");cp=rows("cpu_pages")
    assert (len(m),len(np),len(cp))==(12,408,2048)
    assert len({r["other_sha256"] for r in m})==1
    cpu_pages=defaultdict(dict)
    for r in cp:
        i,pa=int(r["idx"]),int(r["pa"])
        row,rank,bank,off=decode(pa)
        assert pa%PAGE==0 and int(r["va"])==VA+PAGE*i and (row,rank,bank,off)==tuple(int(r[k]) for k in ("row","rank","bank","offset"))
        cpu_pages[r["cpu_layout"]][i]=pa
    for l in LAYOUTS:
        by_npu=defaultdict(dict)
        for r in np:
            if r["layout"]!=l:
                continue
            page=int(r["page"]);pa=int(r["pa"])
            assert pa%PAGE==0 and decode(pa)==tuple(int(r[k]) for k in ("row","rank","bank","offset"))
            by_npu[int(r["npu"])][page]=pa
        tracked=cpu_pages[l[0]]
        assert len(set(tracked.values())|set(by_npu[0].values())|set(by_npu[1].values()))==1058
        for r in rows("summary"):
            if r["layout"]!=l:
                continue
            data=json.loads((BATCH/r["run"]/"mapping.json").read_text())
            assert data["cpu_pages"]==[tracked[i] for i in range(1024)] and data["cached"]
            assert data["npu_pages"]==[[d[j] for j in range(17)] for d in (by_npu[0],by_npu[1])]
    return len(np)+len(cp)

def compare_parts():
    target=BATCH/"terminal"
    records=csv_rows(target/"parts.csv")
    groups=defaultdict(list)
    for r in records:
        f=target/r["file"]
        content=f.read_bytes()
        assert len(content)==int(r["bytes"])<=11500 and sha256(content).hexdigest()==r["sha256"]
        assert len(read_table(f))==int(r["rows"])+1
        groups[r["table"]].append((int(r["part"]),f))
    for sig in csv_rows(target/"fingerprints.csv"):
        label=Path(sig["file"]).stem
        data=[]
        for i,f in sorted(groups[label]):
            chunk=read_table(f)
            if i>1:
                assert chunk[0]==data[0]
            data.extend(chunk[i>1:])
        assert len(data)==int(sig["rows"])+1 and len(data[0])==int(sig["cols"])
        merged=normalized(data)
        assert merged==(target/sig["file"]).read_bytes() and sha256(merged).hexdigest()==sig["sha256"]
    return len(records)

def full_files(name):
    def verify(r):
        file=Path(r["path"])
        if not file.is_absolute():
            file=PARENT/file
        assert file.stat().st_size==int(r.get("archive_bytes",r.get("bytes"))),file
        actual=digest(file,gzip.open if r.get("codec")=="gzip" else open)
        assert actual==(int(r.get("raw_bytes",r.get("bytes"))),r.get("raw_sha256",r.get("sha256"))),file
        return actual[0]
    raw=rows(name)
    with ThreadPoolExecutor(max_workers=6) as executor:
        total=sum(executor.map(verify,raw))
    return len(raw),total

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--core",action="store_true")
    p.add_argument("--no-raw",action="store_true")
    p.add_argument("--record",action="store_true")
    args=p.parse_args()
    assert not args.record or args.core
    number=compare_summary()
    windows=compare_windows()
    mapped=compare_maps()
    assert len(rows("regression"))==2 and all(r["result"]=="PASS" for r in rows("regression"))
    assert len(rows("functional"))==26 and all(r["result"]=="PASS" for r in rows("functional"))
    assert len(rows("negative"))==12 and all(r["diff_fields"]=="0" for r in rows("negative"))
    assert len(rows("prefix"))==72 and all(r["diff_a"]=="0" for r in rows("prefix"))
    result=[dict(audit=k,count=n,bytes="",status="PASS") for k,n in (
        ("exact_summary",number),("paired_dose_service",windows),("mapped_physical_pages",mapped),
        ("regression",2),("ring_and_chain",26),("negative",12),("prefix",72))]
    if not args.core:
        result.append(dict(audit="terminal_parts",count=compare_parts(),bytes="",status="PASS"))
        if not args.no_raw:
            for k in ("raw_files","reference_raw_files","dependencies"):
                n,sz=full_files(k)
                result.append(dict(audit=k,count=n,bytes=sz,status="PASS"))
    if args.record:
        table(BATCH/"quality.csv",result)
    for r in result:
        print(f"{r['audit']} count={r['count']} bytes={r['bytes']} {r['status']}",flush=True)

if __name__=="__main__":
    main()
