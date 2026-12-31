"""Reproduce arithmetic from the media-boundary gem5 configuration.

This is a capacity check, not a simulator. All internal time units are ns.
The two DMA streams each need one complete 1920 x RGB888 line at a time.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RATES = (30, 60, 75, 90, 105, 120)
PERIODS = (24, 32, 36, 40, 44, 48, 52, 56, 60)
PIXELS = 1920
HEIGHT = 1080
PIXEL_BYTES = 3
BURST_BYTES = 64
FRAGMENTS = ceil(PIXELS * PIXEL_BYTES / BURST_BYTES)
SERVICE_NS = 4000
PREFILL_NS = 50000
CLOCK_NS = 1
AGE_SLOTS = 32
NPUS = 2


@dataclass(frozen=True)
class Timing:
    fps: int
    period: int
    prefill_ns: int = PREFILL_NS

    @property
    def line_ns(self):
        return Fraction(10**9, self.fps * HEIGHT)

    @property
    def gap_ns(self):
        """Signed display phase relative to the nearest nominal ISP line tick."""
        return self.prefill_ns - round(self.prefill_ns / self.line_ns) * self.line_ns

    @property
    def slot_ns(self):
        return self.period * CLOCK_NS

    @property
    def mean_load(self):
        """Required share of all slots to sustain two streams at constant period."""
        return 2 * FRAGMENTS * self.slot_ns / self.line_ns

    @property
    def window_ns(self):
        """From one early stream's nominal zero-slack point to the later tick."""
        return SERVICE_NS + FRAGMENTS * self.slot_ns + abs(self.gap_ns)

    @property
    def nominal_balance_ns(self):
        """Slot-time accounting with a full slot charged for each new request."""
        return self.window_ns - 2 * FRAGMENTS * self.slot_ns

    @property
    def pressure_balance_ns(self):
        """Sensitivity estimate, not an aging bound or a latency guarantee."""
        slots = ceil(Fraction(2 * FRAGMENTS * AGE_SLOTS, AGE_SLOTS - NPUS))
        return self.window_ns - slots * self.slot_ns

    def row(self):
        return dict(
            fps=self.fps, period_cycles=self.period,
            line_interval_ns=round(float(self.line_ns), 6),
            display_minus_nearest_isp_ns=round(float(self.gap_ns), 6),
            fragments_per_line=FRAGMENTS,
            pair_slot_share=round(float(self.mean_load), 7),
            zero_slack_to_later_tick_ns=round(float(self.window_ns), 6),
            nominal_balance_ns=round(float(self.nominal_balance_ns), 6),
            illustrative_balance_with_npu_2_of_32_ns=round(float(self.pressure_balance_ns), 6),
        )


def check():
    assert FRAGMENTS == 90
    assert Timing(75, 44).gap_ns == Fraction(50000, 81)
    assert Timing(90, 44).gap_ns == Fraction(-350000, 243)
    assert Timing(60, 44).gap_ns == Fraction(100000, 27)
    assert Timing(75, 44).mean_load == Fraction(64152, 100000)
    assert Timing(75, 44).nominal_balance_ns - Timing(75, 44).pressure_balance_ns == 528
    assert Timing(75, 44).pressure_balance_ns > 0 > Timing(75, 48).pressure_balance_ns
    assert Timing(90, 48).pressure_balance_ns > 0
    assert Timing(90, 60).mean_load > 1
    # At the same fps a phase offset can change the overlap without changing load.
    offset = Timing(75, 44, 55556)
    assert offset.mean_load == Timing(75, 44).mean_load
    assert abs(offset.gap_ns) > 6100


def main():
    check()
    cases = [Timing(fps, period).row() for fps in RATES for period in PERIODS]
    with (ROOT / 'data' / 'timing_estimates.csv').open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(cases[0]))
        writer.writeheader()
        writer.writerows(cases)
    print("Calculated %d capacity estimates. These are not gem5 runs." % len(cases))
    for fps in RATES:
        t = Timing(fps, 44)
        print(f"{fps:3d} Hz  gap {float(t.gap_ns)/1000:+.3f} us   "
              f"slot share {float(t.mean_load):.2%}   "
              f"balance {float(t.nominal_balance_ns):.1f} ns   "
              f"with 2/32 {float(t.pressure_balance_ns):.1f} ns")


if __name__ == "__main__":
    main()
