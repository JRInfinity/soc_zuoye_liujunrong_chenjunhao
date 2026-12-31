#!/usr/bin/env python3
"""Independent original-file/receipt proof. No simulator or analysis imports.

python3 engineering/raw_proof.py --jobs 2 --copy-chains
python3 engineering/raw_proof.py --jobs 2                 # incremental
python3 engineering/raw_proof.py --jobs 2 --no-cache      # full decode again
python3 engineering/raw_proof.py --case CASE --jobs 1
python3 engineering/raw_proof.py --verify-chains          # portable chain check

Each stored archive is SHA256-read on EVERY invocation.  Only decompression is
skipped when archive SHA, byte count and original receipt expectation all agree
with a prior successful decode. No metadata-only cache acceptance.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import csv
import gzip
import hashlib
import json
from pathlib import Path
import shlex
import struct
import traceback

HERE=Path(__file__).resolve().parent
BATCH=HERE.parent
PROJECT=BATCH.parent
OLD=PROJECT/"4.4C"
SEED=0x69da093c113d3b59


def now():return datetime.now(timezone.utc).isoformat(timespec="seconds")
def load(path):return json.loads(path.read_text(encoding="utf-8"))
def sha_bytes(data):return hashlib.sha256(data).hexdigest()
def read_csv(path):
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def table(path,data,fields):
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fields,lineterminator="\n");w.writeheader();w.writerows(data)
def write_json(path,value):
    temporary=path.with_name(path.name+".new")
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    temporary.replace(path)


def stream_hash(path,decoded=False):
    before=path.stat();h=hashlib.sha256();total=0
    opener=gzip.open if decoded else open
    with opener(path,"rb") as f:
        for data in iter(lambda:f.read(4*1024*1024),b""):
            h.update(data);total+=len(data)
    after=path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
        raise RuntimeError(f"file changed while reading: {path}")
    return total,h.hexdigest()


def actual_file(run,name):
    p=(run/name).resolve()
    if not p.is_relative_to(run.resolve()):raise ValueError("receipt path escapes its attempt")
    if not p.is_file():raise FileNotFoundError(p)
    return p


FILE_FIELDS=("case","attempt","path","role","codec","stored_bytes","archive_sha256",
    "expected_archive_bytes","expected_archive_sha256","raw_bytes","raw_sha256",
    "expected_raw_bytes","expected_raw_sha256","raw_match","archive_match","decode_cached",
    "changed_since_prior","error")
PROCESS_FIELDS=("case","attempt","kind","exit","archive","run","raw_files","supplemental_files",
    "raw_bytes","stored_bytes","raw_files_passed","cached_decodes","command_sha256","launch_sha256",
    "config_sha256","receipt_sha256","stats_bytes","stats_sha256","stats_archive_bytes","stats_archive_sha256",
    "started","ended","checked_utc","errors","pass_raw")


def inspect(run,cache,use_cache,attempt_ref):
    checked_at=now();receipt=load(run/"receipt.json")
    case=receipt["case"];attempt=receipt.get("attempt",run.name)
    errors=[];files=[];updates={};raw_names=set()
    def fail(message):errors.append(message)
    def one(name,role,definition=None):
        row=dict.fromkeys(FILE_FIELDS,"")
        row.update(case=case,attempt=attempt,path=(run/name).relative_to(BATCH).as_posix(),role=role,
                   codec="identity",decode_cached=0,changed_since_prior=0)
        try:
            path=actual_file(run,name);size,archive_sha=stream_hash(path)
            key=path.relative_to(BATCH).as_posix();previous=cache.get(key)
            row.update(stored_bytes=size,archive_sha256=archive_sha)
            changed=bool(previous and previous.get("archive_sha256")!=archive_sha)
            row["changed_since_prior"]=int(changed)
            if changed:fail(f"archive changed after previous proof: {key}")
            if definition:
                codec=definition["codec"]
                if codec not in ("identity","gzip"):raise ValueError("unsupported codec "+codec)
                expected_size=int(definition["raw_bytes"]);expected_sha=definition["raw_sha256"].lower()
                expected_archive_size=int(definition["archive_bytes"])
                expected_archive_sha=definition.get("archive_sha256","").lower()
                archive_match=size==expected_archive_size and (not expected_archive_sha or archive_sha==expected_archive_sha)
                row.update(codec=codec,expected_archive_bytes=expected_archive_size,
                    expected_archive_sha256=expected_archive_sha,expected_raw_bytes=expected_size,
                    expected_raw_sha256=expected_sha,archive_match=int(archive_match))
                cached=(use_cache and previous and previous.get("raw_match")==1 and
                    previous.get("archive_sha256")==archive_sha and previous.get("stored_bytes")==size and
                    previous.get("expected_raw_sha256")==expected_sha and previous.get("expected_raw_bytes")==expected_size and
                    previous.get("codec")==codec)
                if codec=="identity":n,h=size,archive_sha
                elif cached:
                    n,h=previous["raw_bytes"],previous["raw_sha256"];row["decode_cached"]=1
                else:n,h=stream_hash(path,decoded=True)
                raw_match=n==expected_size and h==expected_sha
                row.update(raw_bytes=n,raw_sha256=h,raw_match=int(raw_match))
                if not archive_match:fail(f"archive byte/hash mismatch: {key}")
                if not raw_match:fail(f"original byte/hash mismatch: {key}")
                if raw_match and archive_match and not changed:
                    updates[key]={k:row[k] for k in ("archive_sha256","stored_bytes","raw_bytes","raw_sha256",
                        "raw_match","expected_raw_sha256","expected_raw_bytes","codec")}
            else:
                row.update(raw_bytes=size,raw_sha256=archive_sha,raw_match=1,archive_match=1)
                if not changed:
                    updates[key]={k:row[k] for k in ("archive_sha256","stored_bytes","raw_bytes","raw_sha256","raw_match","codec")}
        except Exception as exc:
            row["error"]=repr(exc);row["raw_match"]=0;row["archive_match"]=0
            fail(f"{name}: {exc!r}")
        files.append(row)
        return row
    if receipt.get("archive")!="verified":fail("receipt archive state is not verified")
    raw=receipt.get("raw",[])
    if not raw:fail("receipt has no raw definitions")
    for definition in raw:
        name=definition["file"]
        if name in raw_names:fail("duplicate raw definition: "+name)
        raw_names.add(name)
        one(name,"registered_raw",definition)
    # The launcher writes these directly into the public attempt, outside the
    # local output directory enumerated by receipt.raw. Never silently omit them.
    extras={}
    for name in ("command.txt","launch.json","status.json","receipt.json","system_used.py"):
        if name in raw_names:
            extras[name]=next(r for r in files if r["path"].endswith("/"+name))
        else:extras[name]=one(name,"supplemental_original")
    command=extras["command.txt"]
    try:
        actual=(run/"command.txt").read_bytes()
        expected=(shlex.join(receipt["argv"])+"\n").encode("utf-8")
        if actual!=expected:fail("command.txt differs from exact receipt argv serialization")
        old=attempt_ref.get((case,attempt),{})
        if old.get("command_sha256") and old["command_sha256"]!=command["archive_sha256"]:
            fail("command.txt differs from batch attempts.csv fingerprint")
        launch=load(run/"launch.json");status=load(run/"status.json")
        for name,other in (("launch",launch),("status",status)):
            for key in ("case","attempt","argv","cwd","started","input","mode","kind"):
                if key in receipt and other.get(key)!=receipt[key]:fail(f"{name}.json mismatch: {key}")
        for key in ("exit","ended"):
            if status.get(key)!=receipt.get(key):fail("status.json mismatch: "+key)
    except Exception as exc:fail("supplementary semantic check: "+repr(exc))
    raw_rows=[r for r in files if r["role"]=="registered_raw"]
    stats=next((r for r in raw_rows if Path(r["path"]).name in ("stats.txt","stats.txt.gz")),{})
    if not stats:fail("no registered original stats")
    config_row=next((r for r in files if Path(r["path"]).name=="config.ini"),{})
    if not config_row:fail("no registered config.ini")
    result=dict(case=case,attempt=attempt,kind=receipt.get("kind",""),exit=receipt.get("exit",""),
        archive=receipt.get("archive",""),run=run.relative_to(BATCH).as_posix(),raw_files=len(raw_rows),
        supplemental_files=len(files)-len(raw_rows),raw_bytes=sum(int(r["raw_bytes"] or 0) for r in raw_rows),
        stored_bytes=sum(int(r["stored_bytes"] or 0) for r in files),
        raw_files_passed=sum(r["raw_match"]==1 and r["archive_match"]==1 for r in raw_rows),
        cached_decodes=sum(int(r["decode_cached"] or 0) for r in files),
        command_sha256=command["archive_sha256"],launch_sha256=extras["launch.json"]["archive_sha256"],
        config_sha256=config_row.get("archive_sha256",""),receipt_sha256=extras["receipt.json"]["archive_sha256"],
        stats_bytes=stats.get("raw_bytes",""),stats_sha256=stats.get("raw_sha256",""),
        stats_archive_bytes=stats.get("stored_bytes",""),stats_archive_sha256=stats.get("archive_sha256",""),
        started=receipt.get("started",""),ended=receipt.get("ended",""),checked_utc=checked_at,
        errors=len(errors),pass_raw=int(not errors))
    return result,files,updates,[dict(case=case,attempt=attempt,error=e) for e in errors]


def expected_chain():
    sequence=list(range(65536));x=SEED;mask=(1<<64)-1
    for j in range(65535,0,-1):
        x^=(x<<13)&mask;x^=x>>7;x^=(x<<17)&mask
        k=x%(j+1);sequence[j],sequence[k]=sequence[k],sequence[j]
    return struct.pack("<65536I",*sequence)


CHAIN_FIELDS=("variant","case","source","package","bytes","sha256","receipt_raw_sha256",
    "receipt_match","nodes","unique_nodes","first_index","last_index","first256_sha256",
    "independent_sha256","independent_match","same_main_elf","closure_evidence")
def copy_chains():
    dest=HERE/"chain_evidence";dest.mkdir(exist_ok=True)
    expected=expected_chain();out=[]
    for variant,case,filename in (("O","seed-e75O-cpu-only","observed-chain.u32le"),
        ("S","seed-e75SDn-cpu-only","cpu0-ring.bin"),("H","seed-e75HDn-cpu-only","cpu0-ring.bin")):
        run=OLD/"runs"/case/"attempt-01";receipt=load(run/"receipt.json")
        path=run/filename;data=path.read_bytes();n,h=len(data),sha_bytes(data)
        definition=next(r for r in receipt["raw"] if r["raw_file"]==filename)
        if (n,h)!=(definition["raw_bytes"],definition["raw_sha256"]):raise AssertionError((case,"source receipt mismatch"))
        if data!=expected:raise AssertionError((case,"independent chain mismatch"))
        values=struct.unpack("<65536I",data)
        if len(set(values))!=65536:raise AssertionError((case,"non-unique ring"))
        target=dest/f"e-{variant}-observed-chain.u32le"
        if target.exists():
            if target.read_bytes()!=data:raise AssertionError("refusing to overwrite changed chain copy")
        else:target.write_bytes(data)
        if stream_hash(target)!=(n,h):raise AssertionError("copy check failed")
        # Preserve the small original provenance/closure records as exact copies.
        for filename2 in ("receipt.json","command.txt","simulation.log"):
            src=run/filename2;dst=dest/f"e-{variant}-{filename2}"
            original=src.read_bytes()
            if dst.exists():
                if dst.read_bytes()!=original:raise AssertionError("refusing to replace provenance copy")
            else:dst.write_bytes(original)
        out.append(dict(variant=variant,case=case,source=path.relative_to(PROJECT).as_posix(),
            package=target.relative_to(HERE).as_posix(),bytes=n,sha256=h,
            receipt_raw_sha256=definition["raw_sha256"],receipt_match=1,nodes=65536,
            unique_nodes=len(set(values)),first_index=values[0],last_index=values[-1],
            first256_sha256=sha_bytes(data[:1024]),independent_sha256=sha_bytes(expected),independent_match=1,
            same_main_elf=0,closure_evidence="exit0" if variant=="O" else "closure branch then workbegin"))
    table(HERE/"chain_proof.csv",out,CHAIN_FIELDS)
    return dict(copied_chains=3,chain_bytes=sum(r["bytes"] for r in out),sha256=sha_bytes(expected))


def verify_chains():
    expected=expected_chain();records=read_csv(HERE/"chain_proof.csv")
    if len(records)!=3:raise AssertionError("expected three separately sourced real chain records")
    for r in records:
        path=HERE/r["package"];data=path.read_bytes()
        if data!=expected or stream_hash(path)!=(int(r["bytes"]),r["sha256"]):raise AssertionError(path)
        if len(set(struct.unpack("<65536I",data)))!=65536:raise AssertionError(path)
    return dict(portable_chain_pass=True,chains=3,nodes_each=65536,sha256=sha_bytes(expected))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--jobs",type=int,default=2)
    ap.add_argument("--case",action="append",default=[])
    ap.add_argument("--no-cache",action="store_true")
    ap.add_argument("--copy-chains",action="store_true")
    ap.add_argument("--verify-chains",action="store_true")
    args=ap.parse_args()
    if not 1<=args.jobs<=2:ap.error("jobs must be 1 or 2")
    if args.verify_chains:
        print(json.dumps(verify_chains(),indent=2));return
    started=now();cache_file=HERE/"raw_cache.json"
    old=load(cache_file) if cache_file.exists() else {"version":1,"files":{}}
    if old.get("version")!=1:raise ValueError("unknown cache version")
    cache=old["files"]
    attempt_ref={}
    if (BATCH/"attempts.csv").exists():
        for r in read_csv(BATCH/"attempts.csv"):attempt_ref[r["case"],r["attempt"]]=r
    work=[];pending=[]
    for p in sorted((BATCH/"runs").glob("*/*/receipt.json")):
        try:
            r=load(p)
            if args.case and r.get("case") not in args.case:continue
            if r.get("archive")!="verified":
                pending.append(dict(run=p.parent.relative_to(BATCH).as_posix(),state=r.get("archive",""),reason="not yet verified archive"));continue
            work.append(p.parent)
        except Exception as exc:pending.append(dict(run=p.parent.relative_to(BATCH).as_posix(),state="unreadable receipt",reason=repr(exc)))
    results=[];files=[];errors=[];new_cache=dict(cache)
    progress=HERE/"raw_proof_progress.json"
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures={pool.submit(inspect,run,cache,not args.no_cache,attempt_ref):run for run in work}
        for future in as_completed(futures):
            run=futures[future]
            try:
                process,detail,updates,issues=future.result()
                results.append(process);files.extend(detail);new_cache.update(updates);errors.extend(issues)
            except Exception as exc:
                errors.append(dict(case=run.parent.name,attempt=run.name,error=repr(exc)))
                results.append(dict.fromkeys(PROCESS_FIELDS,""))
                results[-1].update(case=run.parent.name,attempt=run.name,run=run.relative_to(BATCH).as_posix(),errors=1,pass_raw=0,checked_utc=now())
            write_json(progress,dict(started=started,updated=now(),planned=len(work),completed=len(results),
                errors=len(errors),last=run.relative_to(BATCH).as_posix()))
    results.sort(key=lambda r:(r["case"],r["attempt"]))
    files.sort(key=lambda r:(r["case"],r["attempt"],r["path"]))
    table(HERE/"raw_proof.csv",results,PROCESS_FIELDS)
    table(HERE/"raw_files_proof.csv",files,FILE_FIELDS)
    table(HERE/"raw_proof_errors.csv",errors,("case","attempt","error"))
    table(HERE/"raw_proof_pending.csv",pending,("run","state","reason"))
    write_json(cache_file,dict(version=1,updated=now(),files=new_cache))
    chains=copy_chains() if args.copy_chains else {}
    report=dict(started=started,ended=now(),jobs=args.jobs,processes=len(results),files=len(files),
        registered_raw=sum(r["role"]=="registered_raw" for r in files),
        supplemental=sum(r["role"]=="supplemental_original" for r in files),
        cached_decodes=sum(int(r["decode_cached"] or 0) for r in files),
        errors=len(errors),pending=len(pending),script_sha256=stream_hash(Path(__file__))[1],**chains)
    write_json(HERE/"raw_proof_receipt.json",report)
    print(json.dumps(report,indent=2))
    if errors:raise SystemExit(1)


if __name__=="__main__":main()
