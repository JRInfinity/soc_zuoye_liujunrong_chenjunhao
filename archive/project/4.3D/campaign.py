"""Bounded execution. A cost replay enters the queue only after its online audit."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from archive_io import now, write_json
from native_support import table
from plan import BATCH, C43, INPUTS, LIVE, REPLAY, alias_map, frozen, mains
from run import launch, official

def inspect_case(case, run_again=False):
    target = official(case)
    if target is None or run_again:
        if launch(case, retry=run_again):
            raise RuntimeError(f"{case.name} failed; inspect its receipt before retrying")
    from audit_native import validate
    from audit_control import reconstruct
    result = validate(case)
    reconstruct(case)
    return dict(case=case.name, kind=case.kind, status="PASS", time=now(),
                run=official(case).relative_to(BATCH).as_posix(), slots=result["slots"])

def queue(cases, jobs, stage):
    output = {}
    failures = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        pending = {pool.submit(inspect_case, c):c for c in cases}
        for task in as_completed(pending):
            case = pending[task]
            try:
                output[case.name] = task.result()
            except Exception as exc:
                failures.append(case.name)
                output[case.name] = dict(case=case.name, kind=case.kind, status="FAIL",
                                         time=now(), run="", slots="")
                print(case.name, repr(exc), flush=True)
                import traceback
                traceback.print_exception(exc)
            table(BATCH / f"progress_{stage}.csv", [output[c.name] for c in cases if c.name in output])
    if failures:
        raise RuntimeError(f"{stage} failed at {failures}. Receipts and progress have been retained.")

def events(path):
    raw = json.loads((path / "control_events.json").read_text())
    return [[row["t"], row["w"]] for row in raw]

def schedule_bytes(rows):
    return (json.dumps(rows, separators=(",", ":")) + "\n").encode("ascii")

def schedule_data(load, modes):
    sources = {}
    for mode in modes:
        case = f"{load}-r{mode}"
        path = BATCH / "schedules" / (case + ".json")
        data = path.read_bytes()
        assert data == schedule_bytes(events(official(f"{load}-{mode}")))
        sources[case] = (path, data)
    return sources

def map_replays():
    aliases = {}
    for load in INPUTS:
        online = schedule_data(load, LIVE)
        seen = {}
        for mode in ("rd", "rh"):
            path = frozen(f"{load}-{mode}")
            data = (C43 / "schedules" / f"{load}-{mode}.json").read_bytes()
            assert data == schedule_bytes(events(path))
            prior = json.loads((path / "control_audit.json").read_text())["control"]
            assert prior["on32"] == prior["slow_us"] == 0
            seen[data] = (f"{load}-{mode}",path)
        for name, (schedule, data) in online.items():
            if data in seen:
                source, path = seen[data]
                aliases[name] = dict(source_case=source, path=Path(
                    "../" + path.relative_to(BATCH.parent).as_posix()).as_posix()
                    if path.is_relative_to(C43) else path.relative_to(BATCH).as_posix(),
                    schedule_sha256=sha256(data).hexdigest(), starts=len(json.loads(data)))
            else:
                seen[data] = (name, BATCH / "runs" / name)
    for row in aliases.values():
        source = row["source_case"]
        if not row["path"].startswith("../"):
            row["path"] = (Path(row["path"]) / "attempt-01").as_posix()
    write_json(BATCH / "replay_sources.json", aliases)
    print(f"Frozen {len(aliases)} replay aliases", flush=True)

def fix_new_alias_attempt_paths():
    aliases = alias_map()
    for row in aliases.values():
        if not row["path"].startswith("../"):
            row["path"] = official(row["source_case"]).relative_to(BATCH).as_posix()
    write_json(BATCH / "replay_sources.json", aliases)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("online", "replay", "all", "audit"))
    parser.add_argument("--jobs",type=int,default=12)
    parser.add_argument("--skip-pilot",action="store_true")
    args = parser.parse_args()
    assert 1 <= args.jobs <= 12
    cases = mains()
    if args.stage in ("online","all"):
        live = [c for c in cases if c.kind=="online" and not (args.skip_pilot and c.name=="D5-u20")]
        queue(live,args.jobs,"online")
    if args.stage in ("replay","all"):
        assert not args.skip_pilot
        assert all((official(c)/"control_audit.json").exists() for c in cases if c.kind=="online")
        map_replays()
        queue([c for c in cases if c.kind=="replay" and not c.reuse],args.jobs,"replay")
        fix_new_alias_attempt_paths()
    if args.stage=="audit":
        for c in cases:
            if not c.reuse:
                inspect_case(c)

if __name__ == "__main__":
    main()
