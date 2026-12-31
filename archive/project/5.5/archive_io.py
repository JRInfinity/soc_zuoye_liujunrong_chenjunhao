"""Launch and preserve new gem5 processes in isolated Linux output directories."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
from plan import BATCH, ROOT
import shutil
import subprocess
from zoneinfo import ZoneInfo

def now():
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")


def digest(path, reader=open):
    with reader(path, "rb") as source:
        h = sha256()
        size = 0
        while chunk := source.read(4 * 1024 * 1024):
            size += len(chunk)
            h.update(chunk)
    return size, h.hexdigest()


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def reserve():
    stores = (ROOT, Path("."))
    for store in stores:
        if shutil.disk_usage(store).free < 45 * 1024**3:
            raise RuntimeError(f"Insufficient working reserve at {store}")


def archive_file(source, target):
    if source.suffix in (".txt", ".log", ".jsonl", ".bin") and source.stat().st_size >= 512 * 1024:
        result = target.with_suffix(target.suffix + ".gz")
        temporary = result.with_suffix(".tmp")
        original_bytes, original_sha = digest(source)
        with source.open("rb") as infile, temporary.open("xb") as outfile:
            with gzip.GzipFile(fileobj=outfile, mode="wb", filename="", compresslevel=2, mtime=0) as comp:
                shutil.copyfileobj(infile, comp, 4 * 1024 * 1024)
        assert digest(temporary, gzip.open) == (original_bytes, original_sha), source
        temporary.replace(result)
        # The new-run scratch copy is released only after immutable bytes and
        # the independent decompression pass are both on the project volume.
        assert result.is_file() and source.resolve().is_relative_to(ROOT / "runs")
        source.unlink()
        return dict(file=result.name, raw_file=target.name,
                    raw_bytes=original_bytes, raw_sha256=original_sha, codec="gzip",
                    archive_bytes=result.stat().st_size)
    if target.name not in ("launch.json", "command.txt", "receipt.json"):
        shutil.copyfile(source, target)
    original = digest(source)
    assert digest(target) == original, source
    return dict(file=target.name, raw_file=target.name, raw_bytes=original[0],
                raw_sha256=original[1], codec="identity", archive_bytes=target.stat().st_size)


