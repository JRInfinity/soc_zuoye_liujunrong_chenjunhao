import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator

from mechanism_metrics import tagged_events


def read_trace(run):
    info = json.loads((run / "run.json").read_text())
    begin, end = info["roi_start"], info["roi_end"]
    spans, writes, occupied = [], [], {}
    for tag, name, event, values in tagged_events(run / "simulation.log", {"TILE_DETAIL", "WRITE_DETAIL", "READ_DETAIL"}):
        if name != "npu0":
            continue
        if tag == "READ_DETAIL":
            if values["selected"] == "0" and values["output_blocked"] == "1":
                writes.append((int(values["tick"]), 2, "lookahead"))
            continue
        slot, tile, tick = (int(values[key]) for key in ("slot", "tile", "tick"))
        if tag == "TILE_DETAIL" and event == "slot_reserved":
            occupied[slot] = (tile, tick)
        elif tag == "TILE_DETAIL" and event == "slot_release":
            old_tile, first = occupied.pop(slot)
            if old_tile != tile:
                raise ValueError(f"Output slot {slot} release has the wrong tile")
            spans.append((slot, tile, first, tick))
        elif tag == "WRITE_DETAIL":
            if event == "eligible" and values["selected"] == "0":
                writes.append((tick, 2, "lost"))
            elif event == "selected":
                writes.append((tick, 2, "selected"))
            elif event == "accepted":
                writes.append((tick, slot + .23, "accepted"))
            elif event == "response":
                writes.append((tick, slot - .23, "response"))
    spans.extend((slot, tile, first, end) for slot, (tile, first) in occupied.items())
    return begin, end, spans, writes


def plot(batch):
    earliest = read_trace(batch / "slow-fast-earliest")
    rr = read_trace(batch / "slow-fast-rr")
    first, end, spans, _ = earliest
    completed = [done for _, _, _, done in spans if first < done < end]
    focus = min(completed) if completed else first + 100_000_000
    windows = [(first, first + 4_000_000), (focus - 1_100_000, focus + 1_100_000)]
    colors = ("#bddfe8", "#87bbcd")
    symbols = {"lookahead": ("|", "#9a466b", 40), "lost": ("|", "#8b9298", 40),
               "selected": ("o", "#925012", 11),
               "accepted": ("v", "#164c88", 12), "response": ("^", "#167346", 12)}
    fig, axes = plt.subplots(2, 2, figsize=(11, 5.3))
    fig.subplots_adjust(left=.12, right=.98, top=.83, bottom=.22, hspace=.45, wspace=.27)
    for row, (label, (_, _, events, writes)) in enumerate((("Earliest use", earliest), ("Round robin", rr))):
        for column, (low, high) in enumerate(windows):
            axis = axes[row, column]
            for slot, tile, started, released in events:
                start, finish = max(started, low), min(released, high)
                if finish <= start:
                    continue
                axis.broken_barh([((start - first) / 10**6, (finish - start) / 10**6)],
                                 (slot - .16, .32), facecolors=colors[(tile // 2) % 2])
                if finish - start > .18 * (high - low):
                    axis.text(((start + finish) / 2 - first) / 10**6, slot, f"tile {tile}",
                              ha="center", va="center", fontsize=8)
            for event, (symbol, color, size) in symbols.items():
                points = [((tick - first) / 10**6, y) for tick, y, stage in writes
                          if stage == event and low <= tick <= high]
                if points:
                    xs, ys = zip(*points)
                    axis.scatter(xs, ys, marker=symbol, color=color, s=size, linewidths=.9, zorder=5)
            axis.set(xlim=((low - first) / 10**6, (high - first) / 10**6), ylim=(-.48, 2.43),
                     yticks=(0, 1, 2), yticklabels=("Output slot 0", "Output slot 1", "DMA candidate"))
            axis.grid(axis="x", color="#e1e5e8", alpha=.85)
            axis.xaxis.set_major_locator(MaxNLocator(nbins=5))
            if column:
                axis.tick_params(axis="y", labelleft=False)
            axis.set_axisbelow(True)
            axis.spines[["top", "right"]].set_visible(False)
            if column == 0:
                axis.text(0, 1.04, label, transform=axis.transAxes, fontsize=10, fontweight="bold")
            if row == 0 and column == 1:
                axis.text(0, 1.04, "Around the earliest-use release", transform=axis.transAxes,
                          fontsize=10, fontweight="bold")
            if row == 1:
                axis.set_xlabel("Time since ROI start (µs)")
    fig.suptitle("Slow NPU output slots under the same replayed DMA budget", y=.97,
                 fontsize=14, fontweight="bold")
    handles = [Patch(facecolor=colors[0], label="Output slot occupied")]
    for event, label in (("lookahead", "Lookahead read passed over"), ("lost", "Eligible write passed over"), ("selected", "Granted"),
                         ("accepted", "Accepted"), ("response", "Write response")):
        marker, color, _ = symbols[event]
        handles.append(Line2D([], [], linestyle="none", marker=marker, color=color, label=label))
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(.5, .035), ncol=3, frameon=False)
    fig.savefig(batch / "slow_npu_timeline.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    plot(parser.parse_args().batch)
