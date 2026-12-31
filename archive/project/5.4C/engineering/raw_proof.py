#!/usr/bin/env python3
"""Independent original-file/receipt proof. No simulator or analysis imports.

python3 engineering/raw_proof.py --jobs 2
python3 engineering/raw_proof.py --jobs 2                 # incremental
python3 engineering/raw_proof.py --jobs 2 --no-cache      # full decode again
python3 engineering/raw_proof.py --case CASE --jobs 1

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
SOURCE_BATCH_NAME="5.4C"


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
PROCESS_FIELDS=("case","attempt","kind","accepted","accepted_source","exit","archive","evidence_scope","config_present","stats_present","run_present","run","raw_files","supplemental_files",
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
    if not stats and receipt.get("exit")==0:fail("successful process has no registered original stats")
    config_row=next((r for r in files if Path(r["path"]).name=="config.ini"),{})
    if not config_row and receipt.get("exit")==0:fail("successful process has no registered config.ini")
    run_present=any(Path(r["path"]).name=="run.json" for r in files)
    if not run_present and receipt.get("exit")==0:fail("successful process has no registered run.json")
    reference=attempt_ref.get((case,attempt),{})
    if reference.get("accepted","")!="":
        accepted,accepted_source=reference["accepted"],"batch_attempts"
    elif "accepted" in receipt:
        accepted,accepted_source=int(bool(receipt["accepted"])),"receipt"
    elif receipt.get("exit")!=0:
        accepted,accepted_source=0,"nonzero_exit_not_selected"
    else:accepted,accepted_source="","not_yet_listed"
    result=dict(case=case,attempt=attempt,kind=receipt.get("kind",""),accepted=accepted,accepted_source=accepted_source,exit=receipt.get("exit",""),
        archive=receipt.get("archive",""),evidence_scope="successful_simulation" if receipt.get("exit")==0 else "nonzero_exit_originals",
        config_present=int(bool(config_row)),stats_present=int(bool(stats)),run_present=int(run_present),
        run=run.relative_to(BATCH).as_posix(),raw_files=len(raw_rows),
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



def launch_proof(processes):
    """Independent triangulation of launcher original, argv, cwd and receipt."""
    fields=("case","attempt","kind","exit","public_run","actual_cwd","actual_outdir",
        "binary","python_config","started","ended","command_sha256","launch_sha256",
        "receipt_sha256","same_argv","same_cwd","isolated_linux_run","launch_errors")
    rows=[]
    for process in processes:
        run=BATCH/process["run"]
        try:
            launch=load(run/"launch.json");status=load(run/"status.json");receipt=load(run/"receipt.json")
            argv=launch["argv"];cwd=launch["cwd"]
            outdirs=[arg.split("=",1)[1] for arg in argv if arg.startswith("--outdir=")]
            if len(outdirs)!=1:raise AssertionError("expected exactly one actual --outdir")
            outdir=outdirs[0]
            isolated=(cwd.endswith("/"+SOURCE_BATCH_NAME+"/runs/"+process["case"]+"/"+process["attempt"]) and
                      cwd.startswith(str(__import__("pathlib").Path('build-work').resolve())+"/") and "/../" not in cwd)
            same_argv=argv==receipt["argv"]==status["argv"]
            same_cwd=cwd==receipt["cwd"]==status["cwd"]==outdir
            issues=int(not isolated)+int(not same_argv)+int(not same_cwd)
            rows.append(dict(case=process["case"],attempt=process["attempt"],kind=process["kind"],
                exit=status.get("exit",""),public_run=process["run"],actual_cwd=cwd,actual_outdir=outdir,
                binary=argv[0],python_config=argv[2],started=launch["started"],ended=status.get("ended",""),
                command_sha256=stream_hash(run/"command.txt")[1],launch_sha256=stream_hash(run/"launch.json")[1],
                receipt_sha256=stream_hash(run/"receipt.json")[1],same_argv=int(same_argv),same_cwd=int(same_cwd),
                isolated_linux_run=int(isolated),launch_errors=issues))
        except Exception as exc:
            row=dict.fromkeys(fields,"");row.update(case=process["case"],attempt=process["attempt"],
                public_run=process["run"],launch_errors=repr(exc));rows.append(row)
    table(HERE/"launch_proof.csv",rows,fields)
    if any(row["launch_errors"]!=0 for row in rows):raise AssertionError("launch proof mismatch; inspect launch_proof.csv")
    return len(rows)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--jobs",type=int,default=2)
    ap.add_argument("--case",action="append",default=[])
    ap.add_argument("--no-cache",action="store_true")
    args=ap.parse_args()
    if not 1<=args.jobs<=2:ap.error("jobs must be 1 or 2")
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
    launch_rows=launch_proof(results)
    report=dict(started=started,ended=now(),jobs=args.jobs,processes=len(results),files=len(files),
        registered_raw=sum(r["role"]=="registered_raw" for r in files),
        supplemental=sum(r["role"]=="supplemental_original" for r in files),
        cached_decodes=sum(int(r["decode_cached"] or 0) for r in files),
        errors=len(errors),pending=len(pending),script_sha256=stream_hash(Path(__file__))[1],launch_rows=launch_rows)
    write_json(HERE/"raw_proof_receipt.json",report)
    print(json.dumps(report,indent=2))
    if errors:raise SystemExit(1)


if __name__=="__main__":main()
