"""Verify local sources against the simulation host, optionally round-trip the patch with Git."""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE=Path(__file__).resolve().parent/"implementation"
SOURCES=HERE/"FinalProject"
PATCH=HERE/"media-guard.patch"
NAMES={"system.py","npu/TileNpu.py","npu/dma_budget.cc","npu/dma_budget.hh",
       "npu/stream_dma.cc","npu/stream_dma.hh"}


def sha(content):
    return hashlib.sha256(content).hexdigest()


def verify_sources():
    with (HERE/"source_hashes.csv").open(encoding="utf-8-sig",newline="") as inp:
        metadata=list(csv.DictReader(inp))
    assert len(metadata)==len(NAMES) and {r["path"] for r in metadata}==NAMES
    originals={}
    for r in metadata:
        name=r["path"]
        data=(SOURCES/name).read_bytes()
        normalized=data.decode("utf-8").replace("\r\n","\n").encode("utf-8")
        assert sha(normalized)==r["sha256_utf8_lf"],name
        assert len(data)==int(r["bytes"]) and sha(data)==r["sha256_raw"],name
        originals[name]=normalized
    diff=PATCH.read_text(encoding="utf-8")
    pairs=re.findall(r"^diff --git a/(\S+) b/(\S+)$",diff,flags=re.M)
    assert len(pairs)==len(NAMES) and set(pairs)=={(s,s) for s in NAMES}
    assert set(re.findall(r"^--- a/(\S+)$",diff,re.M))==NAMES
    assert set(re.findall(r"^\+\+\+ b/(\S+)$",diff,re.M))==NAMES
    print("Six desktop byte counts, original SHA-256 and UTF-8/LF hashes matched, patch paths checked.")
    return originals


def check_with_git(files):
    git=shutil.which("git")
    if not git:
        raise RuntimeError("Install Git to run the optional --git check.")
    with tempfile.TemporaryDirectory(prefix="soc-guard-") as tmp:
        root=Path(tmp)
        # Apply only to a disposable tree, independent of a project worktree and index.
        for name,data in files.items():
            p=root/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(data)
        clean={k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        clean.update(GIT_CEILING_DIRECTORIES=str(root.parent),GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)
        def apply(*opts):
            cmd=[git,"-c","core.autocrlf=false","apply","--no-index",*opts,str(PATCH)]
            subprocess.run(cmd,cwd=root,env=clean,check=True)
        apply("--reverse","--check")
        apply("--reverse")
        assert all((root/n).read_bytes()!=files[n] for n in NAMES)
        assert b"media_guard_tail" not in (root/"npu/TileNpu.py").read_bytes()
        apply("--check")
        apply()
        assert all((root/n).read_bytes()==files[n] for n in NAMES)
    print("Reverse and forward git apply restored all six source files byte-for-byte.")


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser=argparse.ArgumentParser()
    parser.add_argument("--git",action="store_true",help="Also round-trip the patch on disposable copies")
    args=parser.parse_args()
    files=verify_sources()
    if args.git:
        check_with_git(files)
