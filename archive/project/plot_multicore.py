import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


def plot_single(batch):
    with (batch / "metrics.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))

    colors = {"pointer_chase": "#0d6787", "streaming": "#ab461c"}
    fig, (ipc_axis, throughput_axis) = plt.subplots(1, 2, figsize=(10.8, 4.6), layout="constrained")
    for row in rows:
        x = float(row["npu_total_dram_GBps"])
        swapped = row["case"].startswith("swap-")
        marker = "D" if swapped else "o"
        for cpu in ("cpu0", "cpu1"):
            ipc_axis.scatter(x, 100 * float(row[f"{cpu}_normalized_ipc"]), marker=marker,
                             color=colors[row[f"{cpu}_workload"]], s=42, alpha=.88)
        throughput = float(row["npu0_tiles_per_s"]) / 10**6
        throughput_axis.scatter(x, throughput, marker=marker, color="#523989", s=42, alpha=.88)
        if not swapped:
            label = row["case"].replace("cap", "cap ")
            throughput_axis.annotate(label, (x, throughput), xytext=(4, -12),
                                     textcoords="offset points", fontsize=8)

    ipc_axis.axhline(90, color="#6e7582", linewidth=1, linestyle="--")
    ipc_axis.set_title("CPU performance by workload", loc="left", fontweight="bold")
    ipc_axis.set_ylabel("IPC (% of co-running, no-NPU baseline)")
    throughput_axis.set_title("NPU output throughput", loc="left", fontweight="bold")
    throughput_axis.set_ylabel("Completed tiles (millions / s)")
    for axis in (ipc_axis, throughput_axis):
        axis.set_xlabel("NPU read + write issued to DRAM (GB/s)")
        axis.grid(axis="y", color="#e2e6eb", linewidth=.8)
        axis.set_axisbelow(True)
        axis.spines[["top", "right"]].set_visible(False)
        axis.margins(x=.12, y=.15)
    ipc_axis.legend(handles=[Line2D([], [], marker="o", linestyle="none", color=colors["pointer_chase"],
                                      label="Pointer chase"),
                             Line2D([], [], marker="o", linestyle="none", color=colors["streaming"],
                                      label="Streaming"),
                             Line2D([], [], linestyle="--", color="#6e7582", label="90% criterion")],
                    loc="lower left", frameon=False, fontsize=8)
    throughput_axis.legend(handles=[Line2D([], [], marker=shape, linestyle="none", color="#523989", label=label)
                                    for shape, label in (("o", "Original binding"), ("D", "Swapped binding"))],
                           loc="upper left", frameon=False, fontsize=8)
    fig.suptitle("Two CPUs and one NPU on a shared DDR3 controller", fontsize=14, fontweight="bold")
    fig.savefig(batch / "ipc_bandwidth.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    plot_single(parser.parse_args().batch)
