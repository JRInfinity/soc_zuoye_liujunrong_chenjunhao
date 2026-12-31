"""Live controller using only the sample's completed L1D target latency and count."""
import json

T = 5.349676061813812


class MatchedController:
    def __init__(self, mode, calibration, cpus, budget, initial_period, max_period):
        self.mode = mode
        self.threshold = {"c2": None, "c3p8": T, "c3ref": 1.30}[mode]
        self.calibration = json.loads(calibration.read_text())["cores"]
        assert len(self.calibration) == len(cpus) == 4
        self.baselines = [row["wait"] / row["targets"] for row in self.calibration]
        assert all(v > 0 for v in self.baselines)
        self.cpus = cpus
        self.budget = budget
        self.period = initial_period
        self.upper = max_period
        self.streak = 0
        self.previous = self.counters()

    def counters(self):
        # The next two native values and cross-boundary subcounters are
        # retained in passive snapshots and never used by the controller.
        return [cpu.dcache.readTargetSnapshot()[:2] for cpu in self.cpus]

    def sample(self, tick, apply):
        current = self.counters()
        delta = [(now[0]-before[0], now[1]-before[1])
                 for before,now in zip(self.previous,current,strict=True)]
        self.previous = current
        assert all(count >= 0 and wait >= 0 and (count or not wait) for count,wait in delta)
        ratios = [wait/count/baseline if count else None
                  for (count,wait),baseline in zip(delta,self.baselines,strict=True)]
        candidates = [(v, -cpu) for cpu,v in enumerate(ratios) if v is not None]
        maximum, neg_cpu = max(candidates) if candidates else (None,None)
        dominant = -neg_cpu if neg_cpu is not None else None
        self.streak = self.streak+1 if maximum is not None and maximum > 1.12 else 0
        fast = self.threshold is not None and maximum is not None and maximum > self.threshold
        direction, decision = 0, "hold"
        if fast:
            direction, decision = 8, "severe"
        elif self.streak >= 2:
            direction, decision = 4, "confirmed"
        elif maximum is None:
            decision = "missing"
        elif maximum < 1.05:
            direction, decision = -4, "recover"
        elif maximum > 1.12:
            decision = "unconfirmed"
        after = max(8,min(self.upper,self.period+direction))
        before = self.budget.probeGateSnapshot()
        assert before[1] == 0 and before[5] == self.period
        if apply:
            self.budget.setPeriodCycles(after)
        updated = self.budget.probeGateSnapshot()
        assert before[:5] == updated[:5] and before[6:] == updated[6:]
        assert updated[5] == (after if apply else self.period)
        reading = dict(tick=tick,period_cycles=self.period,core_wait_ratios=ratios,
                       next_period_cycles=after,targets=[x[0] for x in delta],
                       wait_ticks=[x[1] for x in delta],max_wait=maximum,dominant=dominant,
                       streak=self.streak,fast=fast,decision=decision,requested_step=direction,
                       clipped=after != self.period+direction,
                       applied_delta=after-self.period if apply else 0,applied=apply,
                       first_pending_slot=before[4])
        self.period = after
        return reading
