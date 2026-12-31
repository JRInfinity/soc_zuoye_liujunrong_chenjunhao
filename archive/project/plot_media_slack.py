"""Draw paired media line timing from exported trace events."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


def events(run, source):
    with (run / "line_events.csv").open(newline="") as trace:
        return [row for row in csv.DictReader(trace) if row["source"] == source]


def plot(batch, display_index, isp_drop, isp_blocker):
    low = batch / "aligned-80ns"
    high = batch / "aligned-4us"
    fig, axes = plt.subplots(2, 1, figsize=(11.6, 5.8), layout="constrained")
    colors = {"grant": "#3476a8", "response": "#268c72", "cutoff": "#9b4b4f", "ready": "#6e6388"}
    markers = {"grant": "o", "response": "o", "cutoff": "X", "ready": "D"}
    panels = (("system.stream1", display_index, display_index, "underflow", "Display"),
              ("system.stream0", isp_drop, isp_blocker, "overflow", "ISP"))
    for ax, (source, missed, blocker, loss, title) in zip(axes, panels):
        trace = events(low, source)
        origin = next(int(e["tick"]) for e in trace if int(e["line"]) == missed and e["event"] == loss)
        ax.axvline(0, linestyle="--", lw=1, color=colors["cutoff"])
        ax.set_yticks([0, 1], ["4 μs", "80 ns"])
        for y, run in enumerate((high, low)):
            trace = events(run, source)
            followed = blocker
            for kind in ("grant", "response", "ready", "cutoff"):
                if kind == "ready":
                    ticks = [int(e["ready"]) for e in trace if int(e["line"]) == followed and
                             e["event"] in ("prefetch", "admit")]
                elif kind == "cutoff":
                    ticks = [int(e["tick"]) for e in trace if int(e["line"]) == missed and
                             e["event"] in ("underflow", "consume", "overflow", "admit")]
                else:
                    ticks = [int(e["tick"]) for e in trace if int(e["line"]) == followed and e["event"] == kind]
                height = y + {"grant": .13, "response": -.13, "ready": 0, "cutoff": 0}[kind]
                ax.scatter([(tick - origin) / 1e6 for tick in ticks], [height] * len(ticks),
                           s=11 if kind in ("grant", "response") else 50,
                           color=colors[kind], marker=markers[kind], alpha=.78, zorder=3)
            outcome = ("overflow" if y else "admitted") if title == "ISP" else ("underflow" if y else "consumed")
            ax.annotate(outcome, (0, y), xytext=(8, -3), textcoords="offset points", fontsize=9)
        ax.set_ylim(-.38, 1.38)
        ax.grid(axis="x", alpha=.25)
        ax.spines[["right", "top", "left"]].set_visible(False)
        if title == "ISP":
            ax.set_title(f"ISP line {missed} arrival and incumbent line {blocker} service")
            ax.set_xlabel("Time relative to line arrival (μs)")
        else:
            ax.set_title(f"Display line {missed}: 64 B DMA grants and responses")
            ax.set_xlabel("Time relative to line consumption deadline (μs)")
    legend = [Line2D([], [], marker=markers[kind], color=colors[kind], linestyle="none", label=label)
              for kind, label in (("ready", "Line ready"), ("grant", "Grant"),
                                  ("response", "Response"), ("cutoff", "Raster outcome"))]
    axes[0].legend(handles=legend, loc="upper left", ncol=4, bbox_to_anchor=(0, 1.34), frameon=False)
    fig.savefig(batch / "line_timeline.png", dpi=160)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    parser.add_argument("--display-line", type=int, required=True)
    parser.add_argument("--isp-drop", type=int, required=True)
    parser.add_argument("--isp-blocker", type=int, required=True)
    args = parser.parse_args()
    plot(args.batch, args.display_line, args.isp_drop, args.isp_blocker)
