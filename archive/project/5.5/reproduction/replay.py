#!/usr/bin/env python3
"""SOC55 isolated same-PC reproduction, never writes to the frozen source.

READ ONLY: python3 reproduction/replay.py plan [--deep]
EXPLICIT:  python3 reproduction/replay.py create
EXPLICIT:  python3 reproduction/replay.py run --clone NEW_PATH --stage all --jobs 4
No build, power setting, background process, cleanup or external transfer.
"""
from __future__ import annotations
import argparse
import ast
import csv
from datetime import datetime,timezone
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import uuid

sys.dont_write_bytecode=True
SOURCE_ID="5.5"
HERE=Path(__file__).resolve().parent

def stamp():return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
def now():return datetime.now(timezone.utc).isoformat(timespec="seconds")
def sha(path):
    h=hashlib.sha256();n=0
    with path.open("rb") as f:
        for b in iter(lambda:f.read(4*1024*1024),b""):h.update(b);n+=len(b)
    return n,h.hexdigest()
def write_json(path,value):
    with path.open("x",encoding="utf-8") as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write("\n")
def read_json(path):return json.loads(path.read_text())
def csvrows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def table(path,rows,fields):
    with path.open("x",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fields,lineterminator="\n");w.writeheader();w.writerows(rows)
def source_default():
    state=HERE.parent/"reproduction_state.json"
    return Path(read_json(state)["source"]) if state.exists() else HERE.parent
def original_binary(source):
    binary=Path((source/"new_binary.txt").read_text().strip())
    assert binary.is_file(),binary
    return binary

REQUIRED=("plan.py","campaign.py","freeze.py","audit.py","audit_native.py","run.py","archive_io.py",
    "phase_check.py","service.py","smoke_check.py","ringtest.py","schedule.py","system_direction.py",
    "direction_driver.py","bank_control.py","probe_reference.py","native_support.py","base_scores.py",
    "address_layout.py","PROTOCOL.md","EPOCH.md","new_binary.txt","build_root.txt","frozen_inputs.sha256",
    "engineering/parse_trace.py","engineering/probe_se.py","firmware/pointer-dual","firmware/pointer-dual-probe",
    "firmware/verify_chain.py","firmware/epoch30/blind-A","inputs/dual-main","inputs/phase-main",
    "inputs/pointer-O","upstream/calibration.csv","upstream/calibration_raw.csv")
ENGINEERING=("parse_trace.py","probe_se.py","pointer_dual.S","pointer-dual","pointer-dual-probe",
    "build_pointer.py","verify_chain.py","static_elf.py","README.md","marker_semantics.txt")

def source_files(source):
    files=set()
    for p in source.iterdir():
        if p.is_file() and (p.suffix in (".py",".sh",".cc",".hh",".diff") or p.name in ("PROTOCOL.md","EPOCH.md","new_binary.txt","protocol.sha256","protocol.time","epoch.sha256","epoch.time")):
            files.add(p)
    for folder in ("firmware","inputs","model"):
        files.update(p for p in (source/folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    for rel in ("upstream/calibration.csv","upstream/calibration_raw.csv"):
        files.add(source/rel)
    for name in ENGINEERING:
        p=source/"engineering"/name
        if p.is_file():files.add(p)
    files.update(p for p in (source/"reproduction").glob("*") if p.is_file() and p.suffix in (".py",".md",".sh"))
    for p in files:
        if p.stat().st_size>32*1024**2:raise RuntimeError("refusing large material in light clone: "+str(p))
    return sorted(files)

def frozen_records(source):
    rows=[]
    for line in (source/"frozen_inputs.sha256").read_text().splitlines():
        h,name=line.split(None,1);name=name.strip()
        p=Path(name)
        if not p.is_absolute():p=source/p
        if not p.is_file():raise FileNotFoundError(p)
        rows.append((h.lower(),p))
    return rows

def preflight(source,deep=False):
    source=source.resolve()
    assert source.name==SOURCE_ID, "use the actual original frozen SOC55 source"
    missing=[name for name in REQUIRED if not (source/name).is_file()]
    if missing:raise RuntimeError("source incomplete; nothing created: "+repr(missing))
    tree=ast.parse((source/"plan.py").read_text())
    epochs=[n.value for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="EPOCH" for t in n.targets)]
    assert len(epochs)==1 and isinstance(epochs[0],ast.BinOp) and isinstance(epochs[0].left,ast.Constant) and epochs[0].left.value==30000
    assert (source/"inputs/dual-main").read_bytes()==(source/"firmware/pointer-dual").read_bytes()
    assert (source/"inputs/phase-main").read_bytes()==(source/"firmware/epoch30/blind-A").read_bytes()
    deadlines=(40_000_000,60_000_000,35_000_000,65_000_000,45_000_000,55_000_000,40_370_000,60_370_000)
    assert (source/"inputs/dual-main").read_bytes().count(struct.pack("<8Q",*deadlines))==1,"firmware is not frozen 30ms epoch"
    original=Path((source/"build_root.txt").read_text().strip())
    binary=original_binary(source)
    assert original.name==SOURCE_ID and binary==original/"gem5/build/RISCV/gem5.opt"
    if os.name=="posix":assert original.parent.resolve()==Path('build-work').resolve(),"use the original Ubuntu user"
    for name in ("dual-main","phase-main"):
        assert (original/name).is_file() and (original/name).read_bytes()==(source/"inputs"/name).read_bytes()
    assert (original/"gem5/src/mem/mem_ctrl.cc").read_bytes()==(source/"mem_ctrl.cc").read_bytes()
    files=source_files(source)
    py=0;bash=0
    for p in files:
        if p.suffix==".py":ast.parse(p.read_text(),filename=str(p));py+=1
        elif p.suffix==".sh" and os.name=="posix":subprocess.run(["bash","-n",str(p)],check=True,stdout=subprocess.DEVNULL);bash+=1
    expected=frozen_records(source);mismatches=[]
    if deep:
        for h,p in expected:
            got=sha(p)[1]
            if got!=h:mismatches.append(str(p))
        if mismatches:raise RuntimeError("frozen original mismatch: "+repr(mismatches))
    manifest=csvrows(source/"manifest.csv")
    mains=[r for r in manifest if r["kind"]=="main"]
    assert len(mains)==61 and len({r["case"] for r in manifest})==65
    groups={key:sum(r["scenario"][0] in letters for r in mains) for key,letters in dict(A="C",B="M",C="HT").items()}
    assert groups==dict(A=9,B=28,C=24)
    active=[]
    if os.name=="posix":
        p=subprocess.run(["ps","-C","gem5.opt","-o","pid=,etime=,comm="],capture_output=True,text=True)
        active=p.stdout.splitlines()
    disks={str(source):shutil.disk_usage(source).free,str(original.parent):shutil.disk_usage(original.parent).free}
    return dict(source=str(source),original_scratch=str(original),binary=str(binary),files=len(files),
        light_bytes=sum(p.stat().st_size for p in files),python_syntax=py,bash_syntax=bash,
        frozen_dependencies=len(expected),deep_checked=bool(deep),frozen_mismatches=mismatches,
        epoch_ns=30000000,roi_ps=40_000_000_000,groups=groups,main_cases=61,support_soC_cases=4,functional_ring_cases=4,
        full_new_gem5_processes=69,active_gem5=active,free_bytes=disks,
        minimum_reserve_bytes=45*1024**3,creates_nothing=True)

def pin(text,old,new):
    if text.count(old)!=1:raise RuntimeError("expected exactly one audited path anchor: "+old)
    return text.replace(old,new,1)

def patched(source,binary):
    old_source=binary.parents[2]
    original_root=binary.parents[3]
    plan=(source/"plan.py").read_text()
    plan=pin(plan,"BINARY=ROOT/'gem5/build/RISCV/gem5.opt'",f"BINARY=Path({str(binary)!r})")
    plan=pin(plan,"('--cpu0-binary',ROOT/'dual-main')",f"('--cpu0-binary',Path({str(original_root/'dual-main')!r}))")
    plan=pin(plan,"('--binary-second',ROOT/'phase-main')",f"('--binary-second',Path({str(original_root/'phase-main')!r}))")
    plan=pin(plan,"('--gem5-source',ROOT/'gem5')",f"('--gem5-source',Path({str(old_source)!r}))")
    freeze=(source/"freeze.py").read_text()
    freeze=pin(freeze,"ROOT/'gem5/src/mem/mem_ctrl.cc'",f"Path({str(old_source/'src/mem/mem_ctrl.cc')!r})")
    return {"plan.py":plan,"freeze.py":freeze}

def create(source,name):
    if os.name!="posix":raise RuntimeError("create/run must execute in existing Linux")
    info=preflight(source,deep=True);source=source.resolve();binary=Path(info["binary"])
    name=name or f"{SOURCE_ID}-repro-{stamp()}-{uuid.uuid4().hex[:6]}"
    if not re.fullmatch(re.escape(SOURCE_ID)+r"-repro-[A-Za-z0-9_-]{1,70}",name):raise ValueError("unsafe or non-unique reproduction name")
    target=source.parent/name;scratch=Path('build-work').resolve()/name
    assert target.parent.resolve()==source.parent and target!=source
    if target.exists() or scratch.exists():raise FileExistsError("fresh host and Linux targets required")
    if min(info["free_bytes"].values())<info["minimum_reserve_bytes"]:raise RuntimeError("less than 45GiB reserve; nothing created")
    target.mkdir();scratch.mkdir();(scratch/"tmp").mkdir()
    repro=target/"reproduction";repro.mkdir(exist_ok=True)
    provenance=[]
    try:
        for p in source_files(source):
            rel=p.relative_to(source);q=target/rel;q.parent.mkdir(parents=True,exist_ok=True)
            if q.exists():raise FileExistsError(q)
            data=p.read_bytes()
            with q.open("xb") as f:f.write(data)
            assert not q.is_symlink() and q.stat().st_nlink==1 and q.read_bytes()==data
            provenance.append(dict(source=str(p),relative=rel.as_posix(),bytes=len(data),source_sha256=hashlib.sha256(data).hexdigest(),copied_sha256=sha(q)[1]))
        origin=repro/"origin";origin.mkdir()
        for name in ("frozen_inputs.sha256","manifest.csv","build_root.txt","new_binary.txt"):
            p=source/name;q=origin/name;data=p.read_bytes()
            with q.open("xb") as f:f.write(data)
            provenance.append(dict(source=str(p),relative=q.relative_to(target).as_posix(),bytes=len(data),source_sha256=hashlib.sha256(data).hexdigest(),copied_sha256=sha(q)[1]))
        changes=patched(source,binary);diffs=[]
        for filename,new in changes.items():
            old=(source/filename).read_text()
            diffs.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),fromfile="source/"+filename,tofile="reproduction/"+filename,n=4))
            (target/filename).write_text(new,encoding="utf-8")
        (repro/"isolation.diff").write_text("".join(diffs),encoding="utf-8")
        (target/"build_root.txt").write_text(str(scratch)+"\n")
        state=dict(version=1,source=str(source),target=str(target),scratch=str(scratch),created=now(),
            binary=str(binary),binary_sha256=sha(binary)[1],gem5_source=str(binary.parents[2]),
            cpu0_binary=str(binary.parents[3]/"dual-main"),phase_binary=str(binary.parents[3]/"phase-main"),
            epoch_ns=30000000,no_symlinks=True,full_build_included=False,original_preflight=info)
        write_json(target/"reproduction_state.json",state)
        table(repro/"copied_sources.csv",provenance,("source","relative","bytes","source_sha256","copied_sha256"))
        # Source freeze writes the NEW BATCH only. Its read-only binary/source
        # paths are pinned above. Do not call make_fw/build/isolate/launch.sh.
        execute(target,[sys.executable,"-B","freeze.py"],"freeze")
        for r in provenance:
            assert sha(Path(r["source"]))==(r["bytes"],r["source_sha256"]),("source changed during creation",r["source"])
        final=[]
        for r in provenance:
            p=target/r["relative"];n,h=sha(p)
            final.append(dict(relative=r["relative"],bytes=n,sha256=h,path_adapter=int(r["relative"] in ("plan.py","freeze.py"))))
        table(repro/"capsule_sources.csv",final,("relative","bytes","sha256","path_adapter"))
        write_json(repro/"created.json",dict(at=now(),source_unchanged=True,state=state,copy_files=len(provenance)))
        print(json.dumps(dict(created=True,target=str(target),scratch=str(scratch),main_cases=61),ensure_ascii=False,indent=2))
    except Exception as exc:
        failed=repro/("create-failed-"+stamp()+".json")
        write_json(failed,dict(at=now(),error=repr(exc),target=str(target),scratch=str(scratch)))
        raise

def execute(target,argv,label):
    logdir=target/"reproduction/logs";logdir.mkdir(parents=True,exist_ok=True)
    tag=f"{stamp()}-{label}-{uuid.uuid4().hex[:6]}";meta=logdir/(tag+".json");log=logdir/(tag+".log")
    state=read_json(target/"reproduction_state.json")
    env=os.environ.copy();env.update(PYTHONDONTWRITEBYTECODE="1",LC_ALL="C",TZ="Asia/Shanghai",PYTHONPATH=os.pathsep.join((str(target),str(target.parent))),TMPDIR=str(Path(state["scratch"])/"tmp"))
    start=now()
    with log.open("xb") as f:
        p=subprocess.Popen(list(map(str,argv)),cwd=target,env=env,stdout=f,stderr=subprocess.STDOUT)
        write_json(meta,dict(argv=list(map(str,argv)),cwd=str(target),started=start,pid=p.pid,log=log.name,label=label))
        code=p.wait()
    write_json(logdir/(tag+".exit.json"),dict(exit=code,started=start,ended=now(),log=log.name))
    print(json.dumps(dict(step=label,exit=code,log=str(log)),ensure_ascii=False),flush=True)
    if code:raise subprocess.CalledProcessError(code,argv)

def clone_state(target):
    target=target.resolve();state=read_json(target/"reproduction_state.json")
    source=Path(state["source"]).resolve();scratch=Path(state["scratch"]).resolve()
    assert state["version"]==1 and source.name==SOURCE_ID and target!=source
    assert state["target"]==str(target) and target.parent==source.parent
    assert target.name.startswith(SOURCE_ID+"-repro-") and scratch.name==target.name and scratch.parent==Path('build-work').resolve()
    assert scratch.is_dir() and not target.is_symlink() and not scratch.is_symlink()
    assert (target/"build_root.txt").read_text().strip()==str(scratch)
    for row in csvrows(target/"reproduction/capsule_sources.csv"):
        p=(target/row["relative"]).resolve()
        assert p.is_relative_to(target) and sha(p)==(int(row["bytes"]),row["sha256"]),("clone source changed",row["relative"])
    assert state["binary"]==str(original_binary(source)) and sha(Path(state["binary"]))[1]==state["binary_sha256"]
    return state

def run(target,stage,jobs,case,allow_active):
    if os.name!="posix":raise RuntimeError("use existing Linux")
    if not 1<=jobs<=12:raise ValueError("jobs 1..12")
    if case and stage not in ("case","audit"):raise ValueError("--case is only valid with stage case or audit; refusing accidental full run")
    target=target.resolve();state=clone_state(target)
    if min(shutil.disk_usage(target).free,shutil.disk_usage(Path(state["scratch"])).free)<45*1024**3:raise RuntimeError("45GiB reserve is required")
    p=subprocess.run(["ps","-C","gem5.opt","-o","pid=,etime=,comm="],capture_output=True,text=True)
    if p.stdout.strip() and not allow_active:raise RuntimeError("gem5 already active; do not duplicate/interrupt it. Explicit --allow-active only after reviewing resource use")
    import fcntl
    owner=open(Path(state["scratch"])/"reproduction-owner.lock","a")
    fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
    execute(target,["sha256sum","-c","frozen_inputs.sha256"],"frozen-check")
    manifest=csvrows(target/"manifest.csv");all_names={r["case"] for r in manifest}
    smoke=[r["case"] for r in manifest if r["kind"]!="main"]
    if stage=="case":
        if case not in all_names:raise ValueError("unknown case; use manifest.csv exact case name")
        lock=open(Path(state["scratch"])/"campaign.lock","a");fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        execute(target,[sys.executable,"-Bu","run.py","case","--case",case,"--jobs","1"],"case")
        execute(target,[sys.executable,"-Bu","audit.py","--jobs","1",case],"case-audit")
        return
    if stage=="audit":
        args=[sys.executable,"-Bu","audit.py","--jobs",str(min(jobs,4))]
        if case:
            if case not in all_names:raise ValueError(case)
            args.append(case)
        execute(target,args,"audit-only");return
    if stage in ("ring","all"):execute(target,[sys.executable,"-Bu","ringtest.py"],"ring")
    if stage=="ring":return
    if stage in ("smoke","all"):
        if not (target/"ring.pass").exists():raise RuntimeError("run --stage ring first")
        execute(target,[sys.executable,"-Bu","campaign.py","smoke",str(min(jobs,4))],"smoke")
        execute(target,[sys.executable,"-Bu","audit.py","--jobs",str(min(jobs,4)),*smoke],"smoke-audit")
        execute(target,[sys.executable,"-Bu","smoke_check.py"],"smoke-check")
    if stage=="smoke":return
    if stage in ("A","B","C","all"):
        if not ((target/"smoke.pass").exists() and (target/"ring.pass").exists()):raise RuntimeError("ring + audited smoke prerequisites required")
        execute(target,[sys.executable,"-Bu","campaign.py",stage,str(jobs)],"campaign-"+stage)
    print(json.dumps(dict(done=True,stage=stage,clone=str(target),scratch=state["scratch"]),ensure_ascii=False))

def main():
    ap=argparse.ArgumentParser(description=__doc__);sub=ap.add_subparsers(dest="command",required=True)
    p=sub.add_parser("plan");p.add_argument("--source",type=Path,default=source_default());p.add_argument("--deep",action="store_true")
    p=sub.add_parser("create");p.add_argument("--source",type=Path,default=source_default());p.add_argument("--name")
    p=sub.add_parser("run");p.add_argument("--clone",type=Path,required=True);p.add_argument("--stage",choices=("ring","smoke","A","B","C","all","case","audit"),required=True)
    p.add_argument("--case");p.add_argument("--jobs",type=int,default=4);p.add_argument("--allow-active",action="store_true")
    a=ap.parse_args()
    if a.command=="plan":
        info=preflight(a.source,a.deep);patched(a.source,Path(info["binary"]))
        print(json.dumps(info,ensure_ascii=False,indent=2))
    elif a.command=="create":create(a.source,a.name)
    else:run(a.clone,a.stage,a.jobs,a.case,a.allow_active)
if __name__=="__main__":main()
