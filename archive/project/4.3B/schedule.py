"""Frozen single-pulse schedule. Time offsets are integer microseconds."""
from dataclasses import dataclass

G = 10
HOLD = G + 100
ROI = 10_000
WINDOWS = (20, 50, 100)
ONSETS = {
    "D": (500, 1500, 2500, 3500, 4500, 4950, 5000, 5500, 6500, 7500, 8500, 9500),
    "V": (200, 400, 600, 900, 1250, 1500, 2750, 3450, 4200, 5600, 7100, 8350),
}

@dataclass(frozen=True)
class Case:
    name: str
    input: str
    kind: str
    onset_us: int = 0
    window_us: int = ROI

    @property
    def mode(self):
        return {"U": "cpu-only", "A": "none", "B": "dual-pause"}[self.kind]

    @property
    def reference(self):
        if self.input == "D":
            return "p5000-cpu-only" if self.kind == "U" else "p5000-fixed24"
        return "v-b-A-h90-cpu-only" if self.kind == "U" else "v-b-A-h90-fixed24"


def plan():
    return [
        *(Case(f"{i}-{kind}", i, kind) for i in ONSETS for kind in ("U", "A")),
        *(Case(f"{i}-B-t{t:04d}", i, "B", t) for i, onsets in ONSETS.items() for t in onsets),
    ]


def sample_offsets(input_name):
    """Shared A/B/U clock. Full bank snapshots at all decision landmarks."""
    hard = set(range(0, ROI + 1, 100))
    fine = set()
    for t in ONSETS[input_name]:
        hard.update((t - 100, t, t + G, t + HOLD, t + G + 200))
        for w in WINDOWS:
            fine.update((t - w, t + G + w))
        fine.update(t + d for d in range(1, G))
    return hard, fine - hard
