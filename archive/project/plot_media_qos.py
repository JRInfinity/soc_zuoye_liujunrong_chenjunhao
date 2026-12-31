"""Plot real feedback budgets and replay misses in 100-microsecond intervals."""

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def plot(folder):
    with (folder / "intervals.csv").open(encoding="utf-8", newline="") as file:
        grouped = defaultdict(list)
        for row in csv.DictReader(file):
            grouped[row["case"]].append(row)
    fig, (top, isp, display) = plt.subplots(3, 1, figsize=(10.8, 7.2), layout="constrained")
    for key, label, color in (
        ("feedback17-fast-rr", "RR", "#246891"),
        ("feedback17-fast-4us", "Slack 4 μs", "#a65027"),
        ("fair-fast-fair-feedback", "Slack + NPU RR", "#39867c"),
    ):
        if key in grouped:
            series = grouped[key]
            top.stairs([int(r["period_cycles"]) for r in series],
                       [0] + [float(r["end_us"]) / 1000 for r in series],
                       baseline=None, label=label, color=color, alpha=.8, lw=1.4)
    top.set(xlabel="Elapsed ROI time (ms)", ylabel="Issue interval (cycles)",
            title="90 Hz, real per-core CPU feedback", xlim=(0, 17), ylim=(20, 58))
    top.legend(ncol=3, loc="upper right", fontsize=8)

    policies = (("phase-fast-original-rr", "RR, original phase", "#246891"),
                ("phase-fast-shifted-rr", "RR, shifted phase", "#7d6d9c"),
                ("phase-fast-shifted-4us", "Slack 4 μs, shifted (zero)", "#a65027"))
    for ax, event, title in ((isp, "isp_lost", "ISP overflow"), (display, "display_lost", "Display underflow")):
        for j, (key, label, color) in enumerate(policies):
            if key not in grouped:
                continue
            totals = [0] * 5
            for r in grouped[key]:
                totals[(int(r["interval"]) - 1) % 5] += int(r[event])
            offsets = [i + (.23 * (j - 1)) for i in range(5)]
            bars = ax.bar(offsets, totals, width=.22, label=label, color=color)
            ax.bar_label(bars, [str(n) if n else "" for n in totals], fontsize=8)
        ax.set_xticks(range(5), ["0–100 / 24", "100–200 / 28", "200–300 / 28", "300–400 / 32", "400–500 / 32"])
        ax.set(xlabel="Time within replay motif (μs) / issue interval (cycles)", ylabel="Missed lines",
               title=f"{title} over 34 × 500 μs")
        ax.set_ylim(top=ax.get_ylim()[1] * 1.1)
    isp.legend(ncol=3, loc="upper left", fontsize=8)
    for ax in (top, isp, display):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=.22)
        ax.set_axisbelow(True)
    fig.savefig(folder / "media_qos.png", dpi=160)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("analysis", type=Path)
    plot(parser.parse_args().analysis)
