"""Run only the Stage 4E probes and its sixteen native-warmup cases."""

import argparse
import os
import shlex
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_crossover import info
from media_crossover_report import configuration as read_configuration
from media_generalization import sha256
from phase_reversal_common_warmup import BUILD
from phase_reversal_stage1 import BASE, CALIBRATION, PHASES, POLICIES, now, option
from phase_reversal_stage4a_seed import persist
from scale_metrics import check


FULL = PROJECT / "runs/phase-reversal-stage4c-full.public"
MODEL = PROJECT / "phase4e"
CONFIG_NAME = "system_stage4e.py"
HISTORIES = ("BB", "BR", "RB", "RR")
CONTROL_KEYS = ("case", "phase", "policy", "transition", "mode")


def labels(row):
    return {k: row[k] for k in CONTROL_KEYS}


def sources():
    results = csv_rows(FULL / "results.csv")
    accepted = {r["case"] for r in results if r["cycles"] == "256" and r["mode"] == "confirm1" and r["track"] == "live"}
    reference = {r["case"]: Path(r["run"]) for r in csv_rows(FULL / "manifest.csv") if r["case"] in accepted and r["status"] == "complete"}
    check(len(reference) == 8 and all(successful(p) for p in reference.values()), "The eight accepted 4C references are required")
    return {(p, q, letter): reference[f"c256-{g}-{p}-{q}-confirm1"] for p in PHASES for q in POLICIES
            for letter, g in (("B", "block"), ("R", "row"))}


def configuration(batch):
    isolated = Path((batch / "isolated_root.txt").read_text().strip())
    binary = Path((batch / "gem5.txt").read_text().strip())
    check(binary.resolve() == binary == isolated / "gem5/build/RISCV/gem5.opt", "Unexpected isolated simulator path")
    builds = [p for p in batch.glob("build.*") if (p / "gem5.sha256").is_file() and successful(p)]
    attempt = max(builds, key=lambda p: (p / "ended.txt").read_text())
    with binary.open("rb") as f:
        digest = sha256(f)
    check(digest == (attempt / "gem5.sha256").read_text().split()[0], "Independent executable hash differs")
    active = batch / CONFIG_NAME
    persist(active, (MODEL / CONFIG_NAME).read_bytes())
    built = batch / "source-after" / CONFIG_NAME
    if built.read_bytes() != active.read_bytes():
        persist(built.with_name("system_stage4e-build-snapshot.py"), built.read_bytes())
        built.write_bytes(active.read_bytes())
    compile(active.read_bytes(), str(active), "exec")
    return binary, isolated / "gem5", active, digest


def command(path, binary, source, config, history):
    argv = command_from(path)
    argv[0], argv[2] = str(binary), str(config)
    if "--row-output" in argv:
        argv.remove("--row-output")
    edit_option(argv, "--gem5-source", source)
    argv.extend(("--phase4e-history", history))
    return argv


def entry(name, phase, policy, history, path, kind):
    return dict(case=name, phase=phase, policy=policy, transition=history, mode="confirm1" if kind != "single" else "fixed8",
                kind=kind, cycles=256, source=str(path), dependencies="", status="queued", run="", started="", ended="", error="")


def plan(binary, source, config, group, probe_warmup):
    refs = sources()
    if group == "main":
        for phase in PHASES:
            for policy in POLICIES:
                for history in HISTORIES:
                    path = refs[phase, policy, history[0]]
                    check(info(path)["roi_slices"] == 340, f"Invalid 4C reference: {path}")
                    argv = command(path, binary, source, config, history)
                    check(option(argv,"--feedback-up-confirm") == "1" and option(argv,"--feedback-baseline") == str(CALIBRATION/"stats.txt"),
                          f"Changed C1 rule or waiting baseline: {path}")
                    yield entry(f"{phase}-{policy}-{history}", phase, policy, history, path, "main"), argv
        return

    legacy = next(r for r in csv_rows(BUILD/"manifest-new.csv") if r["case"] == "reuse-c256-row" and r["status"] == "complete")
    for history, phase, policy in (("BR", "original", "rt"), ("RB", "half", "guard1024")):
        path = Path(legacy["run"])
        argv = command(path, binary, source, config, history)
        for k, v in (("--warmup-ticks", probe_warmup), ("--budget-period", 8), ("--roi-ticks", 8_000_000),
                     ("--roi-slices", 1), ("--dma-policy", "rt"), ("--streams", "isp"), ("--stream-fps", 75)):
            edit_option(argv, k, v)
        suffix = "" if probe_warmup == 360_000 else f"-w{probe_warmup}"
        single = entry(f"probe-single-{history}{suffix}", "original", "rt", history, path, "single")
        single["probe_warmup_ps"] = probe_warmup
        yield single, argv
        path = refs[phase, policy, history[0]]
        argv = command(path, binary, source, config, history)
        edit_option(argv, "--roi-ticks", 500_000_000)
        edit_option(argv, "--roi-slices", 5)
        mixed = entry(f"probe-soc-{history}", phase, policy, history, path, "mixed")
        mixed["probe_warmup_ps"] = 50_000_000
        yield mixed, argv


def fingerprints(batch, entries, active, digest, group):
    paths = {active, Path(__file__), MODEL/"audit.py", MODEL/"isolated_build.sh", PROJECT/"check_run.py",
             FULL/"results.csv", FULL/"manifest.csv"}
    for ref in (BASE, CALIBRATION, *(Path(r["source"]) for r, _ in entries)):
        paths.update(ref / f for f in ("command.txt", "config.ini", "run.json", "stats.txt", "simulation.log"))
    for _, argv in entries:
        paths.update(Path(argv[i+1]) for i, key in enumerate(argv[:-1]) if key in ("--input", "--input-second", "--binary", "--binary-second"))
    hashes = [dict(path=entries[0][1][0], bytes=Path(entries[0][1][0]).stat().st_size, sha256=digest)]
    for p in sorted(paths):
        if p.is_file():
            with p.open("rb") as f:
                hashes.append(dict(path=str(p), bytes=p.stat().st_size, sha256=sha256(f)))
    atomic_csv(batch/f"inputs-{group}.csv", hashes)


def launch(batch, scratch, row, template):
    root = batch/"cases"/row["case"]
    root.mkdir(parents=True, exist_ok=True)
    attempts = sorted(root.glob("attempt-*"))
    for prior in attempts:
        if successful(prior):
            return prior, *(prior.joinpath(f"{edge}.txt").read_text().strip() for edge in ("started", "ended"))
    label = f"attempt-{len(attempts)+1:02d}"
    saved, local = root/label, scratch/row["case"]/label
    saved.mkdir()
    local.mkdir(parents=True)
    cmd = [f"--outdir={local}" if arg.startswith("--outdir=") else arg for arg in template]
    started = now()
    code = -1
    try:
        cfg = read_configuration(Path(row["source"]))
        section = "system.cpu.workload" if row["kind"] == "single" else "system.cpu0.workload"
        cwd = cfg[section]["cwd"]
        for key, value in (("command", shlex.join(cmd)), ("cwd", cwd), ("started", started)):
            (local/f"{key}.txt").write_text(value+"\n", encoding="utf-8")
        print(f"START {row['case']} {started}", flush=True)
        with (local/"simulation.log").open("wb") as log:
            code = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
        check(code == 0 and (local/"run.json").is_file() and (local/"stats.txt").stat().st_size > 0,
              f"gem5 exit={code} or incomplete ROI")
    except Exception as exc:
        (local/"failure.txt").write_text(str(exc)+"\n", encoding="utf-8")
        raise
    finally:
        ended = now()
        (local/"status.txt").write_text(f"exit_code={code}\n", encoding="utf-8")
        (local/"ended.txt").write_text(ended+"\n", encoding="utf-8")
        shutil.copytree(local, saved, dirs_exist_ok=True)
    return saved, started, ended


def run_queue(batch, scratch, cases, jobs):
    manifest = batch/"manifest.csv"
    with ThreadPoolExecutor(max_workers=jobs) as workers:
        pending = {workers.submit(launch, batch, scratch, row, cmd): row for row, cmd in cases}
        for task in as_completed(pending):
            row = pending[task]
            try:
                run, started, ended = task.result()
                row.update(status="complete", run=str(run), started=started, ended=ended)
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            atomic_csv(manifest, [entry for entry, _ in cases])
            print(f"END {row['case']} {row['status']} {row['error']}", flush=True)
    check(all(row["status"] == "complete" for row, _ in cases), f"Review failures in {manifest}")


def run(batch, group, jobs, probe_warmup):
    from phase4e import audit
    import check_run

    check(Path(check_run.__file__).resolve() == PROJECT/"check_run.py", "Incorrect local Python source for read-miss feedback")
    binary, source, active, digest = configuration(batch)
    entries = list(plan(binary, source, active, group, probe_warmup))
    expected = 16 if group == "main" else 4
    check(len({r["case"] for r, _ in entries}) == len(entries) == expected, "Unexpected 4E matrix")
    if group == "main":
        probes = csv_rows(batch/"probe_audit.csv")
        check(len(probes) == 4 and all(r["pass_audit"] == "1" for r in probes), "The four short probes must pass before the main runs")
    stage = batch/"probe_runs" if group == "probes" else batch
    stage.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=f"phase-reversal-stage4e-{group}.",dir="/tmp"))
    check(all(shutil.disk_usage(p).free >= 8*2**30 for p in (scratch,stage)), "Insufficient space for full run evidence")
    manifest = stage/"manifest.csv"
    if manifest.exists():
        shutil.copy2(manifest, stage/f"manifest-before-{scratch.name}.csv")
    os.environ["PYTHONPATH"] = str(PROJECT)
    (stage/f"machine-{scratch.name}.txt").write_text(f"start={now()}\nworkers={jobs}\nscratch={scratch}\n"
                                                      f"python_check_run={check_run.__file__}\ngem5_sha256={digest}\n",encoding="utf-8")
    atomic_csv(manifest,[r for r,_ in entries])
    fingerprints(batch,entries,active,digest,group)
    run_queue(stage,scratch,entries,jobs)
    if group == "probes":
        audit.probes(batch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("group", choices=("probes","main"))
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--probe-warmup-ps", type=int, default=360_000)
    args = parser.parse_args()
    check(1 <= args.jobs <= 8, "Use no more than eight gem5 processes")
    run(args.batch.resolve(), args.group, min(args.jobs,4) if args.group=="probes" else args.jobs, args.probe_warmup_ps)
