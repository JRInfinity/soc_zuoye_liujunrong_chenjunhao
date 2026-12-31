"""Read-only audit of delivered files, integer contrasts and original receipt hashes."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import sha256
import json
from pathlib import Path

from audit_cases import START
from native_support import US, csv_rows, table
from prefix_check import read_series
from runner_support import BATCH, digest, frozen
from schedule import ARM, G, ONSETS, WINDOWS
from seal_44a import grid, normalized

ROOT=BATCH.parent

def resolved(path):
    p=Path(path)
    return p if p.is_absolute() else ROOT/p

def files(path, jobs):
    records=csv_rows(path)
    def check(r):
        p=resolved(r["path"])
        opener=gzip.open if r.get("codec")=="gzip" else open
        assert p.stat().st_size==int(r.get("archive_bytes",r.get("bytes"))),p
        expected=(int(r.get("raw_bytes",r.get("bytes"))),r.get("raw_sha256",r.get("sha256")))
        assert digest(p,opener)==expected,p
        return expected[0]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        size=sum(pool.map(check,records))
    return len(records),size

def check_summary(summary):
    summary_index={r["case"]:r for r in summary}
    native={}
    segments_cache={}
    for r in summary:
        path=BATCH/r["run"]
        with (path/"audit.json").open() as f:
            audit=json.load(f)
        assert r["attempt"]==path.name and r["role"]!="" and audit["case"]==r["case"]
        current=csv_rows(path/"segments_100us.csv")
        base=summary_index[r["base_case"]]
        if base["case"] not in segments_cache:
            segments_cache[base["case"]]=csv_rows(BATCH/base["run"]/"segments_100us.csv")
        reference=segments_cache[base["case"]]
        assert len(current)==len(reference)==100
        mask=[]
        is_ok=True
        for i in range(4):
            terms=[]
            for src,prefix in ((current,""),(reference,"base_")):
                for counter in ("inst","cycles"):
                    key=f"cpu{i}_{counter}"
                    value=sum(int(s[key]) for s in src)
                    assert value==int(r[prefix+key])
                    if not prefix:
                        assert value==audit[key]
                    terms.append(value)
            x,p,y,q=terms
            is_ok&=10*x*q>=9*y*p
            assert abs(float(r[f"cpu{i}_ratio"])-x*q/(y*p))<1e-15
        for a,b in zip(current,reference,strict=True):
            assert a["begin"]==b["begin"] and a["end"]==b["end"]
            lo=0
            for i in range(4):
                x,p,y,q=(int(v[f"cpu{i}_{key}"]) for v in (a,b) for key in ("inst","cycles"))
                if 10*x*q<9*y*p:
                    lo|=1<<i
            mask.append(lo)
        assert r["low_mask"]=="".join(format(x,"x") for x in mask)
        assert int(r["low_slices"])==sum(x!=0 for x in mask)
        assert int(r["low_core_slices"])==sum(x.bit_count() for x in mask)
        for name in ("isp","display"):
            for k in ("due","delivered","loss"):
                assert int(r[f"{name}_{k}"])==audit[f"{name}_{k}"]
        assert (r["joint_pass"]=="") if r["kind"]=="U" else int(r["joint_pass"])==int(
            is_ok and int(r["isp_loss"])+int(r["display_loss"])==0)
        native[r["case"]]=audit
    return native

def check_paired(source, selected):
    by_window=defaultdict(dict)
    for r in csv_rows(source/"paired.csv"):
        key=r["input"],int(r["t"]),int(r["w"])
        assert r["cpu"] not in by_window[key]
        by_window[key][r["cpu"]]=r
    by_dose={(r["input"],int(r["t"]),r["arm"]):r for r in csv_rows(source/"dose.csv")}
    by_service=defaultdict(Counter)
    for r in csv_rows(source/"service.csv"):
        k=(r["input"],int(r["t"]),r["arm"])
        assert int(r["total"])==sum(int(r[x]) for x in ("hit","closed","conflict"))
        by_service[k][r["rw"]]+=int(r["total"])
    cases={(r["input"],int(r["t"]),r["arm"]):r for r in csv_rows(source/"case_map.csv")}
    n=sum(map(len,selected.values()))
    assert len(by_window)==n*3 and len(by_dose)==len(by_service)==n*6 and len(cases)==n*7
    for load,times in selected.items():
        refs={arm:read_series(frozen(f"{load}-{arm.upper()}")) for arm in ("a","u")}
        for t in times:
            for arm in ("u","a","b0","b1","r0","r1","b01"):
                identity=cases[load,t,arm]
                _,early,_,_=refs[arm] if arm in refs else read_series(BATCH/identity["run"])
                first=early[START+(t+G)*US]
                for w in WINDOWS:
                    final=early[START+(t+G+w)*US]
                    for idx,a in enumerate(first["cpu"]):
                        assert int(by_window[load,t,w][str(idx)][arm])==final["cpu"][idx]["inst"]-a["inst"]
                if arm=="u":
                    continue
                r=by_dose[load,t,arm]
                delta={k:final["gate"][k]-first["gate"][k] for k in final["gate"]}
                for key,value in dict(slots=delta["slots"],n0=delta["grant0"],n1=delta["grant1"],
                    video=delta["grant_isp"]+delta["grant_display"],blocked=delta["blocked0"]+delta["blocked1"],
                    replaced=delta["borrowed0"]+delta["borrowed1"],forced_idle=delta["gate_idle"],
                    natural_idle=delta["natural_idle"]).items():
                    assert int(r[key])==value,(load,t,arm,key,r[key],value)
                assert first["after"]==list(map(int,ARM[arm]))
                for idx in (0,1):
                    assert int(r[f"tiles{idx}"])==final["npu"][idx]["complete_lifetime"]-first["npu"][idx]["complete_lifetime"]
                mem=Counter()
                for k,b in final["source"].items():
                    mem["W" if k[1] else "R"]+=b["scheduled"]-first["source"][k]["scheduled"]
                assert mem==by_service[load,t,arm],(load,t,arm,mem,by_service[load,t,arm])
        print(f"{load} exact count, mask and per-window DRAM source reconciliation: PASS",flush=True)
    return len(cases),len(by_dose)

def check_terminal():
    path=BATCH/"terminal"
    parts=defaultdict(list)
    for r in csv_rows(path/"parts.csv"):
        p=path/r["file"]
        b=p.read_bytes()
        assert len(b)==int(r["bytes"])<=11500 and sha256(b).hexdigest()==r["sha256"]
        assert len(grid(p))==int(r["rows"])+1
        parts[r["table"]].append((int(r["part"]),p))
    for r in csv_rows(path/"fingerprints.csv"):
        combined=[]
        for i,p in sorted(parts[Path(r["file"]).stem]):
            partial=grid(p)
            if i>1:
                assert combined[0]==partial[0]
            combined.extend(partial[i>1:])
        assert len(combined)==int(r["rows"])+1 and len(combined[0])==int(r["cols"])
        full=normalized(combined)
        assert sha256(full).hexdigest()==r["sha256"] and full==(path/r["file"]).read_bytes()
    return sum(map(len,parts.values()))

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--jobs",type=int,default=6)
    p.add_argument("--no-raw-hash",action="store_true")
    p.add_argument("--load",choices=("D","V"))
    p.add_argument("--core",action="store_true",help="integer counts and measured window audit only")
    p.add_argument("--record",action="store_true")
    args=p.parse_args()
    assert not args.load or (args.core and not args.record)
    source=BATCH/("interim_"+args.load) if args.load else BATCH
    selected={args.load:ONSETS[args.load]} if args.load else ONSETS
    summary=csv_rows(source/"summary.csv")
    check_summary(summary)
    n_cases,n_dose=check_paired(source,selected)
    pref=csv_rows(source/"prefix.csv")
    assert len(pref)==n_dose*2//3 and all(r["prefix_match"]=="1" and r["diff_a"]==r["diff_b01"]=="0" for r in pref)
    rows=[dict(audit=name,count=count,bytes="",status="PASS")
          for name,count in (("summary_integer_masks",len(summary)),("paired_int_counts",n_dose*2),
                             ("half_open_case_links",n_cases),("gate_and_dram_windows",n_dose),("same_prefix",len(pref)))]
    if not args.core:
        assert not args.record,"Write quality at core stage before making terminal fingerprints"
        rows.append(dict(audit="terminal_parts",count=check_terminal(),bytes="",status="PASS"))
        if not args.no_raw_hash:
            for name in ("raw_files","reference_raw_files","dependencies"):
                count,n=files(BATCH/(name+".csv"),args.jobs)
                rows.append(dict(audit=name,count=count,bytes=n,status="PASS"))
    if args.record:
        table(BATCH/"quality.csv",rows)
    for r in rows:
        print(f"{r['audit']} count={r['count']} bytes={r['bytes']} {r['status']}",flush=True)

if __name__=="__main__":
    main()
