"""Plot measured cores and completed traffic from one SoC suite."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def records(path):
    if path.is_file():
        with path.open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    return []


def plot(batch):
    cases = [child for child in sorted(batch.iterdir()) if (child / "summary.csv").is_file()]
    cases = [child for child in cases if not child.name.startswith("base") and not child.name.endswith("-base")]
    if not cases:
        raise ValueError("No measured cases to plot")
    has_media = any((case / "streams.csv").is_file() for case in cases)
    fig, axes = plt.subplots(1, 3, figsize=(max(12, len(cases) * 1.1), 4.8), layout="constrained")
    npu_labels = set()
    for i, case in enumerate(cases):
        for row in records(case / "cpu.csv"):
            if row["normalized_ipc"]:
                chase = row["program"] == "pointer_chase"
                axes[0].scatter(i + (-.13 if chase else .13), 100 * float(row["normalized_ipc"]),
                                color="#155c87" if chase else "#d57935", alpha=.8, s=21)
        totals = records(case / "summary.csv")[0]
        tiles = records(case / "npu.csv")
        bottom = 0
        for n, tile in enumerate(tiles):
            count = float(tile["tiles_per_second"]) / 1e3
            label = f"NPU {n}"
            axes[1].bar(i, count, bottom=bottom, color=f"C{n % 10}", label=None if label in npu_labels else label)
            npu_labels.add(label)
            bottom += count
        if has_media:
            overflow, underflow = int(totals["overflow"]), int(totals["underflow"])
            axes[2].bar(i, overflow, color="#bf6f42", label="Source overflow" if i == 0 else None)
            axes[2].bar(i, underflow, bottom=overflow, color="#6e5396", label="Display underflow" if i == 0 else None)
        else:
            read = float(totals["dram_read_MBps"])
            write = float(totals["dram_write_MBps"])
            axes[2].bar(i, read, color="#568382", label="Read" if i == 0 else None)
            axes[2].bar(i, write, bottom=read, color="#997655", label="Write" if i == 0 else None)
    axes[0].axhline(90, linestyle="--", color="#414141", linewidth=1)
    axes[0].scatter([], [], color="#155c87", label="Pointer chase")
    axes[0].scatter([], [], color="#d57935", label="Streaming")
    axes[0].legend(loc="best", fontsize=8)
    if npu_labels:
        axes[1].legend(loc="best", fontsize=8)
    axes[2].legend(loc="best", fontsize=8)
    labels = [child.name for child in cases]
    third_label = "Missed line events in ROI" if has_media else "Actual DRAM burst bandwidth (MB/s)"
    for ax, title in zip(axes, ("IPC (% of matched CPU-only)", "NPU throughput (thousand tiles/s)", third_label)):
        ax.set_xticks(range(len(cases)), labels, rotation=35, ha="right", fontsize=8)
        ax.set_ylabel(title)
        ax.grid(axis="y", alpha=.25)
        ax.set_axisbelow(True)
        ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle("Shared memory interference and DMA scheduling", weight="bold")
    fig.savefig(batch / "summary.png", dpi=160)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("batch", type=Path)
    plot(p.parse_args().batch)
