"""Prepare a new launcher and a separate, matched-target control configuration."""
from pathlib import Path
import difflib

BATCH=Path(__file__).resolve().parent
A=BATCH.parent/"4.3A"
old=(A/"run_probe.py").read_text()
a=old.index("def plan():")
b=old.index("\ndef now():",a)
newplan='''def plan():
    return [
        Case("m-calibration", "calibration", "calibration", 10_000, "calibration"),
        *(Case(f"m-p{phase}-old-c2", f"p{phase}-c2", "old-c2", 40_000, "regression")
          for phase in (5000,500)),
        *(Case(f"m-p{phase}-{mode}", f"p{phase}-c2", mode, 40_000, "matched")
          for phase in (5000,500,100) for mode in ("c2","c3p8","c3ref")),
    ]

'''
source=old[:a]+newplan+old[b:]
source=source.replace('return REFERENCE / "runs" / case.reference / "attempt-01"',
                      'return REFERENCE / "runs" / case.reference / ("attempt-02" if case.kind=="calibration" else "attempt-01")')
source=source.replace('str(BATCH / "system_probe.py"), *old[3:]]',
'''str(BATCH / ("system_matched.py" if case.kind=="matched" else "system_probe.py")), *old[3:]]
    if case.kind=="matched":
        index=updated.index("--feedback-baseline")
        del updated[index:index+2]
        updated.extend(("--matched-calibration", str(BATCH/"target_calibration.json"), "--matched-mode", case.mode))''')
source=source.replace('"--gem5-source": str(ROOT / "gem5"),',
                      '"--gem5-source": str(Path(BINARY_FILE.read_text().strip()).parents[2]),')
source=source.replace('updated.extend(("--probe-mode", case.mode, "--probe-first-us", str(case.onset_us)))',
                      'updated.extend(("--probe-mode", "regression"))')
source=source.replace('    local.mkdir(parents=True)', '    local.mkdir(parents=True)')
source=source.replace('shutil.copyfile(BATCH / "system_probe.py", public / "system_used.py")',
                      'shutil.copyfile(argv[2], public / "system_used.py")')
source=source.replace('choices=("quick", "smoke", "regression", "pulse", "case")',
                      'choices=("pre", "matched", "case")')
a=source.index('    groups = ')
b=source.index('    cases = ', a)
source=source[:a]+'''    groups = {"pre": lambda c: c.kind in ("calibration","regression"),
              "matched": lambda c: c.kind=="matched",
              "case": lambda c: c.name==args.case}
'''+source[b:]
(BATCH/"run_probe.py").write_text(source,newline="\n")
orig=(A/"system_probe.py").read_text()
source=orig

def change(anchor,replacement):
    global source
    if source.count(anchor)!=1:
        raise ValueError(anchor)
    source=source.replace(anchor,replacement)

change("from probe_driver import MODES, ProbeDriver",
       "from probe_driver import MODES, ProbeDriver\nfrom matched_control import MatchedController")
change("    args = parser.parse_args()\n",'''
    parser.add_argument("--matched-calibration", type=Path, required=True)
    parser.add_argument("--matched-mode", choices=("c2","c3p8","c3ref"), required=True)
    args = parser.parse_args()
    if (args.feedback_baseline or args.replay_budget or args.budget_track or
        args.feedback_up_confirm != 2 or args.budget_period != 24 or
        args.feedback_max_period != 68 or args.mode != "performance" or
        args.probe_mode != "regression" or args.dynamic_phase_us not in (5000,500,100) or
        args.roi_slices!=400 or args.roi_ticks!=40_000_000_000):
        parser.error("Invalid experiment settings for live matched target control")
'''.lstrip('\n'))
change("    feedback = []\n",'''
    feedback = []
    controller = MatchedController(args.matched_mode, args.matched_calibration,
                                   cpus, budget, args.budget_period, args.feedback_max_period)
'''.lstrip('\n'))
change("            if index + 1 < args.roi_slices or args.feedback_baseline:\n",
       "            if index + 1 <= args.roi_slices:\n")
change('                period = next_period\n        cause = "simulate() limit reached"',
       '''                period = next_period
            feedback.append(controller.sample(end, index + 1 < args.roi_slices))
        cause = "simulate() limit reached"''')
change('    (out / "run.json").write_text',
       '''    info.update(feedback_signal="matched_target", matched_mode=controller.mode,
                feedback_up_confirm=2, feedback_max_period=68,
                severe_threshold=controller.threshold, matched_calibration=controller.calibration,
                calibration_wait_ps=controller.baselines)
    (out / "run.json").write_text''')
# The matched configuration never accepts a native feedback path.
a=source.index("    if args.feedback_baseline:\n        from check_run")
b=source.index("\n    if args.shared_pipeline:",a)
source=source[:a]+source[b:]
a=source.index("            if args.feedback_baseline:\n                stats = ")
b=source.index("            feedback.append(controller.sample",a)
source=source[:a]+source[b:]
source=source.replace("            if index + 1 <= args.roi_slices:\n                m5.stats.dump()","            m5.stats.dump()")
source=source.replace("dma_launch_tick=dma_launch_tick, calibration_wait_ps=baseline_wait if args.feedback_baseline else None)",
                      "dma_launch_tick=dma_launch_tick)")
(BATCH/"system_matched.py").write_text(source,newline="\n")
(BATCH/"controller.patch").write_text("".join(difflib.unified_diff(
    orig.splitlines(keepends=True), source.splitlines(keepends=True),
    "a/system_probe.py","b/system_matched.py")),newline="\n")
