"""An independent finite-state check of the proposed shared-deadline rule.

Use one consistent unit for deadline, period and response tail. This model
considers only eligible media heads with a fixed number of unissued packets.
It cannot certify DRAM latency, feedback dynamics or future arrivals in gem5.
"""
from dataclasses import dataclass
from functools import lru_cache
from itertools import product


@dataclass(frozen=True, order=True)
class Head:
    deadline: int
    source: int
    pending: int


def budget_check(heads, now, period, tail):
    """Return forced media source (or None), then minimum margin if we defer.

    A response exactly at its deadline is treated conservatively as late.
    """
    if period <= 0 or tail < 0:
        raise ValueError("Invalid time parameters")
    group = sorted(h for h in heads if h.pending)
    if not group:
        return None, None
    count = 0
    margin = None
    for head in group:
        if head.pending < 0:
            raise ValueError("Invalid packet count")
        count += head.pending
        defer = head.deadline - now - (count * period + tail)
        margin = defer if margin is None else min(defer, margin)
    return (group[0].source if margin <= 0 else None), margin


def division_form(heads, now, period, tail):
    """Mirror the overflow-avoiding predicate in NpuDmaBudget::guardedMedia."""
    ordered = sorted(h for h in heads if h.pending)
    demand = 0
    for head in ordered:
        demand += head.pending
        left = head.deadline-now
        if left <= 0 or left <= tail or demand > (left-tail-1)//period:
            return ordered[0].source
    return None


@lru_cache(None)
def brute_force(jobs, start, period, tail):
    """Try all next jobs. No EDF hypothesis is used in the search."""
    if not jobs:
        return True
    for i, (n, deadline) in enumerate(jobs):
        if start + tail >= deadline:
            continue
        rest = jobs[:i] + (((n-1,deadline),) if n>1 else ()) + jobs[i+1:]
        if brute_force(rest, start+period, period, tail):
            return True
    return False


def check():
    assert budget_check([], 0, 40, 512) == (None, None)
    assert budget_check([Head(20, 8, 0)], 10, 4, 8) == (None, None)
    assert budget_check([Head(10, 0, 2)], 0, 4, 2) == (0, 0)
    assert budget_check([Head(11, 0, 2)], 0, 4, 2) == (None, 1)
    # A positive local 4-us margin for each head can hide a tight joint prefix.
    demo = [Head(8530, 0, 90), Head(9147, 1, 90)]
    assert min(h.deadline - h.pending*48 - 4000 for h in demo) > 0
    assert budget_check(demo, 0, 48, 512) == (0, -5)
    for now in (0, 18_495_144_000, 2**64-40_000_000):
        for period,tail,count in product((24000,44000,56000,96000), (512000,1024000), (1,2,90,180)):
            for d in (-1,0,1,tail-1,tail,tail+1,tail+count*period-1,tail+count*period,tail+count*period+1):
                if now+d<0:
                    continue
                heads=[Head(now+d, 1, count)]
                assert division_form(heads,now,period,tail)==budget_check(heads,now,period,tail)[0]
    tested = 0
    feasible = 0
    for n0,n1,d0,d1,period,tail in product(range(1,4),range(1,4),range(1,14),range(1,14),range(1,4),range(1,4)):
        heads = [Head(d0,0,n0), Head(d1,1,n1)]
        jobs = ((n0,d0),(n1,d1))
        selected, margin = budget_check(heads, 0, period, tail)
        assert division_form(heads,0,period,tail) == selected
        # Can we give the current slot to another source?
        assert (selected is None) == brute_force(jobs, period, period, tail)
        assert budget_check(list(reversed(heads)), 0, period, tail) == (selected,margin)
        tested += 1
        if brute_force(jobs, 0, period, tail):
            feasible += 1
            if selected is not None:
                first = heads[selected]
                reduced = tuple((h.pending - int(h.source == selected),h.deadline)
                                for h in heads if h.pending > int(h.source == selected))
                assert first.deadline > tail and brute_force(reduced,period,period,tail)
    return tested, feasible


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O, which disables assertions")
    tests, feasible = check()
    print(f"Checked {tests} two-head states against exhaustive service orders; {feasible} feasible now.")
    print("Scope: eligible packets, no new arrivals, constant period and bounded tail. No gem5 runs in this count.")
