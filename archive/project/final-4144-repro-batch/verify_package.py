"""Offline, read-only verification of a freshly extracted lightweight package."""
from collections import defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import re

HERE=Path(__file__).resolve().parent

def records(path):
    with path.open(encoding="utf-8-sig",newline="") as input_:
        yield from csv.DictReader(input_)

def normalized(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.reader(f))
    output=io.StringIO(newline="")
    csv.writer(output,lineterminator="\n").writerows(rows)
    return len(rows)-1,len(rows[0]),hashlib.sha256(output.getvalue().encode("utf-8")).hexdigest()

def sha(path):
    with path.open("rb") as f:
        h=hashlib.sha256()
        for block in iter(lambda:f.read(4*1024*1024),b""):
            h.update(block)
        return h.hexdigest()

def links():
    root=HERE/"README.md"
    paths=re.findall(r"\[[^\]]+\]\(([^)]+)\)",root.read_text(encoding="utf-8"))
    for path in paths:
        assert (HERE/path).exists(),path

def verify():
    files=list(records(HERE/"_manifest.csv"))
    paths={x["file"] for x in files}
    actual={p.relative_to(HERE).as_posix() for p in HERE.rglob("*") if p.is_file()}
    assert len(files)==len(paths) and actual==paths|{"_manifest.csv"},(actual-paths,paths-actual)
    for row in files:
        p=HERE/row["file"]
        assert p.stat().st_size==int(row["bytes"]) and sha(p)==row["sha256"],row
    print("offline content",len(files),"file bytes+SHA256 PASS")
    links()

    specs=json.loads((HERE/"stages.json").read_text(encoding="utf-8"))
    groups=defaultdict(list)
    for status in records(HERE/"table_details.csv"):
        path=HERE/status["normalized_path"]
        n,c,d=normalized(path)
        assert (n,c,d)==(int(status["rows"]),int(status["cols"]),status["sha256"]),status
        spec=next(x for x in specs if x["stage"]==status["stage"])
        batch=HERE/"project"/spec["batch"]
        sources=[batch/name for name in status["sources"].split("|")]
        if len(sources)==1:
            assert normalized(sources[0])==(n,c,d),status
        else:
            combined=[]
            for source in sources:
                with source.open(encoding="utf-8-sig",newline="") as i:
                    rows=list(csv.reader(i))
                if combined:
                    assert combined[0]==rows[0],source
                    combined.extend(rows[1:])
                else:
                    combined=rows
            out=io.StringIO(newline="")
            csv.writer(out,lineterminator="\n").writerows(combined)
            assert hashlib.sha256(out.getvalue().encode()).hexdigest()==d,status
        groups[status["stage"]].append((status["stage"],status["filename"],str(n),str(c),d))
    for row in records(HERE/"table_proof.csv"):
        data=sorted(groups[row["stage"]])
        assert len(data)==int(row["checked"])==int(row["tables"])
        assert sum(int(r[2]) for r in data)==int(row["rows"])
        assert not int(row["missing"]) and not int(row["mismatches"])
        digest=hashlib.sha256("".join("\t".join(r)+"\n" for r in data).encode()).hexdigest()
        assert digest==row["table_sha256"]
    print("offline table proof",sum(map(len,groups.values())),"actual CSV sources PASS")

    arrivals=defaultdict(dict)
    for row in records(HERE/"launches.csv"):
        stage,case,attempt=row["stage"],row["case"],row["attempt"]
        assert (case,attempt) not in arrivals[stage],row
        arrivals[stage][case,attempt]=row
    for spec in specs:
        stage=spec["stage"]
        folder=HERE/"project"/spec["batch"]
        rows=list(records(folder/spec["receipts"]))
        if stage=="41":
            rows.extend(records(folder/"failed_receipts.csv"))
        assert len(rows)==len(arrivals[stage])
        for raw in rows:
            actual=arrivals[stage][raw["case"],raw["attempt"]]
            assert actual["accepted"]==(raw.get("accepted") or raw["selected"]),raw
            planned=raw.get("stats_sha256") or raw.get("stats.txt_sha256") or raw.get("stats_txt_sha256")
            if actual["accepted"]=="1":
                assert actual["exit"]=="0" and actual["stats_sha256"]==planned,raw
                planned=raw.get("command_sha256") or raw.get("command.txt_sha256") or raw.get("command_txt_sha256")
                assert actual["command_sha256"]==planned,raw
                p=HERE/"project"/actual["command_path"]
                assert sha(p)==planned,p
    for row in records(HERE/"launch_proof.csv"):
        stage=row["stage"]
        data=arrivals[stage]
        selected=[(stage,case,attempt,x["stats_bytes"],x["stats_sha256"],x["command_sha256"])
            for (case,attempt),x in sorted(data.items()) if x["accepted"]=="1"]
        assert len(data)==int(row["launches"]) and len(selected)==int(row["selected"])
        assert sum(int(x[3]) for x in selected)==int(row["selected_bytes"])
        digest=hashlib.sha256("".join("\t".join(x)+"\n" for x in selected).encode()).hexdigest()
        assert digest==row["selected_sha256"]
    print("offline launch proof",sum(map(len,arrivals.values())),"receipts and selected commands PASS")

    summary=list(records(HERE/"normalized"/"44C"/"summary.csv"))
    masks={r["case"]:r for r in records(HERE/"normalized"/"44C"/"low_masks.csv")}
    dose={r["case"]:r for r in records(HERE/"normalized"/"44C"/"dose.csv")}
    conservation={r["case"]:r for r in records(HERE/"normalized"/"44C"/"conservation.csv")}
    pass_count=0
    for r in summary:
        if r["mode"]=="cpu-only":
            continue
        qualified=True
        for k in range(4):
            inst,cyc,bi,bc=(int(r[key]) for key in (f"cpu{k}_inst",f"cpu{k}_cycles",f"base_cpu{k}_inst",f"base_cpu{k}_cycles"))
            qualified&=10*inst*bc>=9*bi*cyc
        qualified&=(r["isp_loss"]==r["display_loss"]=="0")
        assert int(qualified)==int(r["quality_pass"]),r
        pass_count+=qualified
        mask=masks[r["case"]]["low_mask"]
        assert len(mask)==400
        assert sum(x!="0" for x in mask)==int(r["low_slices"])
        assert sum(int(x,16).bit_count() for x in mask)==int(r["low_core_slices"])
        d=dose[r["case"]]
        assert sum(int(d[k]) for k in ("n0","n1","video","blocked","natural"))==int(d["slots"])
        c=conservation[r["case"]]
        for j in range(2):
            assert int(c[f"npu{j}_requests"])==20*int(r[f"npu{j}_tiles"])+int(c[f"npu{j}_unfinished_delta"])
    assert len(summary)==280 and pass_count==156
    assert len(list(records(HERE/"fixed28_banks.csv")))==80
    replay=list(records(HERE/"recheck.csv"))
    assert len(replay)==5 and all(r["pass"]=="1" for r in replay)
    assert sum(int(r["snapshots"]) for r in replay)==1700
    print("offline 44C exact IPC, mask, per-source conservation, fixed28 and replay receipts PASS")

if __name__=="__main__":
    verify()
