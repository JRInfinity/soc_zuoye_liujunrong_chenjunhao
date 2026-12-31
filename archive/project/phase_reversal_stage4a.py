"""Schedule frozen Stage 4A inputs on the existing RISCV gem5 binary."""

import argparse
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from fractions import Fraction
from itertools import product
from pathlib import Path

from dram_forensics import command_from, edit_option
from media_boundary import PROJECT, atomic_csv, csv_rows, successful
from media_crossover import info
from media_generalization import sha256
from phase_reversal_stage1 import BASE, GEM5_SHA, POLICIES, launch, now, option, original
from phase_reversal_stage3 import audit_prior
from phase_reversal_stage4a_seed import SEEDS, build_seeds, persist, sha
from scale_metrics import check


STAGE3 = PROJECT/"runs/phase-reversal-stage3.public"
HIST = PROJECT/"runs/media-feedback-cap.public"
RATES = (75, 90)
REGRESSION = (105, 120)
MODES = ("confirm1", "confirm2")
CAP = {75: 68, 90: 56, 105: 48, 120: 40}
DELAYS = {75: 9_876_543, 90: 6_275_720, 105: 0, 120: 0}
DEADLINES = {75: (2754, 2754), 90: (3305, 3304), 105: (3856, 3855), 120: (4406, 4406)}
SLICES = 340


def phase_check():
    for fps in RATES:
        t = Fraction(10**12, 1080*fps)
        check(round((50_000_000-t/4) % t) == DELAYS[fps], "Frozen quarter-line delay changed")
    audit_prior()
    checked = csv_rows(STAGE3/"reference_match.csv")
    hashes = csv_rows(STAGE3/"input_hashes.csv")
    frozen = STAGE3/"system_confirm.py"
    check(len(checked) == 4 and all(row["stats_match"] == row["full_feedback_and_roi_match"] == "1" for row in checked) and
          sha(frozen.read_bytes()) == next(row["sha256"] for row in hashes if row["path"] == str(frozen)),
          "Stage 3 isolated configuration or its acceptance changed")


def hist_run(fps, policy):
    return HIST/"cases"/f"f{fps}-c16-{policy}-cap{CAP[fps]}"/"attempt-01"


def hist_controls(fps, policy):
    run = hist_run(fps, policy)
    row = next(r for r in csv_rows(HIST/"pairing.csv") if r["case"] == run.parent.name)
    wait_ref, ipc = Path(row["calibration"]), Path(row["baseline"])
    if not ipc.is_absolute():
        ipc = HIST/"cases"/ipc/"attempt-01"
    check(all(successful(r) for r in (run, wait_ref, ipc)) and option(command_from(run), "--feedback-baseline") == str(wait_ref/"stats.txt"),
          f"Missing original paired regression references: {run}")
    return wait_ref, ipc


def case_row(name, group, source, fps="", seed="", policy="", mode="", slices="", calibration="", baseline="", dependencies=()):
    return dict(case=name, scope=group, fps=fps, cycles=16 if fps in REGRESSION else 256 if fps in RATES else "",
                phase="quarter" if fps in RATES else "original" if fps in REGRESSION else "", seed_index=seed,
                policy=policy, mode=mode, cap=CAP.get(fps, ""), isp_delay_ps=DELAYS.get(fps, ""), roi_slices=slices,
                source=str(source), calibration=str(calibration), baseline=str(baseline), dependencies="|".join(dependencies),
                status="queued", run="", started="", ended="", error="")


def base_name(fps, seed, slices):
    return f"base-f{fps}-s{seed}-w{slices*100}"


def design(batch, binaries, config, probe_config, gem5):
    for slices in (20, 340):
        for fps, seed in product(RATES, range(1,4)):
            c = command_from(BASE)
            c[2] = str(config)
            for flag, value in (("--binary", binaries[seed]), ("--stream-fps", fps), ("--compute-cycles", 256),
                                ("--compute-cycles-second", 256), ("--isp-phase", f"{DELAYS[fps]}ps"),
                                ("--roi-slices", slices), ("--roi-ticks", slices*100_000_000)):
                edit_option(c, flag, value)
            yield case_row(base_name(fps, seed, slices), "baseline", BASE, fps, seed, "cpu-only", slices=slices), c
    for seed in range(len(SEEDS)):
        probe = batch/"seeds"/str(seed)/"probe"
        yield case_row(f"probe-s{seed}", "probe", BASE, seed=seed), [gem5, "--outdir=placeholder", str(probe_config), "--binary", str(probe)]
    for fps, policy, mode in product(REGRESSION, POLICIES, MODES):
        ref = hist_run(fps, policy)
        cal, base = hist_controls(fps, policy)
        c = command_from(ref)
        c[2] = str(config)
        if mode == "confirm2":
            c.extend(("--feedback-up-confirm", "2"))
        yield case_row(f"reg-f{fps}-c16-s0-{policy}-{mode}", "regression", ref, fps, 0, policy, mode, SLICES, cal, base), c
    for fps, seed, policy, mode in product(RATES, range(1,4), POLICIES, MODES):
        ref = original("original", policy)
        c = command_from(ref)
        c[2] = str(config)
        for flag, value in (("--binary", binaries[seed]), ("--stream-fps", fps), ("--isp-phase", f"{DELAYS[fps]}ps"),
                            ("--feedback-max-period", CAP[fps])):
            edit_option(c, flag, value)
        if mode == "confirm2":
            c.extend(("--feedback-up-confirm", "2"))
        deps = base_name(fps, seed, 20), base_name(fps, seed, 340)
        yield case_row(f"hold-f{fps}-c256-s{seed}-{policy}-{mode}", "holdout", ref, fps, seed, policy, mode, SLICES, dependencies=deps), c


def record_frozen(batch, cases, config, probe_config, gem5):
    files = {Path(gem5), config, probe_config, PROJECT/"system.py", PROJECT/"check_run.py", PROJECT/"matrices.py",
             PROJECT/"pointer_chase.S", PROJECT/"streaming.S", Path(__file__), PROJECT/"phase_reversal_stage4a_seed.py",
             STAGE3/"system_confirm.py", STAGE3/"reference_match.csv"}
    inputs = set()
    for row, command in cases:
        ref = Path(row["source"])
        files.update(ref/name for name in ("config.ini", "run.json", "command.txt"))
        if row["scope"] != "probe":
            inputs.update(Path(option(command, arg)) for arg in ("--input", "--input-second"))
            files.add(Path(option(command, "--binary-second")))
        files.add(Path(option(command, "--binary")))
        if row["scope"] == "regression":
            for path in (row["calibration"], row["baseline"]):
                files.update(Path(path)/name for name in ("config.ini", "run.json", "command.txt", "stats.txt"))
    matrix = batch/"inputs"
    matrix.mkdir(exist_ok=True)
    mappings = {}
    for path in inputs:
        data = path.read_bytes()
        check(len(data) == 768, f"Invalid matrices: {path}")
        dest = matrix/f"{sha(data)}.bin"
        persist(dest, data)
        mappings[path] = dest
        files.update((path, dest))
    hash_rows = []
    for f in sorted(files):
        with f.open("rb") as source:
            hash_rows.append(dict(path=str(f), bytes=f.stat().st_size, sha256=sha256(source)))
    check(next(row["sha256"] for row in hash_rows if row["path"] == gem5) == GEM5_SHA, "Different simulator binary")
    atomic_csv(batch/"input_hashes.csv", hash_rows)
    atomic_csv(batch/"matrix_refs.csv", [dict(source=str(k), copy=str(v), sha256=v.stem) for k,v in sorted(mappings.items())])
    (batch/"gem5_build_info.txt").write_text(subprocess.check_output([gem5, "--build-info"],text=True), encoding="utf-8")


def run_queue(batch, scratch, cases, jobs):
    pending = list(cases)
    by_name = {row["case"]: row for row, _ in cases}
    def export():
        atomic_csv(batch/"manifest.csv", by_name.values())
    export()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        active = {}
        while pending or active:
            for row, command in pending[:]:
                if len(active) == jobs:
                    break
                dependencies = [by_name[k] for k in row["dependencies"].split("|") if k]
                if any(r["status"] in ("failed", "blocked") for r in dependencies):
                    row.update(status="blocked",error="A paired CPU-only run failed")
                    pending.remove((row, command))
                elif all(r["status"] == "complete" for r in dependencies):
                    if dependencies:
                        row["calibration"], row["baseline"] = (r["run"] for r in dependencies)
                        edit_option(command, "--feedback-baseline", Path(row["calibration"])/"stats.txt")
                    row["status"] = "running"
                    active[pool.submit(launch, batch, scratch, row, command)] = row
                    pending.remove((row, command))
            export()
            check(active or not pending, "No eligible Stage 4A task")
            if active:
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for task in done:
                    row = active.pop(task)
                    try:
                        run, start, end = task.result()
                        row.update(status="complete", run=str(run), started=start, ended=end)
                    except Exception as exc:
                        row.update(status="failed", error=str(exc))
                    print(f"END {row['case']} {row['status']} {row['error']}", flush=True)
                export()
    check(all(row["status"] == "complete" for row in by_name.values()), f"Review failures in {batch/'manifest.csv'}")


def execute(batch, jobs):
    phase_check()
    if (batch/"manifest.csv").exists():
        rows = csv_rows(batch/"manifest.csv")
        check(len(rows) == 48 and set(r["scope"] for r in rows) == {"baseline","probe","regression","holdout"}, "Not a Stage 4A batch")
        suffix = now().replace(":", "").replace("+", "_")
        shutil.copy2(batch/"manifest.csv", batch/f"manifest-before-resume-{suffix}.csv")
        shutil.copy2(batch/"input_hashes.csv", batch/f"input_hashes-before-resume-{suffix}.csv")
    else:
        check(not any(batch.iterdir()), f"Choose a new empty directory: {batch}")
    scratch = Path(tempfile.mkdtemp(prefix="phase-reversal-stage4a.", dir="/tmp"))
    avail = [shutil.disk_usage(p).free for p in (scratch, batch)]
    check(min(avail) >= 16*2**30, "Stage 4A needs workspace for raw statistics")
    batch / f"machine-{scratch.name.rsplit('.', 1)[-1]}.txt".write_text("Build metadata omitted.\n", encoding="utf-8")
    config = batch/"system_confirm.py"
    probe_config = batch/"probe_config.py"
    persist(config, (STAGE3/"system_confirm.py").read_bytes())
    persist(probe_config, (PROJECT/"phase_reversal_stage4a_probe_config.py").read_bytes())
    gem5 = command_from(original("original", "rt"))[0]
    origin = Path(info(BASE)["binaries"][0])
    binaries = build_seeds(batch, origin)
    cases = list(design(batch, binaries, config, probe_config, gem5))
    check(len(cases) == len({row["case"] for row,_ in cases}) == 48, "Wrong frozen case set")
    record_frozen(batch, cases, config, probe_config, gem5)
    os.environ["PYTHONPATH"] = str(PROJECT)
    subprocess.run(["python3", "-c", "import check_run; assert callable(check_run.l1d_read_sample)"], cwd=batch,
                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), check=True)
    (batch/"run_environment.txt").write_text(f"PYTHONPATH={PROJECT}\nPYTHONDONTWRITEBYTECODE=1\ncheck_run_import=verified\n",encoding="utf-8")
    run_queue(batch, scratch, cases, jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", nargs="?", type=Path)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    check(1 <= args.jobs <= 10, "Stage 4A supports up to ten workers")
    batch = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="phase-reversal-stage4a.",dir=PROJECT/"runs"))
    batch.mkdir(exist_ok=True)
    print(f"batch={batch}", flush=True)
    execute(batch, args.jobs)
