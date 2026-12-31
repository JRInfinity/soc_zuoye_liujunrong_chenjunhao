from difflib import unified_diff
from pathlib import Path
from plan import BATCH, BLIND

def replace(txt,old,new):
    assert txt.count(old)==1,old
    return txt.replace(old,new)

def main():
    old=(BLIND/"system_blind.py").read_text()
    s=replace(old,"from pathlib import Path\n","from pathlib import Path\nfrom online_driver import OnlineDriver\n")
    p="    args = parser.parse_args()\n"
    s=replace(s,p,'''    parser.add_argument("--online-mode")
    parser.add_argument("--online-calibration", type=Path)
    parser.add_argument("--online-replay", type=Path)
'''+p+'''    if args.online_mode and (args.feedback_baseline or args.replay_budget or args.budget_track
                             or args.mode != "performance" or args.budget_period != 24
                             or args.dma_policy != "rt" or args.roi_ticks != 40_000_000_000):
        parser.error("Online probing requires the frozen 40 ms RT configuration")
''')
    p="    m5.instantiate()\n"
    s=replace(s,p,p+"    probe = OnlineDriver(m5, simulate_for, system, cpus, npus, streams, budget, args, out)\n")
    p="    stream_start = [stream.snapshot() for stream in streams]\n"
    s=replace(s,p,p+"    probe.capture(start, hard=True)\n")
    p="            end = simulate_for(args.roi_ticks // args.roi_slices, record_phase)\n"
    s=replace(s,p,"            end = probe.advance(args.roi_ticks // args.roi_slices, record_phase)\n")
    p='    (out / "run.json").write_text(json.dumps(info, indent=2) + "\\n")\n'
    s=replace(s,p,'    info.update(probe_rows=probe.close(), online_mode=args.online_mode)\n'+p)
    (BATCH/"system_online.py").write_text(s,newline="\n")
    (BATCH/"configuration.patch").write_text("".join(unified_diff(old.splitlines(True),s.splitlines(True),
          "a/system_blind.py","b/system_online.py")),newline="\n")

if __name__=="__main__":
    main()
