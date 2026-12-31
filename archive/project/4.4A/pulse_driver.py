"""4.3A read-only counters and gate, driven by one frozen pulse per B."""
from probe_reference import ProbeDriver, US
from schedule import ARM, ONSETS, HOLD, ROI, sample_offsets

# The frozen issue event is CPU_Tick_Pri+1. This priority runs before
# commits, raster deadlines, DRAM and gate slots with the same tick.
BOUNDARY_PRIORITY = -100


class PulseDriver(ProbeDriver):
    def __init__(self, simulator, simulate_for, system, cpus, npus, streams, budget, args, out):
        args.probe_mode = "regression"
        super().__init__(simulator, simulate_for, system, cpus, npus, streams, budget, args, out)
        assert args.roi_ticks == ROI * US
        hard, fine = sample_offsets(args.pulse_input)
        self.hard = {self.start + t * US for t in hard}
        self.boundaries = sorted((self.hard | {self.start + t * US for t in fine}) - {self.start})
        self.early_file = (out / "probe_halfopen.jsonl").open("w", buffering=16 * 1024)
        self.callbacks = []
        if args.pulse_onset_us is not None:
            assert args.pulse_onset_us in ONSETS[args.pulse_input]
            onset = self.start + args.pulse_onset_us * US
            self.mask, self.borrow = ARM[args.pulse_arm]
            self.edges = {onset: (self.mask, self.borrow, "pause"), onset + HOLD * US: (0, False, "resume")}

    def schedule_halfopen(self):
        from m5 import event

        def at_boundary(tick):
            self.capture(tick, hard=tick in self.hard, early_output=self.early_file)

        for tick in self.boundaries:
            cb = event.create(lambda t=tick: at_boundary(t), priority=BOUNDARY_PRIORITY)
            event.mainq.schedule(cb, tick)
            self.callbacks.append(cb)

    def advance(self, ticks, marker):
        end = self.m5.curTick() + ticks
        self.simulate_for(ticks, marker)
        assert self.m5.curTick() == end
        self.capture(end, hard=True, apply_edges=False)
        return end

    def close(self):
        self.early_file.close()
        return super().close()
