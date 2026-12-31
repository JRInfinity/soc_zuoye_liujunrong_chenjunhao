"""Post-event dynamic gate widths; existing DMA events are never rescheduled.

Only 5.7E activity modes use this driver.  The compatibility logs retain the
DirectionDriver field order.  ``activity_edges.jsonl`` is the separate width
ledger; width is an integer number of microseconds within a global 20-us cell.
"""
import json
from probe_reference import ProbeDriver, US
from activity_control_e import Observer


MODES = ("multi12",)
WIDTHS = (0, 4, 12, 16, 20)


def emit(f, x):
    f.write(json.dumps(x, separators=(",", ":")) + "\n")


def mask_at(width, t):
    """Mask following the event-after boundary, using global cell parity."""
    assert width in WIDTHS and t >= 0
    return 1 << ((t // 20) % 2) if t % 20 < width else 0


def cut_times(start, finish):
    """Same observation schedule for every new mode and every chosen width."""
    assert start % 100 == finish % 100 == 0 and finish == start + 100
    return [x for t in range(start, finish, 20)
            for x in (t + 4, t + 8, t + 12, t + 16, t + 20)]


class ActivityDriver(ProbeDriver):
    def __init__(self, simulator, simulate_for, system, cpus, npus, streams,
                 budget, args, out):
        args.probe_mode = "regression"
        super().__init__(simulator, simulate_for, system, cpus, npus, streams,
                         budget, args, out)
        self.operation = args.direction_mode
        assert self.operation in MODES
        self.controller = Observer(self.operation, args.budget_period,
                                   args.pm_windows)
        self.window = args.roi_ticks // US
        assert args.block_us == 4 and not args.feedback_baseline
        assert not args.budget_track and not args.replay_budget
        assert args.budget_period == 40 and self.controller.period == 40
        assert self.controller.width == 0 and not self.controller.on
        self.files = [(out / (n + ".jsonl")).open("w") for n in (
            "edges", "switch_control", "bank_decisions", "first_block",
            "openings", "first_release", "activity_edges", "release_witness")]
        (self.edge_log, self.decision, self.signals, self.trace, self.openings,
         self.release, self.width_log, self.release_witness) = self.files
        self.width_witness=(out / "width_witness.jsonl").open("w")
        self.change=None
        self.pending_release = None
        self.pending_release_width = 0
        assert self.sources[6] == "cpu0.data"

    def capture(self, tick, marker=None, hard=False):
        t, r = divmod(tick - self.start, US)
        assert r == 0 and self.m5.curTick() == tick
        gate = list(self.budget.probeGateSnapshot())
        assert not gate[2] and gate[5] == self.controller.period
        before_width = self.controller.width
        before_on = self.controller.on
        if hard:
            bank = self.ctrl.probeBankSnapshot()
            cpu = [[int(inst.value), int(cycles.value),
                    *c.dcache.readTargetSnapshot()]
                   for c, (inst, cycles) in
                   zip(self.cpus, self.cpu_stats, strict=True)]
            result = self.controller.sample(t, bank, self.sources, cpu,
                                            t < self.window)
            if result is not None:
                emit(self.signals, result)
                if result["prev_gate"] and not result["on"]:
                    self.pending_release = t
                    self.pending_release_width = before_width
                if result["on"]:
                    self.pending_release = None
                    self.pending_release_width = 0
            self.first = False
            self.change=(t,before_width,self.controller.width) if t<self.window and before_width!=self.controller.width else None
        width = self.controller.width
        assert width in WIDTHS
        assert bool(self.controller.on) == bool(width)
        # Decisions at 500us can affect only the following event.  The full
        # initial five (0,100] ... (400,500] windows remain unmasked.
        assert t >= 500 or width == 0
        mask = mask_at(width, t) if t < self.window else gate[1]
        p = self.controller.period
        assert p == 40
        post = gate
        if (mask, p) != (gate[1], gate[5]):
            if gate[5] != p:
                self.budget.setPeriodCycles(p)
            if gate[1] != mask:
                self.budget.setProbeGate(mask, False)
            post = list(self.budget.probeGateSnapshot())
            check = gate.copy()
            check[1] = mask
            check[5] = p
            # The tick, next slot, turn and all cumulative counts must survive
            # the setter unaltered.  No cancel/reschedule operation is used.
            assert post == check
            emit(self.decision, [t, gate, post])
        self.last_gate = post
        emit(self.edge_log, [t, gate, mask, None, None, p])
        emit(self.width_log, dict(
            t=t, hard=int(hard), before_width=before_width, width=width,
            before_on=int(before_on), on=int(self.controller.on),
            mask_before=gate[1], mask_after=mask,
            next_slot=gate[4], period=p,
            effective_width_us=width,
            width_changed=int(before_width != width),
            mask_changed=int(gate[1] != mask)))
        if hard:
            raw = dict(
                tick=tick, edge="", gate=gate, after=[mask, 0],
                after_period=p, cpu=cpu,
                npu=[n.probeDmaSnapshot() for n in self.npus],
                stream=[s.snapshot() for s in self.streams],
                memory=self.ctrl.probeMemorySnapshot(), banks=bank,
                evict=self.ctrl.probeEvictions(),
                request_state=[n.requestStateSnapshot() for n in self.npus],
                activity_before_width=before_width, activity_width=width,
                effective_width_us=width)
            assert gate[0] == raw["memory"][0] == tick
            emit(self.file, raw)
            self.rows += 1

    def advance(self, ticks, marker):
        start = (self.m5.curTick() - self.start) // US
        assert ticks == 100 * US
        finish = start + 100
        snap = []
        for t in cut_times(start, finish):
            end = self.start + t * US
            prev = self.last_gate
            # Observe all slots in a cell that would have been masked by the
            # previous nonzero width, until a formerly blocked NPU is granted.
            observe_off = (self.pending_release is not None
                           and ((t-1) % 20 + 1) <= self.pending_release_width)
            observe_change=False
            if self.change:
                _,old,new=self.change
                observe_change=min(old,new)<(t-1)%20+1<=max(old,new)
            while prev[4] and prev[4] <= end and (
                    len(snap) < 4 or (prev[1] and not self.first) or observe_off or observe_change):
                slot = prev[4]
                assert slot > self.m5.curTick()
                assert self.simulate_for(slot - self.m5.curTick(), marker) == slot
                after = list(self.budget.probeGateSnapshot())
                assert (after[0] == slot and after[6] == prev[6] + 1
                        and after[4] == slot + prev[5] * 1000)
                if len(snap) < 4:
                    snap.append(after)
                if after[9] > prev[9] and not self.first:
                    self.first = True
                    emit(self.trace, [start, prev, after])
                if observe_off:
                    who = ((t-1) // 20) % 2
                    if after[18 + who] > prev[18 + who]:
                        emit(self.release, [self.pending_release, prev, after])
                        emit(self.release_witness, dict(
                            decision_t=self.pending_release,
                            old_width_us=self.pending_release_width,
                            slot=slot, npu=who,
                            local_prior_mask=1 << who,
                            note="observed candidate in prior-width interval; not a parallel counterfactual"))
                        observe_off = False
                        self.pending_release = None
                        self.pending_release_width = 0
                if observe_change:
                    who=((t-1)//20)%2
                    if after[10+who]>prev[10+who]:
                        assert after[(14 if new>old else 18)+who]==prev[(14 if new>old else 18)+who]+1
                        emit(self.width_witness,[*self.change,prev,after])
                        observe_change=False
                        self.change=None
                prev = after
            if end > self.m5.curTick():
                assert self.simulate_for(end - self.m5.curTick(), marker) == end
            self.capture(end, hard=t == finish)
        emit(self.openings, [start // 100 + 1, snap])
        return end

    def close(self):
        self.width_witness.close()
        for f in self.files:
            f.close()
        return super().close()
