"""Minimal config delta from the accepted 4.4B model."""
from pathlib import Path
import difflib
from inspect import cleandoc

p=Path(__file__).resolve().parent
old=(p/"system_original.py").read_text()
s=old.replace("from pulse_driver import PulseDriver","from direction_driver import DirectionDriver")
a=s.index('    parser.add_argument("--pulse-input"')
b=s.index('    parser.add_argument("--layout"',a)
s=s[:a]+'''    parser.add_argument("--direction-mode", choices=("one0","one1","alt","both","bank","active","neutral","probe"))
    parser.add_argument("--legacy-clock", choices=("sync",))
'''+s[b:]
a=s.index("    if (args.dynamic_epoch_ns")
b=s.index("    snapshot_ticks",a)
s=s[:a]+'''    if (args.dynamic_epoch_ns != 25000000 or args.roi_ticks not in (200_000_000,3_000_000_000,10_000_000_000,40_000_000_000)
            or args.roi_slices != args.roi_ticks//100_000_000 or args.warmup_ticks != 50_000_000
            or args.cpu_count != 4 or args.npu_count != 2 or args.streams != "isp,display"
            or args.dma_policy != "rt" or args.memory_channels != 1 or args.output_ring_tiles != 64
            or args.reserved_pages != 17 or args.compute_cycles != args.compute_cycles_second
            or args.compute_cycles != 256 or args.budget_period not in (24,28,32,36,40)
            or args.feedback_baseline or args.replay_budget or args.budget_track):
        parser.error("Configuration differs from the registered 4.4C platform")
    if args.legacy_clock:
        assert (args.dynamic_phase_us,args.blind_first_cpu3_us,args.stream_fps)==(5000,None,75)
    else:
        assert (args.dynamic_phase_us,args.blind_first_cpu3_us)==(500,300)
        assert args.stream_fps in (75,90)
    if args.direction_mode:
        assert args.mode=="performance" and args.budget_period==24 and args.roi_ticks % 1_000_000_000==0
'''+s[b:]
s=s.replace("probe = PulseDriver(", "probe = DirectionDriver(").replace("    probe.schedule_halfopen()\n","")
s=s.replace('info.update(pulse_input=args.pulse_input, pulse_onset_us=args.pulse_onset_us,\n                pulse_arm=args.pulse_arm, probe_rows=probe.close())',
            'info.update(online_mode=args.direction_mode, probe_rows=probe.close())')
assert "PulseDriver" not in s and "pulse_input" not in s
(p/"system_direction.py").write_text(s)
(p/"configuration.patch").write_text("".join(difflib.unified_diff(old.splitlines(True),s.splitlines(True),
                                   "a/system_pulse.py","b/system_direction.py")))

