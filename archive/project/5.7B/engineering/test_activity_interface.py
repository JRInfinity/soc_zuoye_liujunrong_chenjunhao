"""No gem5: independently check post-event masking and snapshot compatibility.

This is an interface/scheduling test, not evidence of real simulator timing.
It supplies a scripted Observer so the parent controller can be reviewed apart
from the driver.  It never imports or writes any A batch simulation result.
"""
import ast
import csv
import importlib.util
import json
from pathlib import Path
import sys
import types

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
US = 1_000_000
DECISIONS = {500: 4, 600: 8, 700: 12, 800: 0, 900: 12, 1000: 4, 1100: 0}


class ScriptedObserver:
    def __init__(self, mode, base, plan):
        self.mode = mode
        self.period = base
        self.width = self.on = 0
        self.calls = []

    def sample(self, t, bank, sources, cpu, successor):
        self.calls.append((t, successor))
        if t not in DECISIONS or not successor:
            return None
        previous = self.on
        self.width = DECISIONS[t]
        self.on = int(bool(self.width))
        return dict(t=t, prev_gate=previous, on=self.on, period=self.period,
                    width=self.width)


sys.modules["activity_control"] = types.SimpleNamespace(Observer=ScriptedObserver)
spec = importlib.util.spec_from_file_location("driver_test_subject", HERE / "activity_driver.py")
subject = importlib.util.module_from_spec(spec)
spec.loader.exec_module(subject)


class Sim:
    def __init__(self):
        self.tick = 0

    def curTick(self):
        return self.tick


class Stat:
    def __init__(self, sim, scale):
        self.sim, self.scale = sim, scale

    @property
    def value(self):
        return self.sim.tick // self.scale


class Cpu:
    def __init__(self, sim):
        self.sim = sim
        self.dcache = self

    def enableReadTargetProbe(self, *args):
        self.probe_args = args

    def getCCObject(self):
        return self

    def resolveStat(self, name):
        return Stat(self.sim, 1000)

    def readTargetSnapshot(self):
        return [self.sim.tick // 1000, self.sim.tick, 0, 0, 0, 0]


class Npu:
    def probeDmaSnapshot(self):
        return [0] * 15

    def requestStateSnapshot(self):
        return [0] * 8


class Stream:
    def snapshot(self):
        return [0] * 17


class Ctrl:
    def __init__(self, sim):
        self.sim = sim

    def enableProbeAudit(self):
        pass

    def probeRequestors(self):
        return ["npu0", "npu1", "isp", "display", "writebacks", "unknown",
                "cpu0.data", "cpu1.data", "cpu2.data", "cpu3.data"]

    def probeMemorySnapshot(self):
        return [self.sim.tick, 0, 0, 0]

    def probeBankSnapshot(self):
        return []

    def probeEvictions(self):
        return []


class Budget:
    def __init__(self, sim, phase):
        self.sim = sim
        self.g = [0] * 22
        self.g[4] = phase if phase else 40_000
        self.g[5] = 40
        self.events = []
        self.setter_checks = []

    def probeGateSnapshot(self):
        g = self.g.copy()
        g[0] = self.sim.tick
        return g

    def setProbeGate(self, mask, borrow):
        assert mask in (0, 1, 2) and borrow is False
        old = self.probeGateSnapshot()
        self.g[1] = mask
        new = self.probeGateSnapshot()
        assert new[:1] == old[:1] and new[2:] == old[2:]
        self.setter_checks.append((self.sim.tick, old[1], mask, old[4]))

    def setPeriodCycles(self, period):
        assert period == 40

    def simulate_for(self, ticks, marker):
        end = self.sim.tick + ticks
        assert ticks > 0
        while self.g[4] <= end:
            tick = self.g[4]
            self.sim.tick = tick
            who = self.g[6] % 2
            mask = self.g[1]
            cell = (tick - 1) // (20 * US)
            eligible = not (1100 * US < tick <= 1104 * US and who == cell % 2)
            blocked = eligible and bool(mask & (1 << who))
            self.g[6] += 1
            if eligible:
                self.g[10 + who] += 1
            if not eligible:
                self.g[8] += 1
            elif blocked:
                self.g[9] += 1
                self.g[14 + who] += 1
            else:
                self.g[7] += 1
                self.g[18 + who] += 1
            self.g[3] = 1 - who
            self.g[4] = tick + self.g[5] * 1000
            self.events.append((tick, who, mask, int(blocked)))
        self.sim.tick = end
        return end


def expected_mask(tick):
    # Independent strict-left setter semantics: an event on a control boundary
    # belongs to the interval ending there, before the new setter executes.
    previous = [t for t in DECISIONS if t * US < tick]
    width = DECISIONS[max(previous)] if previous else 0
    cell = (tick - 1) // (20 * US)
    within = tick - cell * 20 * US
    return (1 << (cell % 2)) if width and within <= width * US else 0


results = []
for file in (HERE / "activity_driver.py", HERE / "system_activity.py"):
    ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
for width in subject.WIDTHS:
    for t in range(200):
        want = 1 << ((t // 20) % 2) if t % 20 < width else 0
        assert subject.mask_at(width, t) == want
assert subject.cut_times(0, 100) == [4, 8, 12, 20, 24, 28, 32, 40, 44, 48,
                                      52, 60, 64, 68, 72, 80, 84, 88, 92, 100]

tag = sys.argv[1] if len(sys.argv) > 1 else "run02"
assert tag.isalnum()
for phase in (0, 16_000):
    out = HERE / ("interface_test_" + tag + "_phase" + str(phase))
    out.mkdir(exist_ok=False)
    sim = Sim()
    budget = Budget(sim, phase)
    args = types.SimpleNamespace(
        direction_mode="joint40", budget_period=40, pm_windows=None,
        roi_ticks=1200 * US, roi_slices=12, block_us=4,
        feedback_baseline=None, budget_track=None, replay_budget=None,
        dynamic_epoch_ns=0)
    driver = subject.ActivityDriver(
        sim, budget.simulate_for, types.SimpleNamespace(mem_ctrl=Ctrl(sim)),
        [Cpu(sim) for _ in range(4)], [Npu(), Npu()], [Stream(), Stream()],
        budget, args, out)
    driver.capture(0, hard=True)
    for _ in range(12):
        driver.advance(100 * US, None)
    assert driver.close() == 13
    assert driver.controller.calls == [(t, t < 1200) for t in range(0, 1201, 100)]
    mismatches = [r for r in budget.events if r[2] != expected_mask(r[0])]
    assert not mismatches, mismatches[:5]
    assert all(mask == 0 for tick, _, mask, _ in budget.events if tick <= 500 * US)
    assert budget.g[6] == budget.g[7] + budget.g[8] + budget.g[9]
    assert sum(budget.g[14:16]) == budget.g[9]
    assert not budget.g[2] and budget.g[5] == 40
    edge = [json.loads(x) for x in (out / "edges.jsonl").read_text().splitlines()]
    assert len(edge) == 241 and all(len(x) == 6 for x in edge)
    assert [x[0] for x in edge] == [0] + [t for start in range(0, 1200, 100)
                                                         for t in subject.cut_times(start, start + 100)]
    probes = [json.loads(x) for x in (out / "probe.jsonl").read_text().splitlines()]
    required = {"tick", "edge", "gate", "after", "after_period", "cpu", "npu",
                "stream", "memory", "banks", "evict", "request_state"}
    assert all(required <= set(row) for row in probes)
    assert all(len(row["gate"]) == 22 and row["after"][1] == 0 for row in probes)
    switches = [json.loads(x) for x in (out / "switch_control.jsonl").read_text().splitlines()]
    for _, pre, post in switches:
        expected = pre.copy()
        expected[1] = post[1]
        assert post == expected
    first = [json.loads(x) for x in (out / "first_block.jsonl").read_text().splitlines()]
    assert first and all(post[9] > pre[9] for _, pre, post in first)
    witnesses = [json.loads(x) for x in (out / "release_witness.jsonl").read_text().splitlines()]
    for row in witnesses:
        cell = (row["slot"] - 1) // (20 * US)
        assert row["slot"] - cell * 20 * US <= row["old_width_us"] * US
        assert row["npu"] == cell % 2
    late_release = [r for r in witnesses if r["decision_t"] == 1100]
    assert len(late_release) == 1
    assert 1120 * US < late_release[0]["slot"] <= 1124 * US
    results.append((phase, budget.g[6], budget.g[7], budget.g[8], budget.g[9], len(switches),
                    len(first), len(probes), len(mismatches), 1))

with (HERE / "interface_checks.csv").open("w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f, lineterminator="\n")
    writer.writerow(("slot_phase_ps", "slots", "grants", "natural_idle", "forced_idle", "mask_switches",
                     "first_block_receipts", "hard_snapshots", "mask_mismatches", "passed"))
    writer.writerows(results)
print("interface_checks.csv: 2 event-queue stub cases passed; no gem5 executed")
