"""Run the cumulative media guard controls, including the existing regressions."""

import argparse
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from check_run import check_run, l1d_read_sample
from check_shared_pipeline import check as shared_check
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import INTERVALS, ORIGINAL, Replay, create_plan, info
from media_crossover_report import configuration
from media_phase import CROSS, Case as PhaseCase
from scale_metrics import check, integer, stats_at

PHASE = PROJECT / "runs" / "media-phase.public"
RATES = (60, 75, 90)
REFERENCE = CROSS / "f75-slack-track75"


@dataclass(frozen=True)
class Case:
    loop: str
    fps: int
    phase: str
    variant: str

    @property
    def name(self):
        return f"{self.loop}-f{self.fps}-{self.phase}-{self.variant}"

    @property
    def guard(self):
        return int(self.variant.removeprefix("g")) if self.variant.startswith("g") else 0

    @property
    def service(self):
        return 6 if self.variant == "service6" else 4

    @property
    def isp_delay(self):
        return PhaseCase(self.fps, "slack", self.phase).phase


def old_cases():
    return [Case("open", fps, "original", v) for fps in (75, 90) for v in ("service4", "service6")] + [
        Case("open", fps, "align", "service4") for fps in (75, 90)] + [
        Case("closed", fps, "original", v) for fps in RATES for v in ("rt", "service4")]


def new_cases():
    return [Case("closed", fps, "original", v) for fps in (75, 60, 90) for v in ("g512", "g1024", "service6")] + [
        Case("open", fps, phase, v) for fps in (75, 90) for phase in ("original", "align")
        for v in (("g512", "g1024", "rt") if phase == "original" else ("g512", "g1024", "service6"))] + [
        Case("open", 75, "original", "disabled-regression")]


def boundary_row(fps, policy):
    return next(row for row in csv_rows(ORIGINAL / "results.csv") if row["case"] == f"f{fps}-c16-{policy}")


def baseline(fps):
    return Path(boundary_row(fps, "slack")["baseline"])


def feedback_baseline(fps):
    return Path(boundary_row(fps, "slack")["feedback_baseline"]) / "stats.txt"


def old_path(case):
    if case.loop == "closed":
        return Path(boundary_row(case.fps, "rt" if case.variant == "rt" else "slack")["run"])
    if case.phase == "original" and case.variant == "service4":
        return CROSS / f"f{case.fps}-slack-track75"
    variant = "align" if case.phase == "align" else "service6"
    return Path(next(row["run"] for row in csv_rows(PHASE / "manifest.csv")
                     if row["case"] == f"f{case.fps}-slack-{variant}" and row["status"] == "complete"))


def run_command(parent, name, binary, cpu, npu, mode, options):
    case_dir = parent / name
    case_dir.mkdir(exist_ok=True)
    attempts = sorted(case_dir.glob("attempt-*"))
    for attempt in attempts:
        if successful(attempt):
            return attempt
    tag = f"attempt-{len(attempts)+1:02d}"
    run = case_dir / tag
    env = dict(os.environ, FINAL_GEM5_BIN=str(binary), FINAL_SCALE_BATCH=str(case_dir), PYTHONDONTWRITEBYTECODE="1")
    command = ["bash", str(PROJECT / "run_scale.sh"), tag, str(cpu), str(npu), mode, "24", *options]
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            encoding="utf-8", errors="replace")
    run.mkdir(exist_ok=True)
    (run / "runner.log").write_text(result.stdout, encoding="utf-8")
    (run / "launcher-status.txt").write_text(f"exit_code={result.returncode}\n", encoding="utf-8")
    check(result.returncode == 0 and successful(run), f"{run}: {result.stdout[-1400:]}")
    return run


def run_capture(parent, case, binary, plan, slices=INTERVALS, policy=None):
    ns, ps = divmod(case.isp_delay, 1000)
    options = ["--streams", "isp,display", "--stream-fps", str(case.fps), "--stream-buffer", "3",
               "--stream-prefill", "50us", "--isp-phase", f"{ns}.{ps:03d}ns", "--display-phase", "0ns",
               "--roi-ticks", str(slices * SLICE_TICKS), "--roi-slices", str(slices), "--progress-stats",
               "--compute-cycles", "16", "--compute-cycles-second", "16", "--stream-loss-trace",
               "--dma-policy", policy or ("rt" if case.variant == "rt" else "slack"),
               "--dma-service", f"{case.service}us"]
    if case.guard:
        options.extend(("--media-guard-tail", f"{case.guard}ns"))
    if case.loop == "open":
        options.extend(("--budget-track", ",".join(str(row["period_cycles"]) for row in plan[:slices])))
    else:
        options.extend(("--feedback-baseline", str(feedback_baseline(case.fps)), "--feedback-max-period", "96"))
    return run_command(parent, case.name, binary, 4, 2, "performance", options)


def compare_disabled(run, count, plan):
    observed, ref = info(run), info(REFERENCE)
    check(not observed["feedback"] and observed["roi_start"] == ref["roi_start"] and
          observed["stream_start"] == ref["stream_start"] and
          observed["replay_periods"] == [row["period_cycles"] for row in plan[:count]],
          "Disabled guard changed the replay setup")
    if count == INTERVALS:
        check(observed["stream_end"] == ref["stream_end"], "Disabled guard changed the media tail state")
    cols = ("system.dma_budget.slots", "system.dma_budget.grants", "system.dma_budget.agedGrants",
            "system.dma_budget.npuRoundRobinReassignments")
    cols += tuple(f"system.{source}.{metric}" for source, metrics in (
        *[(f"cpu{i}", ("numCycles", "commitStats0.numInsts")) for i in range(4)],
        *[(f"npu{i}", ("completedTiles", "newRequests", "readResponses", "writeResponses")) for i in range(2)],
        *[(f"stream{i}", ("rasterLines", "deliveredLines", "overflowLines", "underflowLines",
                           "newRequests", "issuedBytes", "responseBytes")) for i in range(2)]) for metric in metrics)
    blocks = stats_at(run, observed)
    originals = stats_at(REFERENCE, ref)
    for index, (new, old) in enumerate(zip(blocks, originals), 1):
        check(new["simTicks"] == old["simTicks"] and
              all(integer(new, key) == integer(old, key) for key in cols) and
              all(l1d_read_sample(new, f"cpu{i}") == l1d_read_sample(old, f"cpu{i}") for i in range(4)),
              f"Disabled guard differs from the original in slice {index}")
        check(all(integer(new, f"system.dma_budget.mediaGuard{suffix}") == 0
                  for suffix in ("Triggers", "Overrides", "FromNpu", "OverAging")), "Disabled guard fired")
    check(len(blocks) == count and configuration(run)["system.dma_budget"].getint("media_guard_tail") == 0,
          "Missing windows or guard was enabled")
    return len(cols) + 8


def verify(root, binary, plan):
    parent = root / "verification"
    parent.mkdir(exist_ok=True)
    results = []
    for name, delay in (("functional-normal", 0), ("functional-delayed", 2500), ("shared-pipeline", 0)):
        options = ["--compute-cycles", "1000", "--output-ring-tiles", "2", "--reserved-pages", "1",
                   "--roi-slices", "1", "--delay-x1-cycles", str(delay)]
        if name == "shared-pipeline":
            scratch = Path(os.environ.get("FINAL_GEM5_WORK", str(Path('build-work').resolve() / "soc-final-build")))
            options += ["--shared-pipeline", "--binary", str(scratch / "workload" / "pipeline"), "--compute-cycles", "100"]
        run = run_command(parent, name, binary, 1, 1, "functional", options)
        if name == "shared-pipeline":
            shared_check(run)
        else:
            check_run(run, name)
        results.append(dict(case=name, status="pass", run=str(run), matched_slices="", fields=""))
    run = run_capture(parent, Case("open", 75, "original", "disabled-prefix"), binary, plan, slices=20)
    fields = compare_disabled(run, 20, plan)
    results.append(dict(case="disabled-prefix", status="pass", run=str(run), matched_slices=20, fields=fields))
    atomic_csv(root / "verification.csv", results)
    print("Functional and disabled-prefix verification passed", flush=True)


def verify_group_guard(root, binary, plan):
    prefix = 40
    run = run_capture(root / "verification", Case("open", 75, "align", "g512"), binary, plan,
                      slices=prefix, policy="slack-npu-rr")
    data = info(run)
    blocks = stats_at(run, data)
    budget = "system.dma_budget."
    check(data["dma_policy"] == "slack-npu-rr" and data["replay_periods"] ==
          [row["period_cycles"] for row in plan[:prefix]] and len(blocks) == prefix,
          "Group interaction check used the wrong setup")
    previous = 0
    for current, target in zip(blocks, plan):
        slots = integer(current, budget + "slots")
        check(slots - previous == target["expected_slots"], "Group interaction check changed gate opportunities")
        previous = slots
    final = blocks[-1]
    cfg = configuration(run)["system.dma_budget"]
    overrides = integer(final, budget + "mediaGuardOverrides")
    reassignments = integer(final, budget + "npuRoundRobinReassignments")
    check(cfg.getboolean("npu_round_robin") and cfg.getint("media_guard_tail") == 512000 and
          overrides > 0 and reassignments > 0, "The dev prefix did not exercise both guard and NPU round robin")
    atomic_csv(root / "group_smoke.csv", [dict(status="pass", slices=prefix, overrides=overrides,
                                              npu_rr_reassignments=reassignments, run=str(run))])
    print(f"Group interaction verified ({overrides} guard overrides, {reassignments} NPU reassignments)", flush=True)


def sweep(root, binary, plan, jobs):
    verified = csv_rows(root / "verification.csv")
    check(len(verified) == 4 and all(row["status"] == "pass" for row in verified), "Run verification first")
    parent = root / "cases"
    parent.mkdir(exist_ok=True)
    rows = {case: dict(case=case.name, loop=case.loop, fps=case.fps, phase=case.phase, variant=case.variant,
                       guard_ns=case.guard, status="queued", run="", error="") for case in new_cases()}
    atomic_csv(root / "manifest.csv", list(rows.values()))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {pool.submit(run_capture, parent, case, binary, plan): case for case in rows}
        for future in as_completed(tasks):
            case = tasks[future]
            try:
                rows[case].update(status="complete", run=str(future.result()))
            except Exception as exc:
                rows[case].update(status="failed", error=str(exc))
            atomic_csv(root / "manifest.csv", list(rows.values()))
            print(f"{case.name}: {rows[case]['status']} {rows[case]['error']}", flush=True)
    check(all(row["status"] == "complete" for row in rows.values()), "See manifest.csv for failed attempts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("stage", choices=("verify", "run", "group-smoke"))
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    root = args.batch.resolve()
    binary = Path((root / "gem5.txt").read_text().strip())
    check(binary.is_file() and args.jobs > 0, "Build gem5 or correct the run configuration")
    plan = create_plan(Replay(75, 75, "slack"))
    atomic_csv(root / "open_track.csv", plan)
    if args.stage == "verify":
        verify(root, binary, plan)
    elif args.stage == "group-smoke":
        verify_group_guard(root, binary, plan)
    else:
        sweep(root, binary, plan, args.jobs)
