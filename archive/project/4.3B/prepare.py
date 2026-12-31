"""Derive the configurations and launcher from frozen, audited parents."""
from difflib import unified_diff
from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parent
blind = root / "4.2V" / "system_blind.py"

def replace_at(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new)

old = blind.read_text()
s = replace_at(old, "from pathlib import Path\n", "from pathlib import Path\nfrom pulse_driver import PulseDriver\n")
point = "    args = parser.parse_args()\n"
s = replace_at(s, point, '''    parser.add_argument("--pulse-input", choices=("D", "V"), required=True)
    parser.add_argument("--pulse-onset-us", type=int)
''' + point + '''    if (args.dynamic_epoch_ns != 25000000 or args.roi_ticks != 10_000_000_000
            or args.roi_slices != 100 or args.warmup_ticks != 50_000_000
            or args.cpu_count != 4 or args.npu_count != 2 or args.streams != "isp,display"
            or args.dma_policy != "rt" or args.memory_channels != 1
            or args.budget_period != 24 or args.feedback_baseline or args.replay_budget
            or args.budget_track or (args.mode == "cpu-only" and args.pulse_onset_us is not None)):
        parser.error("4.3B requires the frozen 10 ms fixed-24 RT system")
    load_shape = (args.dynamic_phase_us, args.blind_first_cpu3_us, args.stream_fps)
    if load_shape != {"D": (5000, None, 75), "V": (500, 300, 90)}[args.pulse_input]:
        parser.error("input does not match the preregistered load")
''')
point = "    m5.instantiate()\n"
s = replace_at(s, point, point + "    probe = PulseDriver(m5, simulate_for, system, cpus, npus, streams, budget, args, out)\n")
point = "    stream_start = [stream.snapshot() for stream in streams]\n"
s = replace_at(s, point, point + "    assert probe.start == start\n    probe.capture(start, hard=True)\n    probe.schedule_halfopen()\n")
point = "            end = simulate_for(args.roi_ticks // args.roi_slices, record_phase)\n"
s = replace_at(s, point, "            end = probe.advance(args.roi_ticks // args.roi_slices, record_phase)\n")
point = '    (out / "run.json").write_text(json.dumps(info, indent=2) + "\\n")\n'
s = replace_at(s, point, '    info.update(pulse_input=args.pulse_input, pulse_onset_us=args.pulse_onset_us, probe_rows=probe.close())\n' + point)
(here / "system_pulse.py").write_text(s, newline="\n")
(here / "configuration.patch").write_text("".join(unified_diff(old.splitlines(True),s.splitlines(True),
    "a/system_blind.py","b/system_pulse.py")),newline="\n")

runner = root / "4.3A" / "run_probe.py"
raw = runner.read_text()
s = raw.replace("from dataclasses import dataclass\n","").replace("import shlex\n","import shlex\nfrom schedule import plan\n")
s = s[:s.index("FROZEN_BINARY")] + s[s.index("def now():"):]
s = replace_at(s, '''    return REFERENCE / "runs" / case.reference / "attempt-01"
''', '''    ref = REFERENCE if case.input == "D" else BATCH.parent / "4.2V"
    return ref / "runs" / case.reference / "attempt-01"
''')
s = s.replace("system_probe.py", "system_pulse.py")
s = s.replace('str(ROOT / "gem5")','str(Path(BINARY_FILE.read_text().strip()).parents[2])')
s = replace_at(s, '''    updated.extend(("--probe-mode", case.mode, "--probe-first-us", str(case.onset_us)))
''','''    updated.extend(("--pulse-input", case.input))
    if case.kind == "B":
        updated.extend(("--pulse-onset-us", str(case.onset_us)))
''')
s = s.replace('"probe_mode": case.mode', '"input": case.input, "onset_us": case.onset_us')
s = s[:s.index("def main():")] + '''def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=("controls", "pulse", "all", "case"))
    parser.add_argument("--case")
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--retry", action="store_true")
    args = parser.parse_args()
    assert 1 <= args.jobs <= 9
    cases = [c for c in plan() if args.group == "all" or
             (args.group == "controls" and c.kind != "B") or
             (args.group == "pulse" and c.kind == "B") or
             (args.group == "case" and c.name == args.case)]
    assert cases
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        outcomes = list(pool.map(lambda c: run(c, args.retry), cases))
    return int(any(outcomes))


if __name__ == "__main__":
    raise SystemExit(main())
'''
(here / "runner_support.py").write_text(s, newline="\n")
p=here / "native_support.py"
p.write_text(p.read_text().replace("from run_probe import", "from runner_support import"), newline="\n")
