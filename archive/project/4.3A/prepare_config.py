from pathlib import Path

batch = Path(__file__).resolve().parent
original = batch.parent / "4.1/system_dynamic.py"
source = original.read_text()

def insert(anchor, addition):
    global source
    assert source.count(anchor) == 1, anchor
    source = source.replace(anchor, anchor + addition)

insert("from pathlib import Path\n", "\nfrom probe_driver import MODES, ProbeDriver\n")
insert('    parser.add_argument("--dynamic-epoch-ns", type=int, default=25000000)\n', '''
    parser.add_argument("--probe-mode", choices=MODES)
    parser.add_argument("--probe-first-us", type=int, default=500)
    parser.add_argument("--probe-stride-us", type=int, default=1000)
    parser.add_argument("--probe-duration-us", type=int, default=200)
''')
insert("    args = parser.parse_args()\n", '''
    if args.probe_mode and (args.dynamic_epoch_ns != 25000000 or
                           args.cpu_count != 4 or args.npu_count != 2 or
                           args.streams != "isp,display" or args.dma_policy != "rt" or
                           args.memory_channels != 1 or not args.dynamic_phase_us or
                           args.warmup_ticks != 50000000 or
                           args.roi_ticks % args.roi_slices or
                           args.roi_ticks // args.roi_slices != 100000000 or
                           args.probe_stride_us <= args.probe_duration_us or
                           args.probe_first_us <= 0 or args.probe_duration_us < 20 or
                           (args.probe_mode != "regression" and args.feedback_baseline)):
        parser.error("Probe driver requires the validated four-core fixed RT experiment")
''')
insert("    m5.instantiate()\n", '''
    probe = ProbeDriver(m5, simulate_for, system, cpus, npus, streams, budget,
                        args, out) if args.probe_mode else None
''')
insert("    stream_start = [stream.snapshot() for stream in streams]\n", '''
    if probe:
        assert start == probe.start
        probe.capture(start, hard=True)
''')
anchor = "            end = simulate_for(args.roi_ticks // args.roi_slices, record_phase)\n"
assert source.count(anchor) == 1
source = source.replace(anchor, '''
            ticks = args.roi_ticks // args.roi_slices
            end = (probe.advance(ticks, record_phase) if probe
                   else simulate_for(ticks, record_phase))
'''.lstrip('\n'))
insert('            "clock_period_ticks": 1000, "ticks_per_second": 10**12}\n', '''
    if probe:
        info.update(probe_mode=args.probe_mode, probe_rows=probe.close())
''')
new = batch / "system_probe.py"
new.write_text(source, newline="\n")
import difflib
patch = difflib.unified_diff(original.read_text().splitlines(keepends=True),
                             source.splitlines(keepends=True),
                             "a/system_dynamic.py", "b/system_probe.py")
(batch / "configuration.patch").write_text("".join(patch), newline="\n")
