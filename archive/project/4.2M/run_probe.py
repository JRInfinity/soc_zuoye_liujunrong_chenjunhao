"""Launch and preserve new gem5 processes in isolated Linux output directories."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from zoneinfo import ZoneInfo

BATCH = Path(__file__).resolve().parent
REFERENCE = BATCH.parent / "4.1"
ROOT = Path((BATCH / "build_root.txt").read_text().strip())
assert ROOT == Path('build-work').resolve() / BATCH.name
BINARY_FILE = BATCH / "new_binary.txt"
FROZEN_BINARY = "87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e"
PULSE_MODES = ("none", "n0-borrow", "n1-borrow", "n0-no-borrow", "n1-no-borrow", "both")


@dataclass(frozen=True)
class Case:
    name: str
    reference: str
    mode: str
    window_us: int
    kind: str
    onset_us: int = 500


def plan():
    return [
        Case("m-calibration", "calibration", "calibration", 10_000, "calibration"),
        *(Case(f"m-p{phase}-old-c2", f"p{phase}-c2", "old-c2", 40_000, "regression")
          for phase in (5000,500)),
        *(Case(f"m-p{phase}-{mode}", f"p{phase}-c2", mode, 40_000, "matched")
          for phase in (5000,500,100) for mode in ("c2","c3p8","c3ref")),
    ]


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


def historical(case):
    return REFERENCE / "runs" / case.reference / ("attempt-02" if case.kind=="calibration" else "attempt-01")


def official(case):
    for folder in sorted((BATCH / "runs" / case.name).glob("attempt-*"), reverse=True):
        receipt = folder / "receipt.json"
        if receipt.exists():
            info = json.loads(receipt.read_text())
            if info.get("exit") == 0 and info.get("archive") == "verified":
                return folder
    return None


def arguments(case, dest):
    source = historical(case) / "command.txt"
    old = shlex.split(source.read_text())
    assert len(old) > 3 and old[1].startswith("--outdir=")
    updated = [str(Path(BINARY_FILE.read_text().strip())),
               f"--outdir={dest}", str(BATCH / ("system_matched.py" if case.kind=="matched" else "system_probe.py")), *old[3:]]
    if case.kind=="matched":
        index=updated.index("--feedback-baseline")
        del updated[index:index+2]
        updated.extend(("--matched-calibration", str(BATCH/"target_calibration.json"), "--matched-mode", case.mode))
    replace = {
        "--roi-ticks": str(case.window_us * 1_000_000),
        "--roi-slices": str(case.window_us // 100),
        "--gem5-source": str(Path(BINARY_FILE.read_text().strip()).parents[2]),
    }
    for flag, value in replace.items():
        index = len(updated) - 1 - updated[::-1].index(flag)
        updated[index + 1] = value
    updated.extend(("--probe-mode", "regression"))
    return updated


def reserve():
    stores = (ROOT, Path("."))
    for store in stores:
        if shutil.disk_usage(store).free < 45 * 1024**3:
            raise RuntimeError(f"Insufficient working reserve at {store}")


def archive_file(source, target):
    if source.suffix in (".txt", ".log", ".jsonl") and source.stat().st_size >= 512 * 1024:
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


def run(case, retry=False):
    reserve()
    previous = official(case)
    if previous is not None and not retry:
        print(f"{now()} {case.name} reuse {previous.name}", flush=True)
        return 0
    location = BATCH / "runs" / case.name
    location.mkdir(parents=True, exist_ok=True)
    number = max((int(p.name.split("-")[-1]) for p in location.glob("attempt-*")), default=0) + 1
    public = location / f"attempt-{number:02d}"
    public.mkdir()
    local = ROOT / "runs" / case.name / public.name
    local.mkdir(parents=True)
    argv = arguments(case, local)
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join((str(BATCH), str(BATCH.parent)))
    env.update(PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", TZ="Asia/Shanghai")
    trace = {"case": case.name, "reference": case.reference,
             "kind": case.kind, "window_us": case.window_us, "probe_mode": case.mode,
             "attempt": public.name, "argv": argv, "cwd": str(local),
             "started": now(), "pythonpath": env["PYTHONPATH"]}
    write_json(public / "launch.json", trace)
    (public / "command.txt").write_text(shlex.join(argv) + "\n")
    shutil.copyfile(argv[2], public / "system_used.py")
    print(f"{trace['started']} {case.name} {public.name} start", flush=True)
    with (local / "simulation.log").open("wb") as output:
        result = subprocess.run(argv, cwd=local, env=env, stdout=output, stderr=subprocess.STDOUT)
    trace.update(exit=result.returncode, ended=now(), path=public.relative_to(BATCH).as_posix())
    write_json(public / "status.json", trace)
    try:
        trace["raw"] = [archive_file(p, public / p.name) for p in sorted(local.iterdir()) if p.is_file()]
        trace["archive"] = "verified"
    except Exception as error:
        trace.update(archive="failed", archive_error=repr(error))
        write_json(public / "receipt.json", trace)
        raise
    write_json(public / "receipt.json", trace)
    print(f"{trace['ended']} {case.name} {public.name} exit={result.returncode} archive=verified", flush=True)
    return result.returncode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=("pre", "matched", "case"))
    parser.add_argument("--case")
    parser.add_argument("--retry", action="store_true")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    assert 1 <= args.jobs <= 9
    groups = {"pre": lambda c: c.kind in ("calibration","regression"),
              "matched": lambda c: c.kind=="matched",
              "case": lambda c: c.name==args.case}
    cases = [c for c in plan() if groups[args.group](c)]
    assert cases
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        outcomes = list(pool.map(lambda case: run(case, args.retry), cases))
    return int(any(outcomes))


if __name__ == "__main__":
    raise SystemExit(main())
