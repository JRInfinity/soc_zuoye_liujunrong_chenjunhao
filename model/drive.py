"""Glue for a simulator that can advance to a boundary and read cumulative counters."""
from .runner import Controller, WINDOW_US
from .slots import cut_times


def drive(advance_to, snapshot, budget, duration_us=40_000):
    """Start at ROI time 0. advance_to(t) finishes events at t before returning.

    Times passed to callbacks are absolute microseconds relative to ROI start.
    snapshot(t) must return a runner.Snapshot. budget is the NpuDmaBudget object.
    No m5 import is needed when using a stand-in for the event loop in tests.
    """
    if type(duration_us) is not int or not 0 < duration_us <= 40_000 or duration_us % WINDOW_US:
        raise ValueError("duration must be 1..400 whole control windows")
    ctl = Controller()
    actions = []
    for t in range(0, duration_us, WINDOW_US):
        decision = ctl.sample(snapshot(t))
        if decision is not None:
            actions.append(decision)
        for end in cut_times(t, t + WINDOW_US):
            budget.setProbeGate(ctl.mask(end - 4), False)
            advance_to(end)
    ctl.sample(snapshot(duration_us), final=True)
    budget.setProbeGate(0, False)
    return actions
