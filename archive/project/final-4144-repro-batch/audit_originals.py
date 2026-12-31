"""Read the frozen research receipts and original files. Writes only here."""
from __future__ import annotations

import argparse
from functools import lru_cache
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shlex
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HOME = Path('build-work').resolve()
SPECS = json.loads((HERE / "stages.json").read_text())
STAGE_NAMES = {item["batch"]: item["stage"] for item in SPECS}
RAW_LISTS = {"raw_files.csv", "reference_raw_files.csv", "reference_files.csv",
             "dependencies.csv", "input_files.csv", "files.csv", "source_versions.csv",
             "source_fingerprints.csv", "input_fingerprints.csv"}

def records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)

def write(path, names, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(names.split(",") if isinstance(names, str) else names)
        writer.writerows(rows)

def choose(row, *names):
    return next((row[name] for name in names if row.get(name) not in ("", None)), "")

def rel(path):
    if path.is_relative_to(ROOT):
        return path.relative_to(ROOT).as_posix()
    if path.is_relative_to(HOME):
        return "WORK_ROOT/" + path.relative_to(HOME).as_posix()
    return str(path)

@lru_cache(maxsize=None)
def safe(value, batch=None):
    value = value.replace("\\", "/")
    if value.startswith("WORK_ROOT/"):
        p = HOME / value.removeprefix("WORK_ROOT/")
    elif value.startswith("BATCH/"):
        p = batch / value.removeprefix("BATCH/")
    elif value.startswith("PROJECT/"):
        p = ROOT / value.removeprefix("PROJECT/")
    elif re.match(r"^[A-Za-z]:/", value):
        p = Path("/mnt") / value[0].lower() / value[3:]
    elif value.startswith("/"):
        p = Path(value)
    elif value.startswith(("research-", "runs/media-", "runs/phase-", "final-repro.")):
        p = ROOT / value
    elif batch and (batch / value).exists():
        p = batch / value
    else:
        p = ROOT / value
    p = p.resolve()
    allowed_home = p.is_relative_to(HOME) and p.relative_to(HOME).parts and (
        p.relative_to(HOME).parts[0].startswith(("research-", "soclab", "gem5", "soc-final"))
    )
    if not (p.is_relative_to(ROOT) or allowed_home):
        raise ValueError(f"Outside research scope: {value!r} resolved to {p}")
    return p

def launch_row(row, spec):
    case, attempt = row["case"],row["attempt"]
    batch = ROOT / spec["batch"]
    folder = safe(choose(row,"path","run") or f"runs/{case}/{attempt}",batch)
    if not folder.is_dir():
        fallback = batch / "runs" / case / attempt
        if fallback.is_dir():
            folder = fallback
    return (spec["stage"], case, attempt, folder, row)

def frozen_launches(spec):
    batch = ROOT / spec["batch"]
    rows = list(records(batch / spec["receipts"]))
    if spec["stage"] == "41":
        rows.extend(records(batch / "failed_receipts.csv"))
    return rows

def stats_path(folder):
    stored = folder / "stats.txt.gz"
    return stored if stored.is_file() else folder / "stats.txt"

def same_compressed(path, length, sha):
    sizes = []
    for p in (path, path.with_name(path.name + ".gz")):
        if not p.is_file():
            continue
        sizes.append(p)
        if p.suffix == ".gz":
            with p.open("rb") as compressed:
                if p.stat().st_size == length:
                    return p, "identity"
            return p, "gzip"
        if p.stat().st_size == length:
            return p, "identity"
    return (sizes[0], "identity") if sizes else (path, "identity")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="inventory")
    parser.add_argument("--jobs", type=int, default=5)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--reuse", type=Path)
    args = parser.parse_args()
    dest = HERE / args.tag
    dest.mkdir(exist_ok=False)
    files = defaultdict(list)
    errors = []
    launch_list = []
    program_inputs = set()
    argv_records = []
    receipt_counts = Counter()

    def add(stage, group, anchor, path, codec="identity", size="", sha="", archive_size=""):
        files[path].append((stage,group,anchor,codec,str(size),sha.lower(),str(archive_size)))

    for spec in SPECS:
        stage, batch = spec["stage"], ROOT / spec["batch"]
        found_keys = set()
        # "attempts" or the batch's consolidated launch ledger is the authority.
        # Other ledgers are compared where they actually contain an attempt.
        for row in frozen_launches(spec):
            try:
                full = launch_row(row,spec)
                _,case,attempt,folder,_ = full
                key = (case,attempt)
                if key in found_keys:
                    raise ValueError(f"duplicate frozen launch {key}")
                found_keys.add(key)
                if not folder.is_dir():
                    errors.append((stage,"launch",f"{case}|{attempt}",rel(folder),"attempt directory missing"))
                launch_list.append(full)
                receipt_counts[stage]+=1
            except (ValueError, KeyError) as exc:
                errors.append((stage,"launch",spec["receipts"],"","bad ledger entry: "+str(exc)))
        for p in sorted(batch.glob("runs/*/*")):
            if p.is_dir() and (p/"launch.json").is_file() and (p.parent.name,p.name) not in found_keys:
                errors.append((stage,"unlisted_launch",p.parent.name+"|"+p.name,rel(p),
                               "launch.json outside consolidated ledger"))
        for filename in sorted(RAW_LISTS):
            index = batch / filename
            if not index.is_file():
                continue
            for i, row in enumerate(records(index),2):
                sha = choose(row,"raw_sha256","sha256")
                size = choose(row,"raw_bytes","bytes")
                value = row.get("path") or row.get("relative_path")
                if not value or not re.fullmatch(r"[a-fA-F0-9]{64}",sha):
                    continue
                anchor = f"{filename}:{i}"
                try:
                    if row.get("kind")=="binary" and value=="gem5/build/RISCV/gem5.opt":
                        p = safe("WORK_ROOT/"+spec["batch"]+"/"+value,batch)
                    else:
                        p = safe(value,batch)
                except ValueError as exc:
                    errors.append((stage,"scope",anchor,value,str(exc)))
                    continue
                codec = row.get("codec") or ""
                archive_size = row.get("archive_bytes") or ""
                if not codec and not p.exists() and size:
                    p, codec = same_compressed(p,int(size),sha)
                add(stage,filename,anchor,p,codec or "identity",size,sha,archive_size)
                if row.get("raw_sha256") and row.get("sha256"):
                    add(stage,filename,anchor+":stored",p,"identity",row.get("bytes",""),row["sha256"])
        for name in ("final_versions.sha256", "original.before.sha256", "guest.sha256",
                     "gem5-binary.sha256"):
            index = batch/name
            if not index.is_file():
                continue
            for i,line in enumerate(index.read_text().splitlines(),1):
                match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)",line)
                if not match:
                    continue
                sha,value = match.groups()
                try:
                    p=safe(value,batch)
                except ValueError as exc:
                    errors.append((stage,"scope",name+":"+str(i),value,str(exc)))
                    continue
                add(stage,name,name+":"+str(i),p,sha=sha)
        # Historical reuse rows can reference files stored outside that batch.
        for name in ("historical_runs.csv", "frozen_reference_attempts.csv",
                     "reused_calibration_receipt.csv"):
            index = batch/name
            if not index.is_file():
                continue
            for i,row in enumerate(records(index),2):
                value=choose(row,"path","run")
                if not value or not row.get("stats_sha256"):
                    continue
                ref_batch = batch
                if name=="frozen_reference_attempts.csv" and value.startswith("runs/"):
                    ref_batch = ROOT / next(x["batch"] for x in SPECS if x["stage"]=="43B")
                p=safe(value,ref_batch)
                anchor=f"{name}:{i}"
                s=stats_path(p)
                add(stage,name,anchor,s,"gzip" if s.suffix==".gz" else "identity",
                    row.get("stats_bytes",""),row["stats_sha256"])
                if row.get("command_sha256"):
                    add(stage,name,anchor,p/"command.txt",sha=row["command_sha256"])
                for extra in ("launch.json","system_used.py","run.json","config.ini","simulation.log"):
                    q=p/extra
                    if q.is_file():
                        add(stage,"historical_supplement",anchor,q)

    for stage,case,attempt,folder,row in launch_list:
        anchor=f"{case}|{attempt}"
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if p.is_file() and not p.is_symlink():
                if p.suffix==".gz":
                    add(stage,"attempt_inventory",anchor,p,"gzip")
                else:
                    add(stage,"attempt_inventory",anchor,p)
        expected_files = ("stats.txt","simulation.log","run.json","config.ini",
                          "command.txt","switches.tsv","system_used.py")
        for name in expected_files:
            variant=name.replace(".","_")
            ehash=choose(row,name+"_sha256",variant+"_sha256",
                *({"stats.txt":["stats_sha256"],"command.txt":["command_sha256"]}.get(name,[])))
            esize=choose(row,name+"_bytes",variant+"_bytes",
                *({"stats.txt":["stats_bytes"]}.get(name,[])))
            p=stats_path(folder) if name=="stats.txt" else folder/name
            if ehash or esize!="":
                if name=="system_used.py" and not p.is_file() and row.get("config_snapshot"):
                    p=safe(row["config_snapshot"],ROOT / next(x["batch"] for x in SPECS if x["stage"]==stage))
                if not p.is_file() and (folder/(name+".gz")).is_file():
                    p=folder/(name+".gz")
                add(stage,"launch_receipt",anchor,p,"gzip" if p.suffix==".gz" else "identity",
                    esize,ehash)
        if not (folder/"command.txt").is_file():
            continue
        try:
            argv=shlex.split((folder/"command.txt").read_text(encoding="utf-8"))
            change=folder/"launch.json"
            if change.is_file():
                launch=json.loads(change.read_text())
                jargv=launch.get("argv")
                if jargv and argv!=jargv:
                    errors.append((stage,"argv_difference",anchor,rel(change),"command and launch argv differ"))
            argv_records.append((stage,case,attempt,rel(folder),json.dumps(argv,ensure_ascii=False)))
            for item in argv:
                if not item.startswith("/"):
                    continue
                try:
                    p=safe(item)
                except ValueError:
                    continue
                if p.is_file() and not p.is_relative_to(folder):
                    program_inputs.add(p)
                    add(stage,"argv_input",anchor,p)
        except (ValueError,OSError) as exc:
            errors.append((stage,"argv",anchor,rel(folder),str(exc)))

    plan_rows=[]
    for p,claims in files.items():
        if p.exists():
            size=p.stat().st_size
            plan_rows.append((rel(p),str(p),size,p.suffix,
                              len(claims)))
        else:
            plan_rows.append((rel(p),str(p),"",p.suffix,len(claims)))
    write(dest/"plan.csv","path,absolute,stored_bytes,suffix,claims",sorted(plan_rows))
    write(dest/"input_paths.csv","path,absolute",((rel(p),str(p)) for p in sorted(program_inputs)))
    write(dest/"argv.csv","stage,case,attempt,run,argv_json",argv_records)
    write(dest/"draft_issues.csv","stage,kind,anchor,path,issue",errors)
    print("planned",len(files),"files",receipt_counts,"stored unique bytes",
          sum(row[2] or 0 for row in plan_rows),flush=True)
    if args.plan:
        return

    def read(p):
        stored_hash=hashlib.sha256()
        decoded_hash=hashlib.sha256()
        stored=raw=0
        try:
            with p.open("rb") as stream:
                for block in iter(lambda:stream.read(4*1024*1024),b""):
                    stored+=len(block)
                    stored_hash.update(block)
            if any(claim[3]=="gzip" for claim in files[p]):
                with gzip.open(p,"rb") as stream:
                    for block in iter(lambda:stream.read(4*1024*1024),b""):
                        raw+=len(block)
                        decoded_hash.update(block)
                decoded=decoded_hash.hexdigest()
            else:
                raw=stored
                decoded=stored_hash.hexdigest()
            return p,(stored,stored_hash.hexdigest(),raw,decoded,"")
        except (OSError, EOFError) as exc:
            return p,(stored,stored_hash.hexdigest(),raw,"",str(exc))

    from concurrent.futures import as_completed
    results={}
    if args.reuse:
        for row in records(args.reuse):
            p = Path(row["absolute"])
            if p in files and not row["error"] and p.stat().st_size == int(row["stored_bytes"]):
                results[p] = (int(row["stored_bytes"]),row["stored_sha256"],
                              int(row["raw_bytes"]),row["raw_sha256"],"")
        print("Reusing same-session real read hashes",len(results),flush=True)
    with ThreadPoolExecutor(args.jobs) as pool:
        futures=[pool.submit(read,p) for p in sorted(set(files)-set(results),key=lambda q: (q.suffix!=".gz",str(q)))]
        for i,f in enumerate(as_completed(futures),1):
            key,result=f.result()
            results[key]=result
            if i%2000==0:
                print("read",i,"of",len(files),flush=True)

    checks=defaultdict(Counter)
    raw_sets=defaultdict(set)
    dependency_sets=defaultdict(set)
    claim_rows=[]
    for p,claims in sorted(files.items()):
        stored,sh,raw,rh,error=results[p]
        for stage,group,anchor,codec,exp_size,exp_hash,exp_archive in claims:
            counts=checks[stage]
            counts["claims"]+=1
            if group in ("raw_files.csv","attempt_inventory","launch_receipt"):
                raw_sets[stage].add(p)
            else:
                dependency_sets[stage].add(p)
            length,sha=(raw,rh) if codec=="gzip" else (stored,sh)
            issue=error
            if not issue and ((exp_size!="" and length!=int(exp_size)) or
                              (exp_hash and sha!=exp_hash) or
                              (exp_archive!="" and stored!=int(exp_archive))):
                issue=f"expected size={exp_size} sha={exp_hash} stored={exp_archive}; actual size={length} sha={sha} stored={stored}"
            if issue:
                errors.append((stage,group,anchor,rel(p),issue))
            claim_rows.append((stage,group,anchor,rel(p),codec,exp_size,exp_hash,
                               exp_archive,length,sha,int(not issue)))
    full_paths=[(rel(p),str(p),*values) for p,values in sorted(results.items())]
    write(dest/"originals.csv","path,absolute,stored_bytes,stored_sha256,raw_bytes,raw_sha256,error",full_paths)
    write(dest/"claims.csv","stage,kind,anchor,path,codec,expected_bytes,expected_sha256,expected_stored_bytes,actual_bytes,actual_sha256,ok",claim_rows)
    launch_records=[]
    proof=defaultdict(list)
    for stage,case,attempt,folder,row in launch_list:
        s=stats_path(folder)
        c=folder/"command.txt"
        _,_,sb,ss,se=results.get(s,("","","","","missing"))
        _,cs,_,_,ce=results.get(c,("","","","","missing"))
        accepted=int(choose(row,"accepted","selected")=="1")
        if accepted:
            if se or ce:
                errors.append((stage,"selected_missing",f"{case}|{attempt}",rel(folder),f"stats={se}; command={ce}"))
            if str(choose(row,"exit","exit_code"))!="0":
                errors.append((stage,"selected_exit",f"{case}|{attempt}",rel(folder),"selected exit is not zero"))
            if ss and cs and not se and not ce:
                proof[stage].append((case,attempt,int(sb),ss,cs))
        launch_records.append((stage,case,attempt,choose(row,"kind","role","mode"),row.get("mode",""),accepted,
            choose(row,"exit","exit_code"),row.get("started",""),row.get("ended",""),rel(folder),
            rel(s) if not se else "",sb if not se else "",ss if not se else "",
            rel(c) if not ce else "",cs if not ce else ""))
    write(dest/"launches.csv","stage,case,attempt,kind,mode,accepted,exit,started,ended,run,stats_path,stats_bytes,stats_sha256,command_path,command_sha256",launch_records)
    write(dest/"issues.csv","stage,kind,anchor,path,issue",errors)
    counts=Counter(stage for stage,*unused in errors)
    proof_rows=[]
    raw_rows=[]
    for spec in SPECS:
        stage=spec["stage"]
        data=sorted(proof[stage])
        buf="".join("\t".join(map(str,(stage,*row)))+"\n" for row in data).encode()
        (dest/f"launch_proof-{stage}.tsv").write_bytes(buf)
        proof_rows.append((stage,receipt_counts[stage],len(data),sum(r[2] for r in data),
                           hashlib.sha256(buf).hexdigest()))
        paths=raw_sets[stage]|dependency_sets[stage]
        gs=[p for p in paths if p.suffix==".gz"]
        raw_rows.append((stage,len(raw_sets[stage]),len(dependency_sets[stage]),
                         checks[stage]["claims"],len(gs),sum(results[p][2] for p in gs),
                         counts[stage]))
    write(dest/"launch_proof.csv","stage,launches,selected,selected_bytes,selected_sha256",proof_rows)
    write(dest/"raw_checks.csv","stage,original_files,dependency_files,checks,gzip_files,gzip_raw_bytes,errors",raw_rows)
    print("verified",len(results),"unique files; issues",len(errors),flush=True)

if __name__=="__main__":
    main()
