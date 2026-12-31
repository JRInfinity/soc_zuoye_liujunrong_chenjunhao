"""Connect cumulative counters to Multi12. All timestamps are relative to ROI start."""
from dataclasses import dataclass

from .activity_control_e import Observer
from .bank_control import NAMES
from .slots import mask_at

WINDOW_US = 100
STARTUP_US = 500
PERIOD_CYCLES = 40
BANKS = 16


@dataclass(frozen=True)
class Snapshot:
    """Cumulative scheduled bursts and CPU counters, sampled after boundary events.

    banks: four CPU read vectors followed by two NPU read+write vectors.
    cpu: four tuples of (committed instructions, cycles, L1D read targets,
    summed L1D target wait in ps).  A zero count is an observation.
    """
    us: int
    banks: tuple
    cpu: tuple

    def __post_init__(self):
        if type(self.us) is not int or self.us < 0:
            raise ValueError("expected a nonnegative integer timestamp")
        for table, rows, cols in ((self.banks, 6, BANKS), (self.cpu, 4, 4)):
            if len(table) != rows or any(len(v) != cols for v in table):
                raise ValueError("unexpected counter dimensions")
            if any(type(x) is not int or x < 0 for row in table for x in row):
                raise ValueError("invalid cumulative counter")

    def burst_rows(self):
        # NPU reads and writes were already summed, so emit one row per bin.
        return [(src, 0, b // 8, b % 8, value)
                for src, row in enumerate(self.banks)
                for b, value in enumerate(row) if value]


class Controller:
    """The mask selected at t applies after t, up to and including the next edge."""
    def __init__(self):
        self.observer = Observer("multi12", PERIOD_CYCLES, ())
        self.last = None
        self.closed = False

    @property
    def width(self):
        return self.observer.width

    def sample(self, point, *, final=False):
        expected = 0 if self.last is None else self.last.us + WINDOW_US
        if self.closed or point.us != expected:
            raise ValueError(f"out-of-order or extra snapshot at {point.us} us")
        if self.last is not None:
            for old, new in zip(self.last.banks + self.last.cpu, point.banks + point.cpu):
                if any(x > y for x, y in zip(old, new)):
                    raise ValueError("counter reset during ROI")
        result = self.observer.sample(point.us, point.burst_rows(), NAMES,
                                      point.cpu, not final)
        self.last = point
        self.closed = final
        return result

    def mask(self, us):
        if (self.closed or self.last is None or
                not self.last.us <= us < self.last.us + WINDOW_US):
            raise ValueError("sample the current window before applying the mask")
        return mask_at(self.width, us)


def grant(candidate, mask):
    """Decision on the original arbiter winner. None = unused opportunity."""
    if candidate not in (None, "npu0", "npu1", "isp", "display"):
        raise ValueError("unknown requester")
    if mask not in (0, 1, 2):
        raise ValueError("only one NPU may be paused")
    bit = {"npu0": 1, "npu1": 2}.get(candidate, 0)
    return None if bit & mask else candidate
