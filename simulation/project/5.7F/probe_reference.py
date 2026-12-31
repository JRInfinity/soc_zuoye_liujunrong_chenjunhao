"""Read lightweight SimObject snapshots at exact gem5 boundaries."""
import json
from pathlib import Path

US = 1_000_000
MODES = {
    "regression": (0, False),
    "none": (0, False),
    "n0-borrow": (1, True),
    "n1-borrow": (2, True),
    "n0-no-borrow": (1, False),
    "n1-no-borrow": (2, False),
    "both": (3, False),
}

GATE = ("tick", "mask", "borrow", "turn", "next_slot", "period",
        "slots", "grants", "natural_idle", "gate_idle",
        "candidate0", "candidate1", "candidate_isp", "candidate_display",
        "blocked0", "blocked1", "borrowed0", "borrowed1",
        "grant0", "grant1", "grant_isp", "grant_display")
NPU = ("inflight", "retained", "complete_lifetime", "next_compute", "next_fetch",
       "new", "rd_accepted", "wr_accepted", "rd_returned", "wr_returned",
       "rejected", "retries", "last_accept", "last_response", "base")
STREAM = ("raster", "admitted", "delivered", "overflow", "underflow", "accepted_bytes",
          "response_bytes", "discarded", "buffered_bytes", "queued_lines", "ready_lines",
          "inflight_bytes", "retained_bytes", "new", "rejected", "retries", "epoch")
MEMORY_HEADER = ("tick", "read_queue", "write_queue", "response_queue")
MEMORY = ("pending", "column_max", "data_end_max", "ingress", "merged_or_forwarded",
          "rejected", "scheduled", "useful_bytes", "burst_bytes")
BANK = ("requestor", "direction", "rank", "bank", "scheduled", "hit", "no_open",
        "different_open", "entry_to_selection", "entry_to_column", "entry_to_data_end",
        "read_q_depth_sum", "write_q_depth_sum", "useful_bytes")
EVICT = ("opener", "issuer", "rank", "bank", "count")
L1D = ("targets", "target_ticks", "cross_targets", "cross_ticks", "native_misses",
       "native_miss_ticks")


class ProbeDriver:
    def __init__(self, simulator, simulate_for, system, cpus, npus, streams, budget, args, out):
        self.m5 = simulator
        self.simulate_for = simulate_for
        self.mode = args.probe_mode
        self.mask, self.borrow = MODES[self.mode]
        self.start = args.dynamic_epoch_ns * 1000
        self.stop = self.start + args.roi_ticks
        self.step = args.roi_ticks // args.roi_slices
        self.cpus = cpus
        self.npus = npus
        self.streams = streams
        self.budget = budget
        self.ctrl = system.mem_ctrl
        self.ctrl.enableProbeAudit()
        self.sources = list(self.ctrl.probeRequestors())
        self.cpu_stats = []
        for index, cpu in enumerate(cpus):
            cpu.dcache.enableReadTargetProbe(f"cpu{index}.data", self.start, self.step)
            obj = cpu.getCCObject()
            stats = tuple(obj.resolveStat(name) for name in ("commitStats0.numInsts", "numCycles"))
            if any(stat is None for stat in stats):
                raise RuntimeError(f"CPU{index} has no native commitment/cycle scalar")
            self.cpu_stats.append(stats)

        self.edges = {}
        self.fine = set()
        if self.mode != "regression":
            for onset in range(args.probe_first_us, args.roi_ticks // US, args.probe_stride_us):
                offset = self.start + onset * US
                recovery = offset + args.probe_duration_us * US
                if recovery > self.stop:
                    continue
                self.edges[offset] = (self.mask, self.borrow, "pause")
                self.edges[recovery] = (0, False, "resume")
                for delay in (*range(21), *range(25, args.probe_duration_us + 1, 5)):
                    self.fine.add(offset + delay * US)
                for delay in (1, 2, 5, 10, 20):
                    if recovery + delay * US <= self.stop:
                        self.fine.add(recovery + delay * US)
        self.cuts = iter(sorted(set(self.edges) | self.fine))
        self.next_cut = next(self.cuts, None)
        self.file = (out / "probe.jsonl").open("w", buffering=16 * 1024)
        self.rows = 0
        (out / "probe_schema.json").write_text(json.dumps({
            "requestors": self.sources, "gate": GATE, "npu": NPU, "stream": STREAM,
            "memory_header": MEMORY_HEADER, "memory": MEMORY, "bank": BANK,
            "evictions": EVICT, "l1d": L1D, "mode": self.mode,
            "unit": "ps", "interval": "(begin,end]", "startup_tick": self.start,
            "onsets_us": [(t-self.start)//US for t, (_, _, edge) in self.edges.items() if edge == "pause"],
        }, indent=2) + "\n")

    def capture(self, tick, marker=None, hard=False, early_output=None, apply_edges=True):
        gate = self.budget.probeGateSnapshot()
        edge = self.edges.get(tick) if apply_edges else None
        if edge:
            mask, borrow, label = edge
            if self.mask:
                self.budget.setProbeGate(mask, borrow)
            post = self.budget.probeGateSnapshot()
            assert gate[:1] == post[:1] and gate[3:] == post[3:], (gate, post)
            assert post[1:3] == [mask, int(borrow)], (post, edge)
        else:
            label, post = "", gate
        data = {
            "tick": tick, "edge": label, "gate": gate, "after": post[1:3],
            "cpu": [[int(inst.value), int(cycle.value), *cpu.dcache.readTargetSnapshot()]
                    for cpu, (inst, cycle) in zip(self.cpus, self.cpu_stats)],
            "npu": [npu.probeDmaSnapshot() for npu in self.npus],
            "stream": [stream.snapshot() for stream in self.streams],
            "memory": self.ctrl.probeMemorySnapshot(),
        }
        assert gate[0] == data["memory"][0] == tick == self.m5.curTick()
        if hard:
            data["banks"] = self.ctrl.probeBankSnapshot()
            data["evict"] = self.ctrl.probeEvictions()
        (self.file if early_output is None else early_output).write(json.dumps(data, separators=(",", ":")) + "\n")
        self.rows += 1

    def advance(self, ticks, marker):
        end = self.m5.curTick() + ticks
        while self.next_cut is not None and self.next_cut < end:
            cut = self.next_cut
            self.simulate_for(cut - self.m5.curTick(), marker)
            self.capture(cut)
            self.next_cut = next(self.cuts, None)
        self.simulate_for(end - self.m5.curTick(), marker)
        self.capture(end, hard=True)
        if self.next_cut == end:
            self.next_cut = next(self.cuts, None)
        return end

    def close(self):
        self.file.close()
        return self.rows
